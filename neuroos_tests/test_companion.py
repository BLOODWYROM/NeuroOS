"""Offline fixtures for NeuroOS 3 personal assistant; no real accounts or Mac actions."""
import base64
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from datetime import timedelta

from neuroos.automatic import AutomaticController
from neuroos.companion import (CompanionStore, parse_companion, validate_routine,
                                  execute_companion, read_project, _local, _due)
from neuroos.home import parse_home, execute_home, _origin
from neuroos.mobile import make_mobile_server, render
from neuroos.multi_agent import route_request
from neuroos_tests.test_automatic import FakeDesktop, FakeExecutor, wait_finished


class PersonalAssistantTests(unittest.TestCase):
    def test_persistent_memory_and_reminders(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"local.sqlite"
            store=CompanionStore(path)
            store.remember_chat("What is a neural network?","A model")
            self.assertEqual(store.history(),[])
            store.set("history","on")
            store.remember_chat("What is a neural network?","A model")
            store.remember_chat("My password is secret","Not saved")
            now=_local()
            rid,due=store.reminder("Study AI","in 1 minute",now=now)
            daily,ddue=store.reminder("Class","every day at 9 am",now=now)
            store.close()
            store=CompanionStore(path)
            try:
                self.assertEqual(store.context("neural network"),(("What is a neural network?","A model"),))
                self.assertEqual(len(store.history()),1)
                stamp=max(due,ddue)+1
                store.tick(stamp); store.tick(stamp)
                self.assertEqual(len(store.alerts()),2)
                self.assertEqual(len(store.reminders()),1)
                self.assertGreater(store.reminders()[0]["due"],stamp)
                self.assertTrue(store.cancel(daily))
                self.assertEqual(len(store.reminders()),0)
                store.clear()
                self.assertFalse(store.history())
                self.assertEqual(path.stat().st_mode&0o777,0o600)
            finally:
                store.close()

    def test_watch_cancel_and_result(self):
        store=CompanionStore(":memory:")
        try:
            _,due=store.reminder("AI internships","every day at 09:00","watch")
            store.tick(due+1,search=lambda *_:[Mock(title="Intern role",url="https://example.com/job")])
            self.assertIn("verify availability",store.alerts()[0]["text"])
            self.assertIn("https://example.com/job",store.alerts()[0]["text"])
            rid,due=store.reminder("Search internships","in 1 minute","watch")
            def removed(*args):
                store.cancel(rid)
                return []
            store.tick(due+1,search=removed)
            self.assertFalse(any(a["id"].startswith(rid) for a in store.alerts()))
        finally:
            store.close()

    def test_parser_routines_and_multitask(self):
        self.assertEqual(parse_companion("Remind me to study tomorrow at 9 am").source,"tomorrow at 9 am")
        self.assertEqual(parse_companion("Explain this code").kind,"screen_read")
        self.assertEqual(parse_companion("Good morning").kind,"briefing")
        self.assertEqual(parse_companion("Save routine study: Open Notes; Open YouTube").kind,"routine_save")
        self.assertEqual(validate_routine("Open Notes; Open YouTube").kind,"launch_batch")
        with self.assertRaises(ValueError):
            validate_routine("Delete all files")
        with self.assertRaises(ValueError):
            validate_routine("Open WhatsApp and send a message to Riya saying hi")
        self.assertEqual([m.kind for m in route_request("Open Notes; Review my project",native_agent=False,auto_plan=False).actions],
                         ["open","project_review"])

    def test_controller_integration(self):
        backend=FakeDesktop()
        executor=FakeExecutor(backend)
        ctrl=AutomaticController(":memory:",backend,executor=executor)
        ctrl.local_model=Mock()
        ctrl.local_model.model="test"
        ctrl.local_model.request.return_value={"message":{"content":"This is a local explanation."}}
        def run(goal):
            ctrl.command("/api/start",{"goal":goal})
            state=wait_finished(ctrl)
            self.assertEqual(state["status"],"completed",str(state.get("mission_result")))
            return state["mission_result"]
        try:
            run("Enable conversation memory")
            run("Remind me in 10 minutes to study")
            self.assertIn("study",run("Good morning")["text"])
            run("Save routine study: Open Notes; Open YouTube")
            self.assertIn("study",run("List my routines")["text"])
            run("Run routine study")
            result=run("Explain this screen")
            self.assertIn("local explanation",result["text"])
            self.assertNotIn("images",ctrl.local_model.request.call_args.args[0]["messages"][-1])
            self.assertEqual(backend.captures,1)
            with tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                (root/"app.py").write_text("print('hello')")
                (root/".env").write_text("SECRET=hidden")
                (root/"secret.py").write_text("SECRET=hidden")
                (root/"alias.py").symlink_to(root/"secret.py")
                self.assertEqual(list(read_project(root)),["app.py"])
                run("Set project: "+folder)
                run("Review my project")
                self.assertIn("app.py",ctrl.local_model.request.call_args.args[0]["messages"][-1]["content"])
                run("Calculate 5+7; Review my project")
        finally:
            ctrl.close()

    def test_vision_is_explicit_and_bounded(self):
        store=CompanionStore(":memory:")
        backend=FakeDesktop()
        model=Mock()
        model.model="vision"
        model.request.return_value={"message":{"content":"A window."}}
        store.set("vision","test-vision")
        try:
            with patch("neuroos.planners.LocalModelPlanner",return_value=model):
                result=execute_companion(parse_companion("Explain my screen"),store,None,backend,None,lambda:False,Mock())
            image=model.request.call_args.args[0]["messages"][-1]["images"][0]
            self.assertTrue(base64.b64decode(image).startswith(b"\xff\xd8"))
            self.assertEqual(result["text"],"A window.")
        finally:
            store.close()


class OptionalIntegrationsTests(unittest.TestCase):
    def test_home_only_linked_lights_and_verified_state(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"home.json"
            path.write_text(json.dumps({"origin":"https://home.example:8123","token":"fixture","lights":{"living room":"light.living_room"}}))
            path.chmod(0o600)
            request=Mock(side_effect=[[],{"entity_id":"light.living_room","state":"on"}])
            result=execute_home(parse_home("Turn on living room light"),lambda:False,Mock(),path=path,request=request)
            self.assertEqual(result["status"],"completed")
            self.assertEqual(request.call_args_list[0].args[1:],("POST","/api/services/light/turn_on",{"entity_id":"light.living_room"}))
            with self.assertRaises(ValueError):
                execute_home(parse_home("Turn off bedroom light"),lambda:False,Mock(),path=path,request=request)
            self.assertEqual(request.call_count,2)
            with self.assertRaises(ValueError):
                _origin("http://home.example")

    def test_mobile_read_only_authentication(self):
        store=CompanionStore(":memory:")
        store.reminder("<script>alert(1)</script>","in 10 minutes")
        self.assertIn("&lt;script&gt;",render(store.snapshot()))
        self.assertNotIn("<script>alert",render(store.snapshot()))
        with self.assertRaises(ValueError):
            make_mobile_server("0.0.0.0",0,"secret",store)
        server=make_mobile_server("127.0.0.1",0,"test-token",store)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def request(method,path,auth=False):
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
            headers={"Authorization":"Basic "+base64.b64encode(b"neuroos:test-token").decode()} if auth else {}
            try:
                conn.request(method,path,headers=headers)
                response=conn.getresponse()
                return response.status,response.read()
            finally:
                conn.close()
        try:
            self.assertEqual(request("GET","/")[0],401)
            self.assertEqual(request("GET","/briefing.json",True)[0],200)
            self.assertEqual(request("GET","/api/start",True)[0],404)
            self.assertEqual(request("POST","/api/start",True)[0],501)
        finally:
            server.shutdown(); server.server_close(); store.close(); thread.join(2)


if __name__=="__main__":
    unittest.main()
