"""Website discovery unit and mission integration tests (no live network)."""
import http.client
import unittest
from unittest.mock import Mock,patch

from neuroos.missions import (AppLaunchRejected, Cancelled, MacTools, Mission,
                              MissionExecutor, parse_mission, website_url)
from neuroos.sites import SiteResolution, resolve_site


def search_item(name="Khan Academy", qid="Q123"):
    return {"id":qid,"label":name,"match":{"type":"label","text":name}}


def site_claim(url,rank="normal"):
    return {"rank":rank,"mainsnak":{"datavalue":{"value":url,"type":"string"}}}


def entity(*claims):
    return {"entities":{"Q123":{"claims":{"P856":list(claims)}}}}


class ResolverTests(unittest.TestCase):
    def test_unknown_name_uses_exact_directory_entity_and_site_claim(self):
        request=Mock(side_effect=[{"search":[search_item()]},entity(site_claim("https://www.khanacademy.org/"))])
        answer=resolve_site("Khan Academy",website_url,request=request)
        self.assertEqual(answer,SiteResolution("https://www.khanacademy.org/","wikidata","Khan Academy"))
        self.assertEqual(request.call_args_list[0].args[0]["search"],"Khan Academy")
        self.assertEqual(request.call_args_list[1].args[0]["ids"],"Q123")
        self.assertEqual(request.call_args_list[1].args[0]["props"],"claims")

    def test_ambiguous_and_near_matches_open_search_not_guessed_domain(self):
        for result in [{"search":[]},{"search":[search_item("Khan Academy Kids")]},
                       {"search":[search_item(),search_item(qid="Q456")]}]:
            with self.subTest(result=result):
                request=Mock(return_value=result)
                answer=resolve_site("Khan Academy",website_url,request=request)
                self.assertEqual(answer.source,"search")
                self.assertEqual(answer.url,"https://www.google.com/search?q=Khan+Academy+official+website")
                request.assert_called_once()

    def test_preferred_rank_and_non_deprecated_url(self):
        request=Mock(side_effect=[{"search":[search_item()]},
            entity(site_claim("https://old.example.org/","deprecated"),
                   site_claim("https://example.org/","normal"),
                   site_claim("https://new.example.org/","preferred"))])
        self.assertEqual(resolve_site("Khan Academy",website_url,request=request).url,"https://new.example.org/")

    def test_unsafe_ambiguous_and_malformed_directory_values_fall_back(self):
        for payload in [
            entity(site_claim("http://example.org/")),entity(site_claim("file:///tmp/a")),
            entity(site_claim("https://name:secret@example.org/")),entity(site_claim("https://127.0.0.1/")),
            entity(site_claim("https://example.org/?action=delete")),entity(site_claim("https://example.org/#pay")),
            entity(site_claim("https://example.org/"),site_claim("https://different.org/")),
            {"entities":None},entity({"rank":"normal","mainsnak":None}),
        ]:
            with self.subTest(payload=payload):
                request=Mock(side_effect=[{"search":[search_item()]},payload])
                self.assertEqual(resolve_site("Khan Academy",website_url,request=request).source,"search")

    def test_network_error_and_cancellation_do_not_guess(self):
        request=Mock(side_effect=TimeoutError("offline"))
        self.assertEqual(resolve_site("Khan Academy",website_url,request=request).source,"search")
        request.reset_mock()
        self.assertEqual(resolve_site("Khan Academy",website_url,lambda:True,request=request).source,"search")
        request.assert_not_called()

    def test_fixed_host_and_encoded_query(self):
        from neuroos.sites import _directory_request
        with patch("neuroos.sites.http.client.HTTPSConnection") as connect:
            conn=connect.return_value
            conn.getresponse.return_value.status=200
            conn.getresponse.return_value.read.return_value=b'{"search":[]}'
            self.assertEqual(_directory_request({"action":"wbsearchentities","search":"Foo & Bar"}),{"search":[]})
            connect.assert_called_once_with("www.wikidata.org",timeout=4)
            args=conn.request.call_args.args
            self.assertEqual(args[0],"GET")
            self.assertIn("search=Foo+%26+Bar",args[1])
            self.assertIn("User-Agent",conn.request.call_args.kwargs["headers"])
            conn.close.assert_called_once()


class LaunchDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tools=Mock(spec=MacTools)
        self.tools.installed_app.return_value=False
        self.executor=MissionExecutor(self.tools)

    def test_amazon_alias_and_natural_voice_phrasings(self):
        for goal in ["Open Amazon","Open Amazon India","Go to Amazon","I want you to open Amazon",
                     "Open the Amazon website","Open the official website of Amazon"]:
            with self.subTest(goal=goal):
                self.assertEqual(parse_mission(goal).content,"https://www.amazon.in/")
        self.assertEqual(parse_mission("Open Amazon dot com").content,"https://Amazon.com/")

    @patch("neuroos.missions.resolve_site")
    def test_unknown_site_resolves_directly_when_not_installed(self,resolve):
        resolve.return_value=SiteResolution("https://www.khanacademy.org/","wikidata","Khan Academy")
        result=self.executor.execute(parse_mission("Open Khan Academy"),lambda:False,lambda *a:None)
        self.tools.installed_app.assert_called_once_with("Khan Academy")
        self.tools.open_named.assert_not_called()
        self.assertEqual(self.tools.open_website.call_args.args[0],"https://www.khanacademy.org/")
        self.assertIn("directory-listed",result["summary"])

    @patch("neuroos.missions.resolve_site")
    def test_installed_app_keeps_native_priority_and_explicit_website_skips_lookup(self,resolve):
        self.tools.installed_app.return_value=True
        self.tools.open_named.return_value={"name":"Xcode","bundle":"com.apple.dt.Xcode"}
        result=self.executor.execute(parse_mission("Open Xcode"),lambda:False,lambda *a:None)
        self.assertEqual(result["summary"],"Opened Xcode")
        resolve.assert_not_called()
        self.tools.installed_app.reset_mock()
        resolve.return_value=SiteResolution("https://developer.apple.com/xcode/","wikidata","Xcode")
        self.executor.execute(parse_mission("Open Xcode website"),lambda:False,lambda *a:None)
        self.tools.installed_app.assert_not_called()
        resolve.assert_called_once()

    @patch("neuroos.missions.resolve_site")
    def test_unknown_app_bridge_falls_back_to_search_but_explicit_app_does_not(self,resolve):
        self.tools.installed_app.return_value=None
        self.tools.open_named.side_effect=AppLaunchRejected("App missing")
        resolve.return_value=SiteResolution("https://www.google.com/search?q=Unknown+official+website","search","Unknown")
        result=self.executor.execute(parse_mission("Open Unknown"),lambda:False,lambda *a:None)
        self.assertIn("search results",result["summary"])
        self.tools.open_website.assert_called_once()
        resolve.reset_mock()
        with self.assertRaises(AppLaunchRejected):
            self.executor.execute(parse_mission("Open app Unknown"),lambda:False,lambda *a:None)
        resolve.assert_not_called()

    @patch("neuroos.missions.resolve_site")
    def test_newly_discovered_sites_group_with_known_sites_in_selected_browser(self,resolve):
        resolve.return_value=SiteResolution("https://www.khanacademy.org/","wikidata","Khan Academy")
        result=self.executor.execute(parse_mission("Open Amazon and Khan Academy in Chrome"),lambda:False,lambda *a:None)
        self.tools.open_websites.assert_called_once()
        args=self.tools.open_websites.call_args.args
        self.assertEqual(args[0],("https://www.amazon.in/","https://www.khanacademy.org/"))
        self.assertEqual(args[2],"com.google.Chrome")
        self.assertEqual(result["summary"],"2 of 2 launches accepted")
        self.tools.open_named.assert_not_called()

    @patch("neuroos.missions.resolve_site")
    def test_cancel_during_resolve_never_launches(self,resolve):
        from threading import Event
        event=Event()
        def delayed(*args):
            event.set()
            return SiteResolution("https://www.khanacademy.org/","wikidata","Khan Academy")
        resolve.side_effect=delayed
        with self.assertRaises(Cancelled):
            self.executor.execute(parse_mission("Open website Khan Academy"),event.is_set,lambda *a:None)
        self.tools.open_website.assert_not_called()

    def test_invalid_mixed_command_still_rejected_before_discovery(self):
        for goal in ["Open Amazon and delete files","Open Amazon and file:///tmp/foo","Open website https://user:pass@example.org"]:
            with self.subTest(goal=goal), self.assertRaises(ValueError): parse_mission(goal)
