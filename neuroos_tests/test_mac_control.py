"""Local planner boundary, exact observed control checks, and auth tests."""
import copy
import unittest
from unittest.mock import patch

from neuroos.mac_control import plan_mac, validate_context, validate_proposal, proposal_schema, _GATE
from neuroos_tests import test_native_voice


CONTEXT = {"goal":"Write a draft","app":"TextEdit","window":"Untitled",
           "elements":[{"id":1,"role":"AXTextArea","label":"Document","value":"","actions":["set_text"]},
                       {"id":2,"role":"AXButton","label":"Save","value":"","actions":["press"]}],
           "history":[]}


class PlannerTests(unittest.TestCase):
    def test_observed_control_only(self):
        for bad in [{"action":"shell","text":"ls"},{"action":"press","element":3},
                    {"action":"press","element":1},{"action":"press","element":True},
                    {"action":"press","element":2,"command":"ls"},
                    {"action":"set_text","element":1,"text":"a"*4001},
                    {"action":"set_text","element":1,"text":"x\0y"}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_proposal(bad, CONTEXT)
        step={"action":"set_text","element":1,"text":"Draft"}
        self.assertEqual(validate_proposal(step,CONTEXT),step)

    def test_untrusted_context_and_limits(self):
        for mutation in (lambda x:x["elements"].append(copy.deepcopy(x["elements"][0])),
                         lambda x:x["elements"][0].update(actions=["shell"]),
                         lambda x:x.update(history=["x"]*25),
                         lambda x:x.update(goal="x"*6001),
                         lambda x:x["elements"][0].update(actions=[{}])):
            context=copy.deepcopy(CONTEXT)
            mutation(context)
            with self.assertRaises(ValueError):
                validate_context(context)

    @patch("neuroos.mac_control.worker_status")
    @patch("neuroos.mac_control.LocalModelPlanner")
    def test_local_model_contract(self, planner, status):
        status.return_value={"state":"online","capabilities":{"default_model":"qwen2.5:3b-instruct","model_port":11434}}
        planner.return_value.request.return_value={"message":{"content":'{"action":"set_text","element":1,"text":"Draft"}'}}
        self.assertEqual(plan_mac("unused",CONTEXT)["text"],"Draft")
        planner.assert_called_once_with("qwen2.5:3b-instruct",port=11434,timeout=55)
        payload=planner.return_value.request.call_args.args[0]
        self.assertIn("untrusted data",payload["messages"][0]["content"])
        self.assertEqual(payload["format"],proposal_schema(CONTEXT))
        planner.return_value.request.return_value={"message":{"content":'{"action":"press","element":1}'}}
        with self.assertRaisesRegex(RuntimeError,"No action dispatched"):
            plan_mac("unused",CONTEXT)
        status.return_value["capabilities"]["default_model"]="model:cloud"
        with self.assertRaisesRegex(RuntimeError,"local Floki model"):
            plan_mac("unused",CONTEXT)

    def test_concurrent_planner_is_bounded(self):
        self.assertTrue(_GATE.acquire(blocking=False))
        try:
            with self.assertRaisesRegex(RuntimeError,"already running"):
                plan_mac("unused",CONTEXT)
        finally:
            _GATE.release()


class MacHTTPTests(unittest.TestCase):
    setUp = test_native_voice.NativeVoiceTests.setUp
    request = test_native_voice.NativeVoiceTests.request
    @patch("neuroos.mac_control.worker_status",return_value={"state":"offline","capabilities":{}})
    def test_mac_plan_auth_and_offline(self, _):
        self.assertEqual(self.request("POST","/api/work/mac-plan",CONTEXT)[0],403)
        status,data=self.request("POST","/api/work/mac-plan",CONTEXT,True)
        self.assertEqual(status,400)
        self.assertIn("local Floki model",data["error"])
        status,_=self.request("POST","/api/work/mac-plan",{"command":"osascript"},True)
        self.assertEqual(status,400)

    def test_mac_stop_requires_local_auth(self):
        body={"request_id":"b"*32}
        self.assertEqual(self.request("POST","/api/work/mac-plan/stop",body)[0],403)
        self.assertEqual(self.request("POST","/api/work/mac-plan/stop",body,True)[0],200)
        status,_=self.request("POST","/api/work/mac-plan",dict(CONTEXT,**body),True)
        self.assertEqual(status,400)

    @patch("neuroos.mac_control.plan_mac",return_value={"action":"press","element":2})
    def test_plan_is_proposal_only(self,plan):
        status,data=self.request("POST","/api/work/mac-plan",CONTEXT,True)
        self.assertEqual(status,200)
        self.assertEqual(data,{"action":"press","element":2})
        plan.assert_called_once()


class VisualPlannerTests(unittest.TestCase):
    def context(self):
        import base64, io
        from PIL import Image
        buffer=io.BytesIO()
        Image.new("RGB",(128,96),"white").save(buffer,"JPEG")
        context=copy.deepcopy(CONTEXT)
        context["visual"]={"width":128,"height":96,"image":base64.b64encode(buffer.getvalue()).decode(),
                           "ocr":[{"id":1,"text":"Send","x":500,"y":500}]}
        context["keyboard"]=True
        return context

    def test_visual_limits_and_no_arbitrary_keyboard(self):
        ctx=self.context()
        self.assertEqual(validate_context(ctx),ctx)
        self.assertEqual(validate_proposal({"action":"click_ocr","visual_id":1},ctx)["visual_id"],1)
        self.assertEqual(validate_proposal({"action":"drag","x":10,"y":10,"to_x":999,"to_y":999},ctx,vision=True)["action"],"drag")
        self.assertEqual(validate_proposal({"action":"key","key":"return"},ctx)["key"],"return")
        for bad in [{"action":"click_point","x":12,"y":80},{"action":"click_ocr","visual_id":2},
                    {"action":"key","key":"cmd+q"},{"action":"type_text","text":"hello\n"},
                    {"action":"scroll_view","direction":"left"},{"action":"click_ocr","visual_id":True}]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                validate_proposal(bad,ctx)
        for bad in [{"action":"click_point","x":1000,"y":1},{"action":"click_point","x":True,"y":1}]:
            with self.assertRaises(ValueError):
                validate_proposal(bad,ctx,vision=True)
        ctx["keyboard"]=False
        with self.assertRaises(ValueError):
            validate_proposal({"action":"key","key":"return"},ctx)

    def test_schema_limits_current_evidence(self):
        import jsonschema
        context=self.context()
        context["visual"]["ocr"]=[]
        schema=proposal_schema(context,vision=True)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"action":"click_ocr","visual_id":1},schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"action":"press","element":1},schema)
        jsonschema.validate({"action":"press","element":2},schema)
        context["goal"]="Read the large word in the image"
        schema=proposal_schema(context,vision=True)
        jsonschema.validate({"action":"finish","text":"FLOKI"},schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"action":"click_point","x":500,"y":500},schema)
        with self.assertRaises(ValueError):
            validate_proposal({"action":"click_point","x":500,"y":500},context,vision=True)

    def test_invalid_image_and_context(self):
        for mutation in (lambda c:c["visual"].update(image="invalid!"),
                         lambda c:c["visual"].update(width=1601),
                         lambda c:c["visual"].update(width=100),
                         lambda c:c["visual"]["ocr"].append(copy.deepcopy(c["visual"]["ocr"][0])),
                         lambda c:c["visual"]["ocr"][0].update(x=0)):
            context=self.context()
            mutation(context)
            with self.assertRaises(ValueError):
                validate_context(context)

    @patch("neuroos.mac_control.ollama_status")
    @patch("neuroos.mac_control.worker_status")
    @patch("neuroos.mac_control.LocalModelPlanner")
    def test_local_vision_only_and_ocr_fallback(self,planner,status,tags):
        status.return_value={"state":"online","capabilities":{"default_model":"qwen2.5:3b-instruct","model_port":11434}}
        tags.return_value={"available":True,"installed_models":["qwen2.5vl:3b"]}
        planner.return_value.request.return_value={"message":{"content":'{"action":"click_point","x":500,"y":500}'}}
        ctx=self.context()
        self.assertEqual(plan_mac("unused",ctx)["action"],"click_point")
        self.assertEqual(planner.return_value.request.call_args.args[0]["messages"][1]["images"],[ctx["visual"]["image"]])
        tags.return_value={"available":True,"installed_models":["qwen2.5:3b-instruct"]}
        planner.return_value.request.return_value={"message":{"content":'{"action":"click_ocr","visual_id":1}'}}
        self.assertEqual(plan_mac("unused",ctx)["action"],"click_ocr")
        self.assertNotIn("images",planner.return_value.request.call_args.args[0]["messages"][1])
        self.assertNotIn(ctx["visual"]["image"],planner.return_value.request.call_args.args[0]["messages"][1]["content"])


