import base64
import io
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from PIL import Image
from neuroos.inputs import validate_inputs
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime,OllamaGateway
from neuroos.personal import PersonalStore
from neuroos_tests.test_work import ScriptedModel

def attachment(name,data):
    return {"name":name,"base64":base64.b64encode(data).decode()}
def image():
    b=io.BytesIO();Image.new("RGB",(40,30),"blue").save(b,"PNG");return b.getvalue()
ANSWER={"kind":"answer","text":"Done","evidence":[]}

class InputsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=WorkStore(self.temp.name)
    def tearDown(self):
        self.temp.cleanup()
    def test_input_scope_and_validation(self):
        data=[attachment("notes.txt",b"private content")]
        j=self.store.create("summarize",attachments=data)
        self.assertEqual(self.store.inputs(j["id"])[0]["content"],b"private content")
        def inspect(job,context):
            self.assertEqual(context["attachments_untrusted"][0]["content"],"private content")
            self.assertEqual(context["_images"],[])
            return ANSWER
        WorkRuntime(self.store,ScriptedModel(inspect)).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"answered")
        with self.assertRaises(ValueError):self.store.create("expose",parent_id=j["id"],network_allowed=True)
        with self.assertRaises(ValueError):self.store.create("expose",attachments=data,connector_allowed=True)
        for name,data in [("../x.txt",b"x"),("x.exe",b"x"),("x.png",b"bad"),("x.txt",b"x"*24001)]:
            with self.assertRaises(ValueError):validate_inputs([attachment(name,data)])
    def test_image_routing_and_actual_local_http_payload(self):
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers["Content-Length"])));requests.append(req)
                payload=json.dumps({"message":{"content":json.dumps(ANSWER)}}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(payload)));self.end_headers();self.wfile.write(payload)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            j=self.store.create("describe",attachments=[attachment("image.png",image())])
            WorkRuntime(self.store,OllamaGateway("text",port=server.server_port,vision_model="vision")).run(self.store.claim())
            self.assertEqual(self.store.get(j["id"])["status"],"answered")
            self.assertEqual(requests[0]["model"],"vision")
            payload=requests[0]["messages"][1]
            with Image.open(io.BytesIO(base64.b64decode(payload["images"][0]))) as img:
                self.assertEqual(img.size,(40,30))
            self.assertNotIn("_images",json.loads(payload["content"]))
            j=self.store.create("another",attachments=[attachment("a.png",image())])
            WorkRuntime(self.store,OllamaGateway("text",port=server.server_port)).run(self.store.claim())
            self.assertEqual(self.store.get(j["id"])["status"],"blocked")
        finally:server.shutdown();server.server_close();thread.join()
    def test_skill_snapshot(self):
        p=PersonalStore(self.store)
        skill=p.save_skill("Review","Check tests")
        j=self.store.create("review",skill_id=skill["id"])
        p.save_skill("Review","Updated",skill["id"]);p.delete_skill(skill["id"])
        def check(job,context):
            self.assertEqual(context["skill_instructions"],"Check tests")
            return ANSWER
        WorkRuntime(self.store,ScriptedModel(check)).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"answered")
        with self.assertRaises(ValueError):self.store.create("missing",skill_id=skill["id"])
