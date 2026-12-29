import socket
import threading
import time
import unittest
from server import Server, create_original, parse_config, wake
from wake_protocol import registration_reply, wake_request
from test_hybrid_ext import GQ, HB, SERIAL, TAG, CAMS

class TestServer(unittest.TestCase):
    def test_config(self):
        opts={"cameras":[{"name":"test","serial":"1234567890abcdef"}],"router_peer":"192.0.2.1","cloud_endpoints":[]}
        cams,peer,upstreams,entity=parse_config(opts)
        self.assertIn(SERIAL,cams)
        self.assertEqual(peer,"192.0.2.1")
        self.assertEqual(upstreams,{})
        opts["cloud_endpoints"]=[{"listen_port":16612,"host":"127.0.0.1"}]
        with self.assertRaises(ValueError): parse_config(opts)
    def test_local_original(self):
        clients={};lock=threading.Lock()
        server=Server(("127.0.0.1",0),create_original(CAMS,clients,lock))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with socket.create_connection(server.server_address,timeout=2) as cam:
            cam.sendall(GQ)
            reply=registration_reply(SERIAL)
            self.assertEqual(cam.recv(len(reply)),reply)
            cam.sendall(HB)
            for _ in range(50):
                if clients.get(SERIAL): break
                time.sleep(.02)
            self.assertTrue(wake(SERIAL,CAMS,clients,lock))
            self.assertEqual(cam.recv(64),wake_request(TAG))
if __name__=="__main__": unittest.main()
