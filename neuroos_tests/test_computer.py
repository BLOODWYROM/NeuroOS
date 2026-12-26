import base64
import io
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from PIL import Image

from neuroos.computer import Computer, checked_frame, validate_input
from neuroos.sandbox import DockerConfig


def screen():
    file=io.BytesIO()
    Image.new("RGB",(1120,700),"navy").save(file,"PNG")
    return {"png":base64.b64encode(file.getvalue()).decode()}


class InputTests(unittest.TestCase):
    def test_bounded_operations(self):
        for bad in [None,{"action":[]},{"action":"shell"},{"action":"launch","app":"unknown"},
                    {"action":"read","name":"secret"},{"action":"key","key":"Return --repeat 12"},
                    {"action":"type","text":"unapproved\n"},{"action":"click","x":1120,"y":0,"button":1,"count":1},
                    {"action":"scroll","x":0,"y":0,"steps":0},{"action":"move","x":False,"y":5},
                    {"action":"drag","x":10,"y":10,"end_x":11,"end_y":-2},{"action":"view","extra":1}]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                validate_input(bad)
        with self.assertRaises(ValueError):
            validate_input({"action":"read","name":"../outside"},files=True)
        validate_input({"action":"key","key":"ctrl+shift+s"})

    def test_input_cannot_be_replayed_on_identical_pixels(self):
        c=Computer.__new__(Computer)
        c.epoch="first";c.actions=0;c.started=time.monotonic()
        with patch.object(c,"_rpc",return_value=screen()) as rpc:
            rev=c.perform({"action":"view"})["revision"]
            after=c.perform({"action":"key","key":"End"},rev)
            self.assertNotEqual(after["revision"],rev)
            with self.assertRaisesRegex(ValueError,"changed"):
                c.perform({"action":"key","key":"Return"},rev)
            self.assertEqual(sum(x.args[0]["action"]=="key" for x in rpc.call_args_list),1)


@unittest.skipUnless(os.getenv("NEUROOS_TEST_COMPUTER_IMAGE"),"Requires a real isolated graphical computer image")
class LiveComputerTests(unittest.TestCase):
    def test_real_x11_keyboard_pointer_files_and_isolation(self):
        config=DockerConfig(os.environ["NEUROOS_TEST_COMPUTER_IMAGE"],os.getenv("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock"))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            one=Computer(config,root/"one",lambda:False)
            try:
                def view():
                    return one.perform({"action":"view"})
                initial=view()
                self.assertGreater(len(checked_frame(initial["png"])),1000)
                typed=one.perform({"action":"type","text":"printf 'verified' > /workspace/probe.txt"},initial["revision"])
                self.assertNotEqual(initial["png"],typed["png"])
                one.perform({"action":"key","key":"Return"},typed["revision"])
                time.sleep(.35)
                self.assertEqual(one.perform({"action":"read","name":"probe.txt"},view()["revision"]),b"verified")
                upload={"action":"put","file":"YWJj","name":"draft.txt"}
                one.perform(upload,view()["revision"])
                self.assertEqual(one.perform({"action":"read","name":"draft.txt"},view()["revision"]),b"abc")
                before=view()
                one.perform({"action":"launch","app":"calculator"},before["revision"])
                time.sleep(.4)
                calc=view()
                self.assertNotEqual(before["png"],calc["png"])
                one.perform({"action":"click","x":200,"y":220,"button":1,"count":1},calc["revision"])
                two=Computer(config,root/"two",lambda:False)
                try:
                    other=two.perform({"action":"view"})
                    with self.assertRaisesRegex(ValueError,"Guest could not"):
                        two.perform({"action":"read","name":"probe.txt"},other["revision"])
                finally:
                    two.close()
            finally:
                one.close()
            self.assertFalse(list(root.rglob("neuroos-*.json")))


