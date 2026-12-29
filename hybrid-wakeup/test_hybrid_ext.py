import contextlib
import socket
import socketserver
import threading
import time
import unittest
from hybrid_ext import Controller, make_handler

SIZES={b'M1GQ':60,b'M1RQ':84,b'M1HB':64}
SERIAL=b'1234567890abcdef'
TAG=b'0123456789xyz'
CAMS={SERIAL:{"name":"test"}}
GQ=(b'M1GQ'+b'\0'*8+SERIAL+b'\0'*19+TAG)
HB=(b'M1HB'+b'\0'*8+SERIAL+b'\0'*36)
class Original(socketserver.StreamRequestHandler):
    def handle(self):
        frame=self.rfile.read(60)
        if frame == GQ: self.request.sendall(b'LOCAL')
class Server(socketserver.ThreadingTCPServer):
    daemon_threads=True
    allow_reuse_address=True
class Test(unittest.TestCase):
    def setup_relay(self, enabled, upstream, serial=SERIAL):
        self.controller=Controller(lambda: False)
        self.controller.update(enabled)
        self.clients={}
        self.lock=threading.Lock()
        sock=Server(('127.0.0.1',0),Original)
        sock.RequestHandlerClass=make_handler(Original,{serial:{'name':'test'}},SIZES,self.clients,self.lock,self.controller,
            {sock.server_address[1]:upstream},'127.0.0.1')
        threading.Thread(target=sock.serve_forever,daemon=True).start()
        self.addCleanup(sock.server_close);self.addCleanup(sock.shutdown)
        return socket.create_connection(sock.server_address,timeout=2)
    def cloud(self):
        srv=socket.socket()
        srv.bind(('127.0.0.1',0));srv.listen(1);srv.settimeout(2)
        self.addCleanup(srv.close);return srv
    def test_cloud_stream_and_wake(self):
        srv=self.cloud()
        with self.setup_relay(True,srv.getsockname()) as cam:
            cam.sendall(GQ)
            upstream,_=srv.accept()
            with upstream:
                upstream.settimeout(2)
                self.assertEqual(upstream.recv(60),GQ)
                upstream.sendall(b'CLOUD_REPLY')
                self.assertEqual(cam.recv(11),b'CLOUD_REPLY')
                cam.sendall(HB)
                self.assertEqual(upstream.recv(64),HB)
                for _ in range(50):
                    if self.clients.get(SERIAL): break
                    time.sleep(.02)
                writer,(last,tag)=next(iter(self.clients[SERIAL].items()))
                self.assertEqual(tag,TAG)
                writer.sendall(b'LOCAL_WAKE')
                self.assertEqual(cam.recv(10),b'LOCAL_WAKE')
                self.controller.update(False)
                self.assertEqual(cam.recv(1),b'')
    def test_off_local(self):
        srv=self.cloud()
        with self.setup_relay(False,srv.getsockname()) as cam:
            cam.sendall(GQ)
            self.assertEqual(cam.recv(5),b'LOCAL')
        srv.settimeout(.1)
        with self.assertRaises(TimeoutError): srv.accept()
    def test_unknown_serial_not_forwarded(self):
        srv=self.cloud()
        with self.setup_relay(True,srv.getsockname(),b'0123456789abcdef') as cam:
            cam.sendall(GQ)
            self.assertEqual(cam.recv(1),b'')
        srv.settimeout(.1)
        with self.assertRaises(TimeoutError): srv.accept()
    def test_unreachable_cloud_fallback(self):
        s=socket.socket();s.bind(('127.0.0.1',0));addr=s.getsockname();s.close()
        with self.setup_relay(True,addr) as cam:
            cam.sendall(GQ)
            self.assertEqual(cam.recv(5),b'LOCAL')
if __name__ == '__main__': unittest.main()
