"""Supervised desktop integration tests using a simulated physical-input adapter."""
import http.client
import json
import re
import threading
import time
import unittest
from unittest.mock import Mock, patch

from neuroos.backends import DemoBackend, NativeBackend
from neuroos.live import LiveController
from neuroos.planners import CommandPlanner, LocalModelPlanner, PlanningContext
from neuroos.schema import Action, ActionKind, Observation, Result
from neuroos.server import make_server


class FakeMac(DemoBackend):
    mode = "desktop"
    live = True

    def __init__(self):
        super().__init__()
        self.captures = 0
        self.calls = []
        self.cancel_check = lambda: False

    def observe(self):
        self.captures += 1
        obs = super().observe()
        return Observation(obs.image, obs.elements,
                           {"frontmost": {"name": "Scratch app", "pid": 7, "bundle": "test.app"}},
                           obs.latency_ms)

    def execute(self, action, before):
        self.calls.append(action)
        return Result(True, "Mock input dispatched")


class TwoStepPlanner:
    name = "Two-step test planner"
    def next_action(self, ctx: PlanningContext):
        sent=sum(e["kind"] in ("click", "type") and e["outcome"]=="success" for e in ctx.recent)
        if sent==0:
            return Action(ActionKind.CLICK,target="notes",reason="Open note editor")
        if sent==1:
            return Action(ActionKind.TYPE,text="Safe test",reason="Enter text")
        return Action(ActionKind.FINISH,reason="Mock completion")


def wait_job(control, timeout=8):
    deadline=time.monotonic()+timeout
    while control.state()["live"]["busy"]:
        if time.monotonic()>deadline:
            raise AssertionError("Worker stayed busy too long")
        time.sleep(.01)
    return control.state()


class DesktopControllerTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeMac()
        self.ctrl = LiveController(":memory:", self.backend, TwoStepPlanner(), delay=.01)

    def tearDown(self):
        self.ctrl.close()

    def start(self):
        self.ctrl.command("/api/start", {"goal": "Scratch test"})
        return wait_job(self.ctrl)

    def test_no_capture_on_initialization_or_polling(self):
        self.assertEqual(self.backend.captures,0)
        self.assertFalse(self.ctrl.state()["live"]["preview_available"])
        for _ in range(4): self.ctrl.state()
        self.assertEqual(self.backend.captures,0)
        self.assertEqual(self.ctrl.screen(),b"")

    def test_start_proposes_no_input(self):
        state=self.start()
        self.assertEqual(state["status"],"awaiting_approval")
        self.assertEqual(state["foreground_app"],"Scratch app")
        self.assertEqual(state["pending"]["visible_label"],"Notes")
        self.assertEqual(self.backend.calls,[])
        self.assertTrue(self.ctrl.screen().startswith(b"\x89PNG"))

    def test_each_action_requires_fresh_approval(self):
        state=self.start()
        approval=state["live"]["approval_id"]
        self.ctrl.command("/api/approve", {"approval_id":approval,"allowed":True})
        state=wait_job(self.ctrl)
        self.assertEqual(len(self.backend.calls),1)
        self.assertEqual(state["status"],"awaiting_approval")
        self.assertEqual(state["pending"]["text"],"Safe test")
        self.assertNotEqual(state["live"]["approval_id"],approval)
        with self.assertRaises(ValueError):
            self.ctrl.command("/api/approve", {"approval_id":approval,"allowed":True})
        self.assertEqual(len(self.backend.calls),1)
        self.ctrl.command("/api/approve",{"approval_id":state["live"]["approval_id"],"allowed":True})
        state=wait_job(self.ctrl)
        self.assertEqual(state["status"],"reported_done")
        self.assertEqual(len(self.backend.calls),2)

    def test_decline_and_reset(self):
        state=self.start()
        self.ctrl.command("/api/approve", {"approval_id":state["live"]["approval_id"],"allowed":False})
        self.assertEqual(self.ctrl.state()["status"],"stopped")
        self.assertEqual(self.backend.calls,[])
        self.ctrl.command("/api/reset",{})
        self.assertFalse(self.ctrl.state()["live"]["preview_available"])
        self.assertEqual(self.ctrl.screen(),b"")

    def test_stop_during_capture_countdown(self):
        self.ctrl.delay=.3
        self.ctrl.command("/api/start", {"goal":"Scratch test"})
        self.ctrl.command("/api/stop",{})
        wait_job(self.ctrl)
        self.assertEqual(self.backend.captures,0)
        self.assertEqual(self.backend.calls,[])

    def test_stop_during_dispatch_countdown(self):
        state=self.start()
        self.ctrl.delay=.3
        self.ctrl.command("/api/approve",{"approval_id":state["live"]["approval_id"],"allowed":True})
        self.ctrl.command("/api/stop",{})
        state=wait_job(self.ctrl)
        self.assertEqual(state["status"],"stopped")
        self.assertEqual(self.backend.calls,[])

    def test_step_endpoint_cannot_bypass_approval(self):
        self.start()
        with self.assertRaises(ValueError):
            self.ctrl.command("/api/step",{})
        self.assertEqual(self.backend.calls,[])