class ControlTests(unittest.TestCase):
    def setUp(self):
        from neuroos.work_store import WorkStore
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = WorkStore(directory.name)

    def test_job_consent_and_followups(self):
        for options in ({"direct_chat":True},{"network_allowed":True},{"external_model_allowed":True},
                        {"mcp_allowed":True},{"connector_allowed":True},{"requested_model":"other"}):
            with self.assertRaises(ValueError):
                self.store.create("Desktop",computer_mode="agent",**options)
        job = self.store.create("hello",computer_mode="manual",effort="auto",output_check="auto")
        self.assertFalse(job["direct_chat"])
        self.assertEqual(job["status"],"paused")
        self.assertIsNone(self.store.claim())
        self.store.cancel(job["id"])
        for permission in ("network_allowed","external_model_allowed"):
            with self.assertRaises(ValueError):
                self.store.create("repeat",parent_id=job["id"],**{permission:True})

    def test_private_socket(self):
        from neuroos.computer_service import ComputerService, computer_request
        job = self.store.create("Manual",computer_mode="manual")["id"]
        service = ComputerService(self.store,object())
        try:
            service.start()
        except PermissionError:
            if os.getenv("CI") or os.getenv("NEUROOS_TEST_COMPUTER_IMAGE"):
                raise
            self.skipTest("This executor denies AF_UNIX. Required in CI.")
        self.addCleanup(service.close)
        self.assertEqual(service.path.stat().st_mode & 0o777,0o600)
        with self.assertRaisesRegex(ValueError,"No active desktop"):
            computer_request(self.store,job,{"action":"view"})

    def test_control_handoff(self):
        from neuroos.computer_service import ComputerService, computer_request
        job = self.store.create("Manual",computer_mode="manual")["id"]
        service = ComputerService(self.store,object())
        self.addCleanup(service.close)
        def send(data):
            return service.manual(job,data)
        with self.assertRaises(ValueError):
            send({"action":"view"})
        with patch("neuroos.computer_service.Computer") as guest:
            instance = guest.return_value
            instance.perform.return_value = {**screen(),"revision":"r"}
            first = send({"action":"take"})
            second = send({"action":"take"})
            action = {"action":"input","revision":"r","command":{"action":"type","text":"private keystrokes"}}
            with self.assertRaises(ValueError):
                send({**action,"control":first["control"]})
            action["control"] = second["control"]
            send(action)
            self.assertNotIn("private keystrokes",str(self.store.get(job)))
            self.store.resume(job)
            with self.assertRaises(ValueError):
                send(action)
            self.store.pause(job)
            with self.assertRaises(ValueError):
                send(action)
            self.store.cancel(job)
            service.reap()
            instance.close.assert_called_once()
            self.assertFalse(service.sessions)

    def test_exact_approval_and_evidence(self):
        from neuroos.work_runtime import WorkRuntime
        from unittest.mock import Mock
        job = self.store.create("Open calculator",computer_mode="agent")["id"]
        model = Mock(vision_model="vision")
        model.name_for_job.return_value = "vision"
        desktop = Mock()
        desktop.agent.return_value = {**screen(),"revision":"rev","seconds":10,"actions":0}
        def decide(job,context):
            self.assertTrue(context["_images"])
            seq = context["desktop"]["screen"]
            if job["rounds"]==0:
                return {"kind":"tools","calls":[{"tool":"computer_control","arguments":{
                    "screen":seq,"command_json":'{"action":"launch","app":"calculator"}'}}]}
            return {"kind":"answer","text":"Calculator opened","evidence":[] if job["rounds"]==1 else [seq]}
        model.decide.side_effect = decide
        runtime = WorkRuntime(self.store,model,computers=desktop)
        runtime.run(self.store.claim())
        self.assertEqual(desktop.agent.call_count,1)
        pending = self.store.get(job)["pending"]
        self.assertEqual(pending["call"]["tool"],"computer_control")
        self.store.decide(job,True,pending["id"])
        runtime.run(self.store.claim())
        desktop.agent.assert_called_with(job,{"action":"launch","app":"calculator"},"rev")
        self.assertEqual(desktop.agent.call_count,2)
        self.assertEqual(self.store.get(job)["status"],"delivered")
        self.assertEqual(model.decide.call_count,3)


