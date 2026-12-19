import http.client
import json
import re
import threading
import unittest
from neuroos.server import make_server


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.controller = make_server(0, ":memory:")
        cls.port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.controller.memory.close()

    def request(self, method, path, data=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            conn.request(method,path,json.dumps(data) if data is not None else None,headers or {})
            response=conn.getresponse()
            return response.status,response.read(),dict(response.getheaders())
        finally:
            conn.close()

    def headers(self):
        code, html, _ = self.request("GET","/")
        self.assertEqual(code,200)
        token=re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()
        return {"Content-Type":"application/json","Origin":f"http://127.0.0.1:{self.port}","X-NeuroOS-Token":token}

    def test_end_to_end_dashboard_api(self):
        hdr=self.headers()
        self.request("POST","/api/reset",{},hdr)
        code, body, _=self.request("POST","/api/start",{"goal":"Calculate 6 * 7"},hdr)
        self.assertEqual(code, 200)
        state=json.loads(body)
        for _ in range(12):
            if state["status"]!="running":break
            code, body,_=self.request("POST","/api/step",{},hdr)
            self.assertEqual(code,200)
            state=json.loads(body)
        self.assertEqual(state["status"],"completed")
        self.assertTrue(any("42" in e["message"] for e in state["timeline"]))
        code, image,_=self.request("GET","/api/screen")
        self.assertTrue(image.startswith(b"\x89PNG"))
        self.assertEqual(code,200)

    def test_csrf_and_host_validation(self):
        code,_,_=self.request("POST","/api/start",{"goal":"Enable focus mode"},{"Content-Type":"application/json"})
        self.assertEqual(code,403)
        code,_,_=self.request("GET","/api/state",headers={"Host":"invalid.example"})
        self.assertEqual(code,403)
        headers=self.headers()
        headers["Origin"]="https://example.com"
        code,_,_=self.request("POST","/api/reset",{},headers)
        self.assertEqual(code,403)

    def test_static_file_and_invalid_body(self):
        code,body,_=self.request("GET","/app.js")
        self.assertEqual(code,200)
        self.assertIn(b"render",body)
        code,_,_=self.request("POST","/api/start",{"goal":123},self.headers())
        self.assertEqual(code,400)