class NativeGuardTests(unittest.TestCase):
    def setUp(self):
        self.native=NativeBackend.__new__(NativeBackend)
        self.native.cancel_check=lambda:False
        self.native.pg=Mock()
        self.native.frontmost=lambda:{"name":"Wrong app","pid":8,"bundle":"test.wrong"}
        self.obs=FakeMac().observe()

    def test_wrong_app_prevents_dispatch(self):
        result=self.native.execute(Action(ActionKind.CLICK,target="notes"),self.obs)
        self.assertFalse(result.success)
        self.assertFalse(result.retryable)
        self.native.pg.click.assert_not_called()

    def test_cancel_prevents_dispatch(self):
        self.native.cancel_check=lambda:True
        result=self.native.execute(Action(ActionKind.TYPE,text="Safe text"),self.obs)
        self.assertFalse(result.success)
        self.native.pg.write.assert_not_called()

    def test_modified_target_appearance_rejects_dispatch(self):
        self.native.frontmost=lambda:self.obs.metadata["frontmost"]
        new_image=self.obs.image.copy()
        from PIL import ImageDraw
        x,y,w,h=self.obs.target("notes").bbox
        ImageDraw.Draw(new_image).rectangle((x,y,x+w,y+h),fill="white")
        self.native.observe=lambda:Observation(new_image,self.obs.elements,self.obs.metadata)
        result=self.native.execute(Action(ActionKind.CLICK,target="notes"),self.obs)
        self.assertFalse(result.success)
        self.native.pg.click.assert_not_called()

    def test_local_cloud_models_rejected(self):
        with self.assertRaises(ValueError):
            LocalModelPlanner("example:cloud")


class DesktopHttpTests(unittest.TestCase):
    def test_live_http_approval(self):
        backend=FakeMac()
        control=LiveController(":memory:", backend, CommandPlanner(), delay=.01)
        server,_=make_server(0,":memory:",controller=control)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def request(method,path,body=None,headers=None):
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=4)
            try:
                conn.request(method,path,json.dumps(body) if body is not None else None,headers or {})
                response=conn.getresponse()
                return response.status,response.read()
            finally: conn.close()
        try:
            code,html=request("GET","/")
            token=re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()
            headers={"Origin":f"http://127.0.0.1:{server.server_port}","Content-Type":"application/json","X-NeuroOS-Token":token}
            self.assertEqual(code,200)
            self.assertEqual(request("GET","/api/screen")[0],404)
            self.assertEqual(request("POST","/api/start",{"goal":"move to Notes"},headers)[0],200)
            state=wait_job(control)
            self.assertEqual(state["status"],"awaiting_approval")
            self.assertEqual(backend.calls,[])
            self.assertEqual(request("GET","/api/screen")[0],200)
            data={"approval_id":state["live"]["approval_id"],"allowed":True}
            self.assertEqual(request("POST","/api/approve",data)[0],403)
            self.assertEqual(request("POST","/api/approve",data,headers)[0],200)
            self.assertEqual(wait_job(control)["status"],"reported_done")
            self.assertEqual(len(backend.calls),1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            control.close()