@unittest.skipUnless(os.getenv("NEUROOS_TEST_COMPUTER_UI")=="1","Requires Chromium and a configured guest runtime")
class DesktopDashboardTests(unittest.TestCase):
    def test_takeover_through_workspace(self):
        import subprocess
        import sys
        import threading
        from playwright.sync_api import sync_playwright,expect
        from neuroos.server import make_server
        with tempfile.TemporaryDirectory() as root:
            server,controller = make_server(0,":memory:",root)
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            if os.getenv("NEUROOS_TEST_VM_BUNDLE"):
                from hashlib import sha256
                bundle=Path(os.environ["NEUROOS_TEST_VM_BUNDLE"])
                digest=sha256((bundle/"SHA256SUMS").read_bytes()).hexdigest()
                options=["--vm-bundle",str(bundle),"--computer-runtime",os.environ["NEUROOS_TEST_VM_RUNTIME"],
                         "--computer-image","sha256:"+digest]
            else:
                options=["--computer-image",os.environ["NEUROOS_TEST_COMPUTER_IMAGE"],
                         "--docker-socket",os.getenv("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock")]
            worker = subprocess.Popen([sys.executable,"-m","neuroos","worker","--work-dir",root,
                                       "--model","local",*options])
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch()
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror",lambda e:errors.append(str(e)))
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    expect(page.locator("#computer-mode")).to_be_visible(timeout=20000)
                    page.select_option("#computer-mode","manual")
                    page.fill("#objective","Use a private desktop")
                    page.click("#submit-job")
                    page.click("#computer-take")
                    expect(page.locator("#computer-screen")).to_be_visible(timeout=65000)
                    expect(page.locator("#computer-screen")).to_have_js_property("naturalWidth",1120)
                    page.click("#computer-input summary")
                    page.set_input_files("#computer-file",{"name":"seed.txt","mimeType":"text/plain","buffer":b"Floki"})
                    page.click("#computer-upload")
                    expect(page.locator("#computer-status")).to_contain_text("Upload verified")
                    page.fill("#computer-text","cat seed.txt > result.txt && printf ' live' >> result.txt")
                    page.click("#computer-send")
                    expect(page.locator("#computer-text")).to_have_value("")
                    page.click('[data-key="Return"]')
                    expect(page.locator("#computer-info")).to_contain_text("3/600")
                    page.fill("#computer-name","result.txt")
                    with page.expect_download(timeout=10000) as result:
                        page.click("#computer-download")
                    self.assertEqual(result.value.path().read_bytes(),b"Floki live")
                    expect(page.locator("#computer-info")).to_contain_text("4/600")
                    page.locator("#computer-screen").click()
                    expect(page.locator("#computer-info")).to_contain_text("5/600")
                    page.keyboard.type("echo hello")
                    page.keyboard.press("Enter")
                    expect(page.locator("#computer-info")).to_contain_text("7/600")
                    page.set_viewport_size({"width":390,"height":800})
                    bounds=page.locator("#computer-screen").bounding_box()
                    self.assertLessEqual(bounds["x"]+bounds["width"],390)
                    page.locator("#job-actions").get_by_text("Cancel",exact=True).click()
                    expect(page.locator("#computer-panel")).to_be_hidden()
                    self.assertEqual(errors,[])
                    browser.close()
                for _ in range(100):
                    if not list(Path(root).rglob("neuroos-*.json")):
                        break
                    time.sleep(.1)
                self.assertFalse(list(Path(root).rglob("neuroos-*.json")))
                self.assertIsNone(worker.poll())
            finally:
                worker.terminate()
                worker.wait(timeout=40)
                server.shutdown()
                server.server_close()
                thread.join()
                controller.memory.close()


class VisionProtocolTests(unittest.TestCase):
    def test_invalid_vision_response_pauses_for_manual_control(self):
        from neuroos.work_runtime import WorkRuntime,OllamaGateway
        from neuroos.work_store import WorkStore
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as root:
            store=WorkStore(root)
            job=store.create("Open editor",computer_mode="agent")
            desktop=Mock()
            desktop.agent.return_value={**screen(),"revision":"r","seconds":10,"actions":0}
            runtime=WorkRuntime(store,OllamaGateway("local",vision_model="local"),computers=desktop)
            with patch("neuroos.work_runtime.LocalModelPlanner.request",return_value={
                    "done_reason":"length","message":{"content":"sensitive raw output"}}) as request:
                runtime.run(store.claim())
                self.assertEqual(request.call_count,2)
            desktop.agent.assert_called_once_with(job["id"],{"action":"view"},None)
            result=store.get(job["id"])
            self.assertEqual(result["status"],"paused")
            self.assertNotIn("sensitive raw output",str(result))

    def test_truncated_response_cannot_execute_even_if_prefix_parses(self):
        from neuroos.computer_vision import parse_response
        from neuroos.workflow import Feedback
        command='{"action":"launch","app":"terminal"}'
        with self.assertRaises(Feedback):
            parse_response({"message":{"content":command},"done_reason":"length"},4)
        with self.assertRaises(Feedback):
            parse_response({"message":{"content":command[:-1]}},4)
        self.assertEqual(parse_response({"message":{"content":command},"done_reason":"stop"},4)
                         ["calls"][0]["arguments"]["screen"],4)

    def test_schema_enforces_one_operation(self):
        from jsonschema import Draft202012Validator
        from neuroos.computer_vision import action_schema
        schema=action_schema()
        Draft202012Validator.check_schema(schema)
        check=Draft202012Validator(schema)
        for good in ({"action":"view"},{"action":"launch","app":"calculator"},
                     {"action":"click","x":15,"y":15,"button":1,"count":1},{"action":"answer","text":"Ready"}):
            check.validate(good)
        for bad in ({"action":"click"},{"action":"launch","app":"calculator","text":"extra"},
                    {"action":"read","name":"file.txt"},{"action":"type","text":12}):
            self.assertFalse(check.is_valid(bad))

    def test_screen_binding_and_mixed_tasks(self):
        from neuroos.computer_vision import decision,desktop_turn
        context={"desktop":{"screen":17}}
        self.assertTrue(desktop_turn(context))
        self.assertFalse(desktop_turn({**context,"required_output_formats":["pdf"]}))
        self.assertFalse(desktop_turn({**context,"repository":{"files":4}}))
        self.assertEqual(decision({"action":"answer","text":"done"},17)["evidence"],[17])
        call=decision({"action":"launch","app":"editor"},17)["calls"][0]
        self.assertEqual(call["arguments"]["screen"],17)
        self.assertEqual(call["tool"],"computer_control")
        for bad in ({"action":"read","name":"notes.txt"},{"action":"answer","text":"a","evidence":[1]}):
            with self.assertRaises(ValueError):
                decision(bad,17)


