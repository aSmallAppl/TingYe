"""No API credentials, real user words or local model needed."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

import sense_router as router

CONFIG = ("https://api.deepseek.com/chat/completions","deepseek-flash","dummy")
DATA = dict(term="bank", sources=[dict(code="oald9", articles=[dict(head="bank", senses=[
    dict(pos="noun",zh="银行",en="financial institution"),
    dict(pos="noun",zh="岸",en="side of a river")])])])
TEXT = "They walked to the bank."


class RouterTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.ctx = router.Context(DATA,"bank",TEXT)

    def lookup(self, mode="auto"):
        return router.choose(self.folder,self.ctx,mode,session=CONFIG)

    def test_official_flash_receives_selected_fields(self):
        res = Mock()
        res.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"2"}}]}'
        with patch("sense_router.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value = res
            result = router.choose(self.folder,self.ctx,"auto",game=True,session=CONFIG)
            self.assertEqual(result["model"],"api")
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,CONFIG[0])
            payload = json.loads(req.data)
            self.assertEqual(payload["thinking"],{"type":"disabled"})
            self.assertIn("video game",payload["messages"][1]["content"])
            self.assertIn("[bank]",payload["messages"][1]["content"])
            self.assertNotIn("dummy",str(payload))
            self.assertNotIn("银行",str(payload))
            self.assertEqual(result["label"],"DeepSeek")

    def test_saved_ofox_profile_and_cached_source_survive_provider_change(self):
        config = ("https://api.ofox.io/v1/chat/completions","google/example","dummy")
        with patch("sense_router.load_profile",return_value=config) as load, \
                patch("sense_router.urllib.request.build_opener") as opener, \
                patch("sense_router.Local.choose") as local:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"2"}}]}'
            result = router.choose(self.folder,self.ctx,"auto")
            load.assert_called_once_with(self.folder / "explanation.dpapi")
            self.assertEqual((result["label"],result["model"],result["cached"]),("OfoxAI","api",False))
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,config[0])
            self.assertEqual(req.get_header("Authorization"),"Bearer dummy")
            payload = json.loads(req.data)
            self.assertEqual(payload["model"],config[1])
            self.assertNotIn("thinking",payload)
            self.assertNotIn("dummy",str(payload))
            hit = self.lookup()
            self.assertTrue(hit["cached"])
            self.assertEqual(hit["label"],"OfoxAI")
            self.assertEqual(hit["pick"],2)
            lex = Mock()
            lex.describe.return_value = DATA
            self.assertEqual(router.scan(self.folder,lex,[["bank",TEXT]])["api"],1)
            opener.return_value.open.assert_called_once()
            local.assert_not_called()

    def test_compatible_and_loopback_apis(self):
        config = ("https://other.example/v1/chat/completions","some-model","dummy")
        self.assertEqual(router.service(self.folder,config),config)
        loopback = ("http://localhost:11434/v1/chat/completions","local","")
        with patch("sense_router.urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"choices":[{"message":{"content":"1"}}]}'
            result = router.choose(self.folder,self.ctx,"interactive",session=loopback)
            self.assertEqual(result["label"],"问答 API")
            self.assertIsNone(opener.return_value.open.call_args.args[0].get_header("Authorization"))

    def test_invalid_or_disabled_service_stays_offline(self):
        with patch("sense_router.request_sense") as api, patch("sense_router.Local.choose",return_value=1) as local:
            for config in [("http://other.example/chat/completions","model","dummy"),
                           ("https://other.example/chat/completions","model",""),
                           ("https://other.example/chat/completions","","dummy")]:
                self.assertIsNone(router.choose(self.folder,self.ctx,"auto",session=config))
            self.assertIsNone(self.lookup("cached"))
            local.assert_not_called()
            self.assertEqual(self.lookup("local")["model"],"4b")
            api.assert_not_called()

    def test_cache_scope_and_negative_hit(self):
        with patch("sense_router.request_sense",return_value=0) as api, patch("sense_router.worker") as worker:
            self.assertEqual(self.lookup()["pick"],0)
            self.assertTrue(self.lookup("local")["cached"])
            self.assertTrue(self.lookup()["cached"])
            lex=Mock()
            lex.describe.return_value=DATA
            report = router.scan(self.folder,lex,[["bank",TEXT]])
            self.assertEqual(report["api"],1)
            self.assertEqual(report["inferred"],0)
            api.assert_called_once()
            worker.assert_not_called()
        spaced = router.Context(DATA, "bank", TEXT.replace(" ","   "))
        self.assertEqual(self.ctx.key,spaced.key)
        self.assertNotEqual(self.ctx.key,router.Context(DATA,"bank","The bank shut.").key)
        changed = json.loads(json.dumps(DATA))
        changed["sources"][0]["articles"][0]["senses"].reverse()
        self.assertNotEqual(self.ctx.key,router.Context(changed,"bank",TEXT).key)
        with self.assertRaises(ValueError):
            router.confirm(self.folder,self.ctx,"old",2)
        with self.assertRaises(ValueError):
            router.confirm(self.folder,self.ctx,self.ctx.key,3)

    def test_fallback_and_upgrade(self):
        with patch("sense_router.request_sense",side_effect=TimeoutError), patch("sense_router.Local.choose",return_value=1) as local:
            self.assertTrue(self.lookup()["fallback"])
            self.assertTrue(self.lookup()["cached"])
            local.assert_called_once()
        with patch("sense_router.request_sense",return_value=2) as api:
            self.assertEqual(self.lookup()["pick"],2)
            self.assertEqual(self.lookup("local")["pick"],2)
            router.confirm(self.folder,self.ctx,self.ctx.key,0)
            self.assertEqual(self.lookup()["model"],"manual")
            self.assertEqual(self.lookup()["pick"],0)
            api.assert_called_once()

    def test_parallel_windows_deduplicate(self):
        started, finish = Event(), Event()
        def slow(*_):
            started.set()
            finish.wait(3)
            return 2
        with patch("sense_router.request_sense",side_effect=slow) as api, ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.lookup)
            self.assertTrue(started.wait(2))
            second = pool.submit(self.lookup)
            finish.set()
            self.assertEqual(first.result()["pick"],2)
            self.assertTrue(second.result()["cached"])
            api.assert_called_once()

    def test_pending_request_cannot_erase_manual_choice(self):
        def correct(*_):
            router.confirm(self.folder,self.ctx,self.ctx.key,1)
            return 2
        with patch("sense_router.request_sense",side_effect=correct):
            result = self.lookup()
            self.assertEqual((result["model"],result["pick"]),("manual",1))

    def test_batch_never_uses_api_or_loads_gpu_for_hits(self):
        lex=Mock()
        lex.describe.return_value = DATA
        with patch("sense_router.service") as config, patch("sense_router.Local.choose",return_value=2) as local:
            report = router.scan(self.folder,lex,[["bank",TEXT],["bank",TEXT]])
            self.assertEqual((report["inferred"],report["local"]),(1,2))
            local.assert_called_once()
            config.assert_not_called()
        with router.cache(self.folder) as db:
            self.assertNotIn(TEXT,"\n".join(db.iterdump()))
            self.assertFalse(db.execute("SELECT * FROM pending").fetchall())
