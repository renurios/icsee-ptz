"""Opt-in hybrid extension preserving the existing local iCSee server.

Known cloud targets map to dedicated redirected listener ports. Unknown
destinations are handled by the original local port, not guessed.
"""
import contextlib
import ipaddress
import json
import os
import select
import socket
import threading
import time
import urllib.request

ROUTER_PEER = "192.0.2.1"
MODE_ENTITY = "input_boolean.icsee_cloud_forwarding"
UPSTREAMS = {}
API_BASE = "http://supervisor/core/api/states/"


def read_mode(entity=MODE_ENTITY):
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return False
    request = urllib.request.Request(API_BASE + entity, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response).get("state") == "on"
    except (OSError, ValueError):
        return False


class Controller:
    def __init__(self, mode_reader=read_mode):
        self.mode_reader = mode_reader
        self.lock = threading.Lock()
        self.enabled = False
        self.connections = set()

    def update(self, enabled):
        with self.lock:
            if enabled == self.enabled:
                return
            self.enabled = enabled
            connections = tuple(self.connections)
        print("Cloud forwarding:", "ON" if enabled else "OFF", flush=True)
        for conn in connections:
            with contextlib.suppress(OSError):
                conn.shutdown(socket.SHUT_RDWR)

    def poll(self):
        while True:
            self.update(self.mode_reader())
            time.sleep(2)

    def is_enabled(self):
        with self.lock:
            return self.enabled

    def add(self, conn):
        with self.lock:
            self.connections.add(conn)
            return self.enabled

    def remove(self, conn):
        with self.lock:
            self.connections.discard(conn)


class LockedWriter:
    def __init__(self, sock):
        self.sock = sock
        self.lock = threading.Lock()

    def sendall(self, data):
        with self.lock:
            self.sock.sendall(data)


class PrefixReader:
    def __init__(self, prefix, reader):
        self.prefix = prefix
        self.reader = reader
    def read(self, size):
        first = self.prefix[:size]
        self.prefix = self.prefix[size:]
        return first + (self.reader.read(size-len(first)) if len(first)<size else b"")
    def __getattr__(self, name):
        return getattr(self.reader, name)


def recv_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size-len(data))
        if not chunk:
            raise ConnectionError("closed")
        data.extend(chunk)
    return bytes(data)


class Observer:
    def __init__(self, serial, writer, clients, lock, sizes):
        self.serial, self.writer, self.clients, self.lock, self.sizes = serial, writer, clients, lock, sizes
        self.buffer = bytearray()
        self.tag = None
        self.valid = True

    def forget(self):
        with self.lock:
            registry = self.clients.get(self.serial, {})
            registry.pop(self.writer, None)

    def feed(self, data):
        if not self.valid:
            return
        self.buffer.extend(data)
        while len(self.buffer) >= 4:
            cmd = bytes(self.buffer[:4])
            size = self.sizes.get(cmd)
            if size is None:
                self.valid = False
                self.buffer.clear()
                self.forget()
                return
            if len(self.buffer) < size:
                return
            frame = bytes(self.buffer[:size])
            del self.buffer[:size]
            if frame[12:28] != self.serial:
                self.valid = False
                self.buffer.clear()
                self.forget()
                return
            if cmd == b"M1GQ":
                self.forget()
                self.tag = frame[47:60]
            elif cmd == b"M1HB" and self.tag is not None:
                with self.lock:
                    self.clients.setdefault(self.serial, {})[self.writer] = (time.monotonic(), self.tag)


def make_handler(original, cameras, sizes, clients, client_lock, controller, upstreams=UPSTREAMS, peer=ROUTER_PEER):
    class HybridCamera(original):
        def handle(self):
            port = self.server.server_address[1]
            upstream = upstreams.get(port)
            if self.client_address[0] != peer:
                print("Hybrid listener refused non-router peer", flush=True)
                return
            if upstream is None:
                return super().handle()
            enabled = controller.add(self.request)
            try:
                if not enabled:
                    return super().handle()
                self.handle_cloud(upstream)
            finally:
                controller.remove(self.request)

        def handle_cloud(self, upstream):
            cloud = None
            observer = None
            camera = self.request
            try:
                camera.settimeout(8)
                cmd = recv_exact(camera, 4)
                size = sizes.get(cmd)
                if size is None:
                    return
                first = cmd + recv_exact(camera, size-4)
                serial = first[12:28]
                if serial not in cameras:
                    return
                if not controller.is_enabled():
                    return
                try:
                    cloud = socket.create_connection(upstream, timeout=8)
                except OSError:
                    print("Cloud endpoint unavailable; using local wake server", flush=True)
                    camera.settimeout(None)
                    self.rfile = PrefixReader(first, self.rfile)
                    return super().handle()
                if not controller.is_enabled():
                    return
                cloud.settimeout(8)
                writer = LockedWriter(camera)
                observer = Observer(serial, writer, clients, client_lock, sizes)
                observer.feed(first)
                cloud.sendall(first)
                print(cameras[serial]["name"], "cloud relay connected", flush=True)
                while controller.is_enabled():
                    readable, _, _ = select.select([camera, cloud], [], [], 5)
                    if not controller.is_enabled():
                        return
                    for sock in readable:
                        data = sock.recv(4096)
                        if not data:
                            return
                        if sock is camera:
                            observer.feed(data)
                            cloud.sendall(data)
                        else:
                            writer.sendall(data)
            except (OSError, ValueError):
                return
            finally:
                if observer:
                    observer.forget()
                if cloud:
                    cloud.close()
    return HybridCamera


def serve(server_cls, original, cameras, sizes, clients, client_lock, upstreams, peer, entity=MODE_ENTITY):
    for addr, port in upstreams.values():
        if not ipaddress.ip_address(addr).is_global or port != 6612:
            raise ValueError("Invalid cloud endpoint")
    mode_reader = lambda: read_mode(entity)
    controller = Controller(mode_reader)
    controller.update(mode_reader())
    handler = make_handler(original, cameras, sizes, clients, client_lock, controller, upstreams, peer)
    with contextlib.ExitStack() as stack:
        servers = [stack.enter_context(server_cls(("0.0.0.0", p), handler))
                   for p in (6612, *upstreams)]
        for server in servers[1:]:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=controller.poll, daemon=True).start()
        print("iCSee Hybrid reference ready; local fallback active on 6612", flush=True)
        servers[0].serve_forever()