@unittest.skipUnless(os.getenv("NEUROOS_TEST_DESKTOP_VISION"),"Requires local vision model and desktop")
class LiveVisionTests(unittest.TestCase):
    def test_authorized_application_launch(self):
        import json
        from neuroos.work_store import WorkStore
        from neuroos.work_runtime import WorkRuntime,OllamaGateway
        from neuroos.computer_service import ComputerService
        model=os.environ["NEUROOS_TEST_DESKTOP_VISION"]
        config=DockerConfig(os.environ["NEUROOS_TEST_COMPUTER_IMAGE"],os.getenv("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock"))
        with tempfile.TemporaryDirectory() as root:
            store=WorkStore(root)
            desktop=ComputerService(store,config)
            desktop.start()
            try:
                runtime=WorkRuntime(store,OllamaGateway(model,vision_model=model),computers=desktop)
                job=store.create("Open the calculator application once. When its window appears, tell me which app opened.",
                                 effort="auto",computer_mode="agent")
                runtime.run(store.claim())
                before=store.get(job["id"])
                self.assertEqual(before["status"],"awaiting_approval",before["events"][-5:])
                proposal=before["pending"]
                self.assertEqual(proposal["call"]["tool"],"computer_control")
                self.assertEqual(json.loads(proposal["call"]["arguments"]["command_json"]),
                                 {"action":"launch","app":"calculator"})
                self.assertEqual(desktop.sessions[job["id"]].actions,0)
                # Authorize only the isolated calculator launch checked above.
                store.decide(job["id"],True,proposal["id"])
                runtime.run(store.claim())
                after=store.get(job["id"])
                self.assertEqual(after["status"],"delivered",after["events"][-6:])
                self.assertIn("calc",after["output"].lower())
                self.assertEqual(desktop.sessions[job["id"]].actions,1)
                frames=[e["result"]["artifact"]["sha256"] for e in after["events"] if e["kind"]=="receipt" and e["ok"]]
                self.assertNotEqual(frames[0],frames[-1])
                self.assertGreaterEqual(sum(e["kind"]=="usage" for e in after["events"]),2)
            finally:
                desktop.close()


