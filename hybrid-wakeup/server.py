"""Standalone reference for owner-configured iCSee battery cameras."""
import argparse
import ipaddress
import json
import re
import socketserver
import threading
import time
from pathlib import Path

from hybrid_ext import serve, LockedWriter
from wake_protocol import FRAME_SIZES, identifier, registration_reply, registration_tag, request_reply, wake_request

ALIAS = re.compile(r"[a-zA-Z0-9_-]{1,48}\Z")
ENTITY = re.compile(r"input_boolean\.[a-z0-9_]+\Z")


def parse_config(options):
    cameras = {}
    aliases = set()
    for entry in options["cameras"]:
        name = entry["name"]
        serial = entry["serial"].encode("ascii")
        if not ALIAS.fullmatch(name) or name in aliases or len(serial) != 16 or serial in cameras:
            raise ValueError("Invalid/duplicate camera name or serial")
        aliases.add(name)
        cameras[serial] = {"name": name}
    if not cameras:
        raise ValueError("Configure at least one owned camera")
    peer = ipaddress.IPv4Address(options["router_peer"])
    if not peer.is_private or peer.is_loopback or peer.is_link_local:
        raise ValueError("Use the configured LAN router address")
    upstreams = {}
    for entry in options.get("cloud_endpoints", []):
        port = entry["listen_port"]
        host = ipaddress.IPv4Address(entry["host"])
        if port not in (16612, 16613) or port in upstreams or not host.is_global:
            raise ValueError("Use unique supported listener ports and public observed destinations")
        upstreams[port] = (str(host), 6612)
    entity = options.get("cloud_helper", "input_boolean.icsee_cloud_forwarding")
    if not ENTITY.fullmatch(entity):
        raise ValueError("Only input_boolean mode helpers are accepted")
    return cameras, str(peer), upstreams, entity


def create_original(cameras, clients, lock):
    class Original(socketserver.StreamRequestHandler):
        def handle(self):
            serial = None
            tag = None
            self.request.settimeout(240)
            writer=LockedWriter(self.request)
            try:
                while True:
                    cmd = self.rfile.read(4)
                    size = FRAME_SIZES.get(cmd)
                    if not size:
                        return
                    frame = cmd + self.rfile.read(size-4)
                    if len(frame) != size:
                        return
                    sid = identifier(frame)
                    if sid not in cameras or (serial is not None and sid != serial):
                        return
                    serial = sid
                    if cmd == b"M1GQ":
                        with lock:
                            clients.get(serial, {}).pop(writer, None)
                        tag = registration_tag(frame)
                        writer.sendall(registration_reply(serial))
                    elif cmd == b"M1RQ":
                        writer.sendall(request_reply(serial))
                    elif tag is not None:
                        with lock:
                            clients.setdefault(serial, {})[writer] = (time.monotonic(), tag)
            except (OSError, ValueError):
                return
            finally:
                with lock:
                    clients.get(serial, {}).pop(writer, None)
    return Original


def wake(serial, cameras, clients, lock):
    with lock:
        active = sorted(clients.get(serial, {}).items(), key=lambda item:item[1][0], reverse=True)
    for conn, (seen, tag) in active:
        if time.monotonic()-seen >= 180 or len(tag)!=13:
            continue
        try:
            conn.sendall(wake_request(tag))
            print(cameras[serial]["name"], "local wake sent", flush=True)
            return True
        except OSError:
            with lock:
                clients.get(serial, {}).pop(conn, None)
    return False


def watch(cameras, clients, lock, directory):
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    triggers={serial:directory/camera["name"] for serial,camera in cameras.items()}
    for path in triggers.values(): path.unlink(missing_ok=True)
    while True:
        for serial,path in triggers.items():
            try: path.unlink()
            except FileNotFoundError: continue
            except OSError: continue
            wake(serial,cameras,clients,lock)
        time.sleep(.25)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",default="/data/options.json")
    parser.add_argument("--trigger-dir",default="/share/icsee-hybrid-wakeup")
    args=parser.parse_args()
    cameras,peer,upstreams,entity=parse_config(json.loads(Path(args.config).read_text()))
    clients={}
    lock=threading.Lock()
    original=create_original(cameras,clients,lock)
    threading.Thread(target=watch,args=(cameras,clients,lock,Path(args.trigger_dir)),daemon=True).start()
    serve(Server,original,cameras,FRAME_SIZES,clients,lock,upstreams,peer,entity)

if __name__=="__main__":
    main()
