"""Optional real browser gates; explicitly enabled in an equipped environment."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from neuroos.server import make_server
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace
from neuroos.browser import BrowserManager
from neuroos.sandbox import DockerConfig
from neuroos.research import Research,Response

class ReleaseGates(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("NEUROOS_TEST_UI")=="1","Real Playwright UI gate requires installed Chromium")
    def test_browser_ui(self):
        from playwright.sync_api import sync_playwright,expect
        with tempfile.TemporaryDirectory() as root:
            server,controller=make_server(0,":memory:",root)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True)
                    page=browser.new_page(viewport={"width":1365,"height":900});errors=[]
                    page.on("pageerror",lambda error:errors.append(str(error)))
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    expect(page.get_by_role("heading",name="Floki workspace")).to_be_visible()
                    page.locator("#personal-panel summary").click()
                    page.locator("#project-name").fill("Test project")
                    page.locator("#project-form button[type=submit]").click()
                    expect(page.locator("#project-records")).to_contain_text("Test project")
                    page.locator("#skill-import").set_input_files({
                        "name":"review.json","mimeType":"application/json",
                        "buffer":b'{"format":"floki-skill-v1","name":"Brief","instructions":"Keep it concise"}'})
                    expect(page.locator("#skill-review")).to_be_visible()
                    expect(page.locator("#skill-records")).to_be_empty()
                    page.locator("#skill-form button[type=submit]").click()
                    expect(page.locator("#skill-records")).to_contain_text("Brief")
                    with page.expect_download() as saved_skill:
                        page.locator("#skill-records").get_by_text("Export").click()
                    import json
                    self.assertEqual(json.loads(saved_skill.value.path().read_text())["instructions"],"Keep it concise")
                    page.locator("#agent-name").fill("Reporter")
                    page.locator("#agent-instructions").fill("Summarize results")
                    page.locator("#agent-form button[type=submit]").click()
                    expect(page.locator("#agent-records")).to_contain_text("Reporter")
                    page.locator("#schedule-goal").fill("Prepare a report")
                    page.locator("#schedule-mode").select_option("weekdays")
                    page.locator("#schedule-zone").fill("Asia/Kolkata")
                    page.locator("#schedule-time").fill("09:00")
                    page.locator("#schedule-deep").check()
                    expect(page.locator("#schedule-web")).to_be_checked()
                    page.locator("#schedule-form button[type=submit]").click()
                    expect(page.locator("#schedule-records")).to_contain_text("Prepare a report")
                    page.locator("#schedule-records").get_by_text("Pause").click()
                    expect(page.locator("#schedule-records")).to_contain_text("Paused")
                    page.locator("#personal-panel summary").click()
                    page.locator("#objective").fill("Real UI objective <script>not markup</script>")
                    page.locator("#submit-job").click()
                    expect(page.locator("#job-detail")).to_contain_text("Real UI objective")
                    expect(page.locator("#job-list")).to_contain_text("Real UI objective")
                    page.get_by_role("button",name="Cancel",exact=True).click()
                    expect(page.locator("#notifications-title")).to_contain_text("Notifications (1)")
                    page.locator("#notifications-title").click()
                    expect(page.locator("#notification-records")).to_contain_text("Cancelled")
                    page.get_by_role("button",name="Mark all read").click()
                    expect(page.locator("#notifications-title")).to_have_text("Notifications")
                    from neuroos.work_documents import make_document
                    store=WorkStore(root);job=store.list()[0]
                    Workspace(store.artifact_dir(job["id"])).create("report.docx",make_document(".docx","Original title",[{"heading":"Heading","text":"Body"}]))
                    expect(page.locator("#work-artifacts")).to_contain_text("report.docx")
                    page.locator("#work-artifacts").get_by_role("button",name="Preview").click()
                    page.get_by_role("button",name="Edit Office revision").click()
                    first=page.locator("#artifact-editor textarea").first
                    expect(first).to_have_value("Original title")
                    first.fill("Revised from browser")
                    page.get_by_role("button",name="Save 1 changed field(s)").click()
                    expect(page.locator("#artifact-editor")).to_contain_text("Saved report-rev-")
                    expect(page.locator("#work-artifacts")).to_contain_text("report-rev-")
                    from neuroos_tests.test_components_extended import CALC,FORM,TABLE,LINE
                    from neuroos.components import validate_components
                    store.event(job["id"],"components",{"message":"Browser interaction fixture","components":validate_components([CALC,FORM,TABLE,LINE])})
                    output=page.locator(".generated-component output")
                    expect(output).to_have_text("Total: 42")
                    page.get_by_label("Price",exact=False).fill("8")
                    expect(output).to_have_text("Total: 56")
                    page.get_by_label("Price",exact=False).fill("-1")
                    expect(output).to_contain_text("within the stated range")
                    page.get_by_role("button",name="Reset",exact=True).click()
                    expect(output).to_have_text("Total: 42")
                    page.get_by_label("Sort Sales").select_option("1:asc")
                    expect(page.locator(".generated-component tbody tr").first).to_contain_text("Apple")
                    page.get_by_label("Filter Sales").fill("Banana")
                    expect(page.locator(".generated-component tbody tr")).to_have_count(1)
                    expect(page.get_by_role("img",name="Trend line chart")).to_be_visible()
                    page.locator(".generated-component").get_by_label("Name",exact=True).fill("Tester")
                    page.locator(".generated-component").get_by_label("Ready",exact=True).check()
                    page.locator(".generated-component").get_by_label("Choice",exact=True).select_option("B")
                    with page.expect_download() as download:
                        page.get_by_role("button",name="Download responses (JSON)").click()
                    import json
                    payload=json.loads(download.value.path().read_text())
                    self.assertEqual([f["value"] for f in payload["fields"]],["Tester",True,"B"])
                    # Other activity refreshes must not reset interactive inputs.
                    store.event(job["id"],"test",{"message":"refresh"})
                    page.wait_for_timeout(1800)
                    expect(page.locator(".generated-component").get_by_label("Name",exact=True)).to_have_value("Tester")
                    page.locator("#theme-toggle").click()
                    expect(page.locator("html")).to_have_attribute("data-theme","light")
                    page.set_viewport_size({"width":390,"height":844})
                    expect(page.locator("#objective")).to_be_visible()
                    self.assertEqual(errors,[])
                    self.assertEqual(len(WorkStore(root).list()),1)
                    page.set_viewport_size({"width":1280,"height":900})
                    parent=store.create("Make an app",new_project=True)
                    store.claim()
                    from neuroos.repository import Repository
                    Repository(store.repository_dir(parent["id"])).write("main.py","new","print(42)")
                    Workspace(store.artifact_dir(parent["id"])).create("notes.txt",b"Keep me")
                    store.update(parent["id"],"running","answered","Finished",output="Verifiable search term")
                    page.locator("#job-search").fill("verifiable search")
                    expect(page.locator("#job-list .job-item")).to_have_count(1)
                    page.locator("#job-list").get_by_text("Make an app").click()
                    page.get_by_role("button",name="Edit answer").click()
                    page.locator("#writing-content").fill("Revised draft")
                    page.locator("#writing-format").select_option("docx")
                    page.get_by_role("button",name="Save as new file").click()
                    expect(page.locator("#work-artifacts")).to_contain_text("writing-")
                    expect(page.locator("#job-detail")).to_contain_text("Verifiable search term")
                    page.get_by_role("button",name="Continue conversation").click()
                    page.locator("#continue-source").check()
                    page.locator("#reuse-files").get_by_label("notes.txt").check()
                    page.locator("#objective").fill("Add tests")
                    page.locator("#submit-job").click()
                    expect(page.locator("#job-detail")).to_contain_text("Add tests")
                    child=store.list()[0]
                    self.assertEqual(child["parent_id"],parent["id"])
                    self.assertEqual(store.inputs(child["id"])[0]["content"],b"Keep me")
                    self.assertEqual(Repository(store.repository_dir(child["id"]))._read("main.py"),b"print(42)")
                    from neuroos.dashboards import create_dashboard
                    result=create_dashboard(Workspace(store.artifact_dir(child["id"])),{
                        "name":"interactive.html","title":"Offline analysis","components":[CALC,TABLE,
                         {"type":"map","title":"Cities","points":[{"label":"Delhi","lat":28.61,"lon":77.21},
                          {"label":"Mumbai","lat":19.07,"lon":72.87}]}]})
                    # Make the artifact visible before the worker records its receipt.
                    expect(page.locator("#work-artifacts")).to_contain_text("interactive.html")
                    page.locator("#work-artifacts").get_by_role("button",name="Preview").click()
                    expect(page.locator("#artifact-editor output")).to_have_text("Total: 42")
                    store.event(child["id"],"receipt",{"tool":"create_dashboard","ok":True,"result":result})
                    with page.expect_download() as download:
                        page.locator("#work-artifacts").get_by_role("button",name="Download").click()
                    portable=Path(root)/"downloaded.html"
                    download.value.save_as(portable)
                    standalone=browser.new_page()
                    standalone.on("pageerror",lambda error:errors.append(str(error)))
                    standalone.goto(portable.as_uri())
                    standalone.get_by_label("Price",exact=False).fill("5")
                    expect(standalone.locator("output")).to_have_text("Total: 35")
                    standalone.get_by_label("Filter Sales").fill("<script>")
                    expect(standalone.locator("tbody tr")).to_have_count(1)
                    expect(standalone.locator("tbody tr")).to_contain_text("<script>not code</script>")
                    standalone.get_by_label("Select point on Cities").select_option("1")
                    expect(standalone.get_by_text("Mumbai · Latitude",exact=False)).to_be_visible()
                    with standalone.expect_download() as points:
                        standalone.get_by_role("button",name="Download GeoJSON").click()
                    geo=json.loads(points.value.path().read_text())
                    self.assertEqual(geo["features"][1]["geometry"]["coordinates"],[72.87,19.07])
                    standalone.close()
                    self.assertEqual(errors,[])
                    browser.close()
            finally:server.shutdown();server.server_close();thread.join();controller.memory.close()
    @unittest.skipUnless(os.environ.get("NEUROOS_TEST_BROWSER_IMAGE"),"Real browser OCI gate requires trusted Playwright image")
    def test_browser_oci(self):
        class Fixture:
            def request(self,url,**kwargs):
                return Response(url,200,"text/html",b"<html><head><title>Browser fixture</title></head><body><h1>Real Chromium fixture</h1><input placeholder='Search'><a href='/next'>Next</a></body></html>")
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);store=WorkStore(root/"work")
            config=DockerConfig(os.environ["NEUROOS_TEST_BROWSER_IMAGE"],os.environ.get("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock"),seccomp_profile=os.environ.get("NEUROOS_TEST_BROWSER_SECCOMP"))
            manager=BrowserManager(config,root/"recovery")
            a=store.create("browser one",network_allowed=True);b=store.create("browser two",network_allowed=True)
            def navigate(job):
                ws=Workspace(store.artifact_dir(job["id"]));research=Research(store.research_dir(job["id"]),Fixture())
                result=manager.act(job["id"],research,lambda:False,ws,"navigate",{"url":"https://example.com/"})
                self.assertIn("Real Chromium fixture",result["content"]);self.assertTrue(ws.read(result["artifact"]["name"]).startswith(b"\x89PNG"))
                return ws,research,result
            try:
                wa,ra,one=navigate(a);wb,rb,two=navigate(b)
                self.assertNotEqual(one["observation_id"],two["observation_id"])
                field=next(x for x in one["elements"] if x["tag"]=="input")
                after=manager.act(a["id"],ra,lambda:False,wa,"type",{"observation_id":one["observation_id"],"element_id":field["id"],"text":"hello"})
                self.assertNotEqual(after["observation_id"],one["observation_id"])
                with self.assertRaises(ValueError):manager.act(a["id"],ra,lambda:False,wa,"scroll",{"observation_id":one["observation_id"],"pixels":200})
                link=next(x for x in after["elements"] if x["tag"]=="a")
                box=link["bbox"]
                clicked=manager.act(a["id"],ra,lambda:False,wa,"click_at",{"observation_id":after["observation_id"],"x":box["x"]+box["width"]//2,"y":box["y"]+box["height"]//2})
                if clicked["url"]!="https://example.com/next":
                    clicked=manager.act(a["id"],ra,lambda:False,wa,"observe",{})
                self.assertEqual(clicked["url"],"https://example.com/next")
            finally:manager.close()


    @unittest.skipUnless(os.environ.get("NEUROOS_TEST_BROWSER_IMAGE") and os.environ.get("NEUROOS_TEST_PUBLIC_WEB")=="1","Public network browser gate requires configured OCI image and network")
    def test_public_web_and_citations(self):
        from neuroos.research import PublicHTTP
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=WorkStore(root/"work")
            job=store.create("Read the public versioned Playwright policy",network_allowed=True)
            research=Research(store.research_dir(job["id"]),PublicHTTP())
            url="https://raw.githubusercontent.com/microsoft/playwright/v1.66.0/utils/docker/seccomp_profile.json"
            direct=research.open(url)
            self.assertIn("defaultAction",direct["content"])
            config=DockerConfig(os.environ["NEUROOS_TEST_BROWSER_IMAGE"],os.environ.get("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock"),seccomp_profile=os.environ.get("NEUROOS_TEST_BROWSER_SECCOMP"))
            manager=BrowserManager(config,root/"recovery")
            try:
                ws=Workspace(store.artifact_dir(job["id"]))
                page=manager.act(job["id"],research,lambda:False,ws,"navigate",{"url":url})
                self.assertIn("defaultAction",page["content"])
                self.assertTrue(ws.read(page["artifact"]["name"]).startswith(b"\x89PNG"))
                source=page["web_source"]
                citation=research.verify_citations([{"source_id":source["id"],"claim":"The policy specifies a default action","quote":"defaultAction"}],{source["id"]})
                self.assertEqual(citation[0]["url"],url)
                self.assertEqual(citation[0]["method"],"browser_dom")
            finally:manager.close()

    @unittest.skipUnless(os.environ.get("NEUROOS_TEST_LIVE_OLLAMA_MODEL"),"Live Ollama model gate requires installed model")
    def test_live_model_acceptance(self):
        from neuroos.work_runtime import OllamaGateway,WorkRuntime
        with tempfile.TemporaryDirectory() as root:
            store=WorkStore(root)
            gateway=OllamaGateway(os.environ["NEUROOS_TEST_LIVE_OLLAMA_MODEL"],port=int(os.environ.get("NEUROOS_TEST_OLLAMA_PORT","11434")))
            chat=store.create("Reply with a brief greeting.","instant",direct_chat=True)
            WorkRuntime(store,gateway).run(store.claim())
            answer=store.get(chat["id"])
            self.assertEqual(answer["status"],"answered",answer["status"])
            self.assertTrue(answer["output"].strip())
            self.assertTrue(any(e["kind"]=="answer_delta" for e in answer["events"]))
            self.assertTrue(any(e["kind"]=="usage" and e.get("eval_count",0)>0 for e in answer["events"]))
            job=store.create("Use the calculate tool to compute 6*7, then answer with the actual result and cite its receipt.","medium")
            WorkRuntime(store,gateway).run(store.claim())
            result=store.get(job["id"])
            self.assertEqual(result["status"],"delivered",[(e["kind"],e.get("message"),e.get("tool")) for e in result["events"]])
            self.assertRegex(result["output"], r"\b42\b")
            self.assertEqual(sum(e["kind"]=="receipt" and e["tool"]=="calculate" and e["ok"] for e in result["events"]),1)
            self.assertTrue(any(x["kind"]=="receipt" and x["tool"]=="calculate" and x["ok"] and x["result"]["value"]=="42" for x in result["events"]))

            # End-to-end, model-selected file creation, approval, restart and readback.
            import base64
            from neuroos.dashboards import dashboard_schema
            data=b"Region,Sales\nNorth,10\nSouth,7\nNorth,18\n"
            report=store.create("Create an interactive dashboard from sales.csv. Group Sales by Region. "
                                "Use analyze_csv on the attachment and cite its actual receipt when finished.",
                                "medium",approve_writes=True,output_check="dashboard",
                                attachments=[{"name":"sales.csv","base64":base64.b64encode(data).decode()}])
            WorkRuntime(store,gateway).run(store.claim())
            wait=store.get(report["id"])
            self.assertEqual(wait["status"],"awaiting_approval",wait["events"])
            self.assertEqual(wait["pending"]["call"]["tool"],"analyze_csv")
            self.assertEqual(Workspace(store.artifact_dir(report["id"])).list(),[])
            store.decide(report["id"],True,wait["pending"]["id"])
            reopened=WorkStore(root)
            WorkRuntime(reopened,gateway).run(reopened.claim())
            result=reopened.get(report["id"])
            self.assertEqual(result["status"],"delivered",result["events"])
            receipts=[e for e in result["events"] if e["kind"]=="receipt" and e["ok"] and e["tool"]=="analyze_csv"]
            self.assertEqual(len(receipts),1)
            output=receipts[0]["result"]["artifact"]
            workspace=Workspace(reopened.artifact_dir(report["id"]))
            self.assertEqual(workspace.info(output["name"]),output)
            table=dashboard_schema(workspace.read(output["name"]))["components"][0]
            self.assertEqual({row[0]:row[2] for row in table["rows"]},{"North":"28","South":"7"})