@unittest.skipUnless(os.getenv("NEUROOS_TEST_COMPUTER_UI")=="1","Requires hosted graphical integration environment")
class HostedDesktopTests(unittest.TestCase):
    def test_private_tls_desktop_and_account_shutdown(self):
        import http.client
        import json
        import re
        import ssl
        import subprocess
        import sys
        import threading
        from neuroos.identity import IdentityStore
        from neuroos.operations import worker_status
        from neuroos.release_check import _accounts
        from neuroos.server import make_server
        from neuroos_tests.test_identity import certificate

        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            identities=IdentityStore(root,"https://127.0.0.1")
            uid=identities.provision("owner","desktop owner test","admin")
            work=identities.workspace_path(uid)
            cert,key=certificate(root)
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert,key)
            server,_=make_server(0,":memory:",identity=identities,tls_context=tls)
            identities.host=f"127.0.0.1:{server.server_port}"
            identities.origin="https://"+identities.host
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            image=os.environ["NEUROOS_TEST_COMPUTER_IMAGE"]
            worker=subprocess.Popen([sys.executable,"-m","neuroos","worker","--work-dir",str(work),
                                     "--model","local","--computer-image",image,
                                     "--docker-socket",os.getenv("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock")])

            def request(path,body=None,auth=None):
                client=http.client.HTTPSConnection("127.0.0.1",server.server_port,timeout=80,
                                                   context=ssl.create_default_context(cafile=str(cert)))
                headers={"Origin":identities.origin,"Content-Type":"application/json"}
                if auth:
                    headers.update({"Cookie":auth[0],"X-NeuroOS-Token":auth[1]})
                try:
                    client.request("POST" if body else "GET",path,json.dumps(body) if body else None,headers)
                    result=client.getresponse()
                    return result.status,result.read(),result.getheader("Set-Cookie")
                finally:
                    client.close()

            def login(username,password):
                code,_,cookie=request("/api/login",{"username":username,"password":password})
                self.assertEqual(code,200)
                cookie=cookie.split(";")[0]
                _,html,_=request("/",auth=(cookie,""))
                token=re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()
                return cookie,token

            try:
                for _ in range(300):
                    if worker_status(work)["capabilities"].get("computer"):
                        break
                    time.sleep(.2)
                self.assertEqual(_accounts(root,True,computer_image=image)["online_workers"],1)
                with self.assertRaises(ValueError):
                    _accounts(root,True,computer_image=image,computer_runtime="kata-runtime")
                self.assertNotIn("computer_image",worker_status(work)["capabilities"])
                identities.provision("guest","desktop guest test")
                owner=login("owner","desktop owner test")
                guest=login("guest","desktop guest test")
                job={"goal":"Private computer","effort":"medium","approve_writes":False,"computer_mode":"manual"}
                code,body,_=request("/api/work/jobs",job,owner)
                self.assertEqual(code,201,body[:200])
                endpoint="/api/work/jobs/"+json.loads(body)["id"]+"/computer"
                code,body,_=request(endpoint,{"action":"take"},owner)
                self.assertEqual(code,200,body[:200])
                self.assertGreater(len(checked_frame(json.loads(body)["png"])),1000)
                self.assertEqual(request(endpoint,{"action":"view"},guest)[0],400)
                identities.set_enabled("owner",False)
                self.assertEqual(request(endpoint,{"action":"view"},owner)[0],403)
                for _ in range(100):
                    if not list(work.rglob("neuroos-*.json")):
                        break
                    time.sleep(.1)
                self.assertFalse(list(work.rglob("neuroos-*.json")))
            finally:
                worker.terminate()
                worker.wait(timeout=40)
                server.shutdown()
                server.server_close()
                thread.join()


class DeliveryTests(unittest.TestCase):
    def test_expiry_requires_a_user_to_restart(self):
        from neuroos.computer_service import ComputerService
        from neuroos.work_store import WorkStore
        with tempfile.TemporaryDirectory() as root,patch("neuroos.computer_service.Computer") as guest:
            store=WorkStore(root)
            job=store.create("Look at the desktop",computer_mode="agent")["id"]
            store.claim()
            service=ComputerService(store,object())
            service.agent(job,{"action":"view"})
            guest.return_value.alive.return_value=False
            with self.assertRaisesRegex(ValueError,"No active desktop"):
                service.agent(job,{"action":"view"})
            self.assertEqual(guest.call_count,1)
            service.close()

    def test_approved_export_and_fresh_final_image(self):
        from neuroos.work_store import WorkStore
        from neuroos.work_runtime import WorkRuntime
        from neuroos.computer_vision import decision
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as root:
            store=WorkStore(root)
            job=store.create("Export notes",computer_mode="agent")["id"]
            desktop=Mock()
            desktop.agent.return_value={**screen(),"revision":"current","seconds":10,"actions":0}
            desktop.export_text.return_value="recorded in guest\n"
            desktop.current.side_effect=[False, True]
            model=Mock(vision_model="vision")
            model.name_for_job.return_value="vision"
            def decide(job,context):
                command=({"action":"export","name":"notes.txt"} if job["rounds"]==0 else
                         {"action":"answer","text":"Saved notes."})
                return decision(command,context["desktop"]["screen"])
            model.decide.side_effect=decide
            runtime=WorkRuntime(store,model,computers=desktop)
            runtime.run(store.claim())
            desktop.export_text.assert_not_called()
            proposal=store.get(job)["pending"]
            self.assertEqual(proposal["call"]["tool"],"computer_export")
            store.decide(job,True,proposal["id"])
            runtime.run(store.claim())
            desktop.export_text.assert_called_once_with(job,"notes.txt","current")
            self.assertEqual((store.artifact_dir(job)/"notes.txt").read_bytes(),b"recorded in guest\n")
            self.assertEqual(desktop.current.call_count,2)
            self.assertEqual(store.get(job)["status"],"delivered")
            self.assertEqual(model.decide.call_count,3)
            with self.assertRaises(ValueError):
                decision({"action":"export","name":"../bad.txt"},4)
            with self.assertRaises(ValueError):
                decision({"action":"export","name":"notes.zip"},4)
