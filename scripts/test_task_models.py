"""Exercise encrypted overrides, temporary model selection and wire payloads without API usage."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import task_models as tm
import sense_router
from api_profile import save_profile
from reader_bridge import dispatch
from test_sense_router import DATA


class TaskModels(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.url = "https://api.ofox.io/v1/chat/completions"
        save_profile(self.folder / "explanation.dpapi", [self.url, tm.HELIUM, "fake-key"])
        tm.save_tasks(self.folder, self.url, self.url, tm.RECOMMENDED, True)
        op = patch("urllib.request.build_opener")
        self.open = op.start().return_value.open
        self.addCleanup(op.stop)
        response = self.open.return_value.__enter__.return_value
        response.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"2"}}]}'

    def body(self):
        return json.loads(self.open.call_args.args[0].data)

    def test_read_game_cache_and_fast_scope(self):
        for game, model in ((False, tm.LUNA), (True, tm.FLASH)):
            ctx = sense_router.Context(DATA, "bank", "A river bank!" if game else "A muddy bank.")
            result = sense_router.choose(self.folder, ctx, "auto", game=game)
            self.assertEqual(self.body()["model"], model)
            self.assertEqual(self.body().get("thinking"), {"type":"disabled"} if game else None)
            self.assertEqual(result["label"], tm.NAMES[model])
            hit = sense_router.choose(self.folder, ctx, "cached")
            self.assertTrue(hit["cached"])
            self.assertEqual(hit["label"], result["label"])
        self.assertEqual(self.open.call_count, 2)
        tm.save_tasks(self.folder, self.url, self.url, tm.RECOMMENDED, False)
        ctx = sense_router.Context(DATA, "bank", "The bank!")
        sense_router.choose(self.folder, ctx, "auto", game=True)
        self.assertNotIn("thinking", self.body())

    def test_text_image_and_temporary_override(self):
        save_profile(self.folder / "vision.dpapi", [self.url, tm.HELIUM, "vision-key"])
        menu = dispatch(dict(op="info"), self.folder)["chatModels"]
        self.assertNotIn("key", str(menu))
        self.assertNotIn(self.url, str(menu))
        self.assertEqual(menu["image"]["default"], tm.FLASH)
        req = dict(op="ask", question="Explain", quote="bank", context="A river bank.")
        for args, expected in (({},tm.FLASH), ({"chatModel":tm.HELIUM},tm.HELIUM), ({},tm.FLASH),
                               ({"image":"data:image/jpeg;base64,/9j/2Q=="},tm.FLASH)):
            self.assertEqual(dispatch(dict(req,**args),self.folder), "2")
            self.assertEqual(self.body()["model"], expected)
            key = "vision-key" if "image" in args else "fake-key"
            self.assertEqual(self.open.call_args.args[0].get_header("Authorization"), "Bearer "+key)
            self.assertNotIn("thinking", self.body())
        with self.assertRaises(ValueError):
            dispatch(dict(req, chatModel="other/model"), self.folder)
        self.assertEqual(self.open.call_count,4)

    def test_other_endpoint_does_not_inherit_models(self):
        other = ["https://another.example/v1/chat/completions","custom","new-key"]
        save_profile(self.folder / "explanation.dpapi", other)
        settings = tm.load_tasks(self.folder)
        for task in tm.TASKS:
            self.assertEqual(tm.select(other,settings,task)[1], "custom")
            with self.assertRaises(ValueError):
                tm.select(other, settings, task, tm.HELIUM)
        self.assertNotIn(tm.FLASH.encode(), (self.folder / tm.FILE).read_bytes())
        self.open.assert_not_called()