# Explicit opt-in because this requires a real installed local multimodal model.
# CI reuses its existing vision container; no screenshot from a real user is used.
import os

@unittest.skipUnless(os.environ.get("NEUROOS_TEST_MAC_VISION_MODEL"), "Requires real local vision model")
class LiveMacVisionTests(unittest.TestCase):
    def test_real_image_only_observation(self):
        import base64
        import io
        import subprocess
        import sys
        import tempfile
        import time
        from PIL import Image, ImageDraw, ImageFont
        from neuroos.operations import worker_status
        model = os.environ["NEUROOS_TEST_MAC_VISION_MODEL"]
        with tempfile.TemporaryDirectory() as root:
            worker = subprocess.Popen([sys.executable,"-m","neuroos","worker","--work-dir",root,"--model",model],
                                      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                for _ in range(60):
                    if worker_status(root)["state"] == "online":
                        break
                    self.assertIsNone(worker.poll(),"Real local worker exited")
                    time.sleep(.5)
                self.assertEqual(worker_status(root)["state"],"online")
                image=Image.new("RGB",(640,320),"white")
                draw=ImageDraw.Draw(image)
                draw.rectangle((70,65,570,255),fill="#164fbd")
                try:
                    font=ImageFont.truetype("DejaVuSans-Bold.ttf",56)
                except OSError:
                    font=ImageFont.load_default(size=56)
                draw.text((320,160),"FLOKI",font=font,fill="white",anchor="mm")
                buf=io.BytesIO()
                image.save(buf,"JPEG",quality=85)
                context={"goal":"Read the large word in the blue rectangle in the image. Return action finish and that word as text.",
                         "app":"Synthetic test window","window":"Untitled","elements":[],"history":[],
                         "visual":{"width":640,"height":320,"image":base64.b64encode(buf.getvalue()).decode(),"ocr":[]},
                         "keyboard":False}
                proposal=plan_mac(root,context)
                self.assertEqual(proposal["action"],"finish",proposal)
                self.assertIn("floki",proposal["text"].lower(),proposal)
                print("Real installed vision model read an image-only observation; no OCR text or app action supplied.")
            finally:
                worker.terminate()
                try:
                    worker.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    worker.kill(); worker.wait()


class StopInferenceTests(unittest.TestCase):
    def test_cancel_unblocks_real_http_model_connection(self):
        import json, threading, time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from neuroos.mac_control import cancel_mac_plan
        from neuroos.planners import LocalModelPlanner
        requested=threading.Event()
        release=threading.Event()
        class SlowModel(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                requested.set()
                release.wait(10)
                payload=json.dumps({"message":{"content":'{"action":"press","element":2}'}}).encode()
                try:
                    self.send_response(200);self.send_header("Content-Length",str(len(payload)));self.end_headers()
                    self.wfile.write(payload)
                except OSError: pass
        server=ThreadingHTTPServer(("127.0.0.1",0),SlowModel)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        request="a"*32
        errors=[]
        def run():
            try:
                plan_mac("/test-stop",dict(CONTEXT,request_id=request))
            except Exception as exc:
                errors.append(exc)
        with patch("neuroos.mac_control.worker_status",return_value={"state":"online","capabilities":{"default_model":"test","model_port":server.server_port}}):
            thread=threading.Thread(target=run,daemon=True)
            thread.start()
            self.assertTrue(requested.wait(3))
            started=time.monotonic()
            cancel_mac_plan("/test-stop",request)
            thread.join(2)
            self.assertFalse(thread.is_alive(),"local model socket did not release")
            self.assertLess(time.monotonic()-started,2)
            self.assertEqual(len(errors),1)
            self.assertTrue(_GATE.acquire(blocking=False))
            _GATE.release()
            # A stop that overtakes admission cannot open another model request.
            with self.assertRaisesRegex(RuntimeError,"already stopped"):
                plan_mac("/test-stop",dict(CONTEXT,request_id=request))
            release.set()
        # Streaming and non-streaming model requests use the same interruptible socket.
        requested.clear(); release.clear()
        planner=LocalModelPlanner("test",port=server.server_port,timeout=10)
        cancelled=threading.Event(); planner.cancelled=cancelled.is_set
        def stream():
            try: list(planner.request_stream({"stream":True}))
            except Exception as exc: errors.append(exc)
        worker=threading.Thread(target=stream,daemon=True); worker.start()
        self.assertTrue(requested.wait(3))
        cancelled.set();worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors),2)

    def test_mac_plan_stop_endpoint_auth(self):
        # Check the real HTTP route in the standard HTTP test fixture below.
        from neuroos.mac_control import cancel_mac_plan
        with self.assertRaises(ValueError):
            cancel_mac_plan("/test-stop", "../invalid")
