"""Offline public-beta tests: research source handling, files, setup, privacy."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from neuroos import research,onboarding
from neuroos.memory import Memory
from neuroos.workspace_tasks import parse_workspace,execute_workspace,checked_path,save_in_place
from neuroos.missions import Cancelled

class PublicBetaTests(unittest.TestCase):
    def test_research_url_filters_local_and_unsafe_destinations(self):
        for url in ["http://example.com","https://127.0.0.1","https://a.local","https://user:pass@example.com","https://example.com:8443","file:///etc/passwd","https://example.com/\\x"]:
            with self.subTest(url=url),self.assertRaises(ValueError):research.public_url(url)
        self.assertEqual(research.public_url("https://example.com/a?x=1#tag"),"https://example.com/a?x=1")
        with patch("neuroos.research.socket.getaddrinfo",return_value=[(2,1,6,"",("192.168.1.1",443))]):
            with self.assertRaises(ValueError):research.public_ip("example.com")

    def test_redirect_revalidated_without_following_private_host(self):
        conn=Mock()
        conn.getresponse.return_value.status=302
        conn.getresponse.return_value.getheader.return_value="https://localhost/"
        with patch("neuroos.research.public_ip",return_value="93.184.216.34"),patch("neuroos.research.PinnedHTTPS",return_value=conn) as constructor:
            with self.assertRaises(ValueError):research.fetch("https://example.com")
            constructor.assert_called_once()

    def test_public_research_parallel_collection_and_source_links(self):
        html='<a class="result__a" href="https://example.com/jobs">Job listing</a>'
        article="<title>Verified page</title><script>evil</script><p>"+("Internship requirements Python data analysis. "*8)+"</p>"
        reader=Mock(side_effect=lambda url,*a,**kw:(url,"text/html",html if "duckduckgo" in url else article))
        with patch.dict(os.environ,{"NEUROOS_BRAVE_SEARCH_KEY":""}):
            sources=research.collect("AI internships",lambda:False,lambda *a:None,reader=reader)
        self.assertEqual(sources[0].status,"page read")
        self.assertNotIn("evil",sources[0].text)
        model=Mock(model="fake")
        model.request.return_value={"message":{"content":"The listing mentions Python [1]."}}
        report=research.summarize(model,"AI internships",sources,lambda:False,"Private resume details")
        self.assertIn("https://example.com/jobs",report)
        self.assertNotIn("Private resume details",str(reader.call_args_list))
        self.assertIn("Private resume details",str(model.request.call_args))

    def test_blocked_search_is_not_fake_research(self):
        with patch.dict(os.environ,{"NEUROOS_BRAVE_SEARCH_KEY":""}):
            with self.assertRaises(RuntimeError):research.collect("jobs",lambda:False,lambda *a:None,reader=lambda url,*a,**k:(url,"text/html","blocked"))
        self.assertRaises(Cancelled,research.collect,"jobs",lambda:True,lambda *a:None)

    def test_preferences_persist_and_are_not_credentials(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"db.sqlite"
            mem=Memory(path);mem.remember("preferred role","ML intern")
            with self.assertRaises(ValueError):mem.remember("api key","abc")
            mem.close()
            mem=Memory(path);self.addCleanup(mem.close)
            self.assertEqual(mem.preferences(),{"preferred role":"ML intern"})
            mem.forget("preferred role")
            self.assertEqual(mem.preferences(),{})

    def test_in_place_edit_backup_and_stale_file_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"draft.md";path.write_text("Original")
            backup=save_in_place(path,"Original","Edited",lambda:False)
            self.assertEqual(backup.read_text(),"Original")
            self.assertEqual(path.read_text(),"Edited")
            with self.assertRaises(ValueError):save_in_place(path,"Original","Wrong",lambda:False)
            self.assertEqual(path.read_text(),"Edited")

    def test_read_and_edit_document_route(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"draft.txt";path.write_text("Old text")
            model=Mock(model="fake")
            model.request.return_value={"message":{"content":json.dumps({"text":"New text"})}}
            mem=Memory(":memory:");self.addCleanup(mem.close)
            task=parse_workspace(f"Edit file in place: {path} | improve this")
            result=execute_workspace(task,model,mem,lambda:False,lambda *a:None)
            self.assertEqual(path.read_text(),"New text")
            self.assertIn("backup",result["detail"])
            self.assertEqual(execute_workspace(parse_workspace(f"Read file: {path}"),model,mem,lambda:False,lambda *a:None)["text"],"New text")
            with self.assertRaises(ValueError):checked_path("relative.txt")

    def test_resume_path_registration_and_query_excludes_resume(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"resume.txt";path.write_text("Python; private contact details")
            mem=Memory(":memory:");self.addCleanup(mem.close)
            execute_workspace(parse_workspace(f"Set resume: {path}"),None,mem,lambda:False,lambda *a:None)
            mission=parse_workspace("Find AI internships in India and compare with my resume")
            self.assertEqual(mission.content,"AI internships in India")
            with patch("neuroos.workspace_tasks.research.collect",return_value=[research.Source("https://example.com","Job",text="Python job")]) as collect,patch("neuroos.workspace_tasks.research.summarize",return_value="Matched Python") as summarize,patch("neuroos.workspace_tasks.artifact",return_value={"path":"fake.md","name":"fake.md"}):
                execute_workspace(mission,Mock(),mem,lambda:False,lambda *a:None)
                self.assertNotIn("private contact",str(collect.call_args))
                self.assertIn("private contact",str(summarize.call_args))

    def test_setup_roundtrip_permission_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"installation.json"
            self.assertIsNone(onboarding.settings(p))
            config=dict(onboarding.DEFAULT)
            onboarding.save_settings(config,p)
            self.assertEqual(onboarding.settings(p),config)
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
            self.assertFalse(config["native_agent"])
            self.assertFalse(config["personal_whatsapp"])
            self.assertFalse(config["screen_preview"])
            p.write_text('{"model":"cloud"}')
            with self.assertRaises(ValueError):onboarding.settings(p)

    def test_existing_ollama_not_stopped_or_restarted(self):
        with patch("neuroos.onboarding.ollama_ready",return_value=True),patch("neuroos.onboarding.subprocess.Popen") as popen:
            with onboarding.local_service():pass
            popen.assert_not_called()

if __name__=="__main__":unittest.main()
