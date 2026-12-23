"""Regression checks for the desktop host's hidden capture session."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from game_bridge import QApplication, Qt, Session, Settings
from reader_bridge import dispatch
from PySide6.QtCore import QCoreApplication, QEvent


class GameBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.desk = Session(folder=self.folder, hotkeys=False, discover=False)
        self.desk.overlay.setAttribute(Qt.WA_DontShowOnScreen)
        self.desk.opts["overlay"] = False
        self.addCleanup(self.desk.close)

    def call(self, op, **kwargs):
        return self.desk.dispatch(dict(op=op, **kwargs))

    def open_settings(self, tab):
        def create(parent):
            window = Settings(parent)
            window.setAttribute(Qt.WA_DontShowOnScreen)
            return window

        with patch("game_bridge.Settings", side_effect=create):
            self.assertTrue(self.call("settings", tab=tab)["settings"])
        self.app.processEvents()
        return self.desk.settings_window

    def test_settings_reuse_switches_tab_without_discarding_edits(self):
        window = self.open_settings("models")
        window.tasks.key.setText("unsaved-test-key")
        self.assertIs(self.open_settings("voice"), window)
        self.assertEqual(window.pages.currentIndex(), 1)
        self.assertIs(self.open_settings("models"), window)
        self.assertEqual(window.pages.currentIndex(), 2)
        self.assertEqual(window.tasks.key.text(), "unsaved-test-key")
        self.assertNotIn("unsaved-test-key", str(self.call("poll")))
        window.reject()
        self.assertFalse(self.call("poll")["settings"])
        replacement = self.open_settings("models")
        self.assertIsNot(window, replacement)
        self.assertEqual(replacement.tasks.key.text(), "")
        replacement.reject()

    def test_settings_reopen_after_hide_or_minimize(self):
        window = self.open_settings("models")
        window.hide()
        self.assertFalse(window.isVisible())
        self.assertIs(self.open_settings("models"), window)
        self.assertTrue(window.isVisible())
        window.showMinimized()
        self.assertTrue(window.isMinimized())
        self.assertIs(self.open_settings("models"), window)
        self.assertFalse(window.isMinimized())
        window.reject()

    def test_settings_recover_if_native_window_was_destroyed(self):
        window = self.open_settings("models")
        window.deleteLater()
        QCoreApplication.sendPostedEvents(window, QEvent.DeferredDelete)
        self.assertFalse(self.call("poll")["settings"])
        replacement = self.open_settings("models")
        self.assertTrue(replacement.isVisible())
        replacement.reject()

    def test_settings_save_and_immediate_reopen(self):
        window = self.open_settings("models")
        window.tasks.auto_sense.setChecked(False)
        window.accept()
        self.assertFalse(self.call("poll")["settings"])
        replacement = self.open_settings("models")
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertIs(self.desk.settings_window, replacement)
        self.assertFalse(replacement.tasks.auto_sense.isChecked())
        replacement.reject()

    def test_lookup_locks_the_exact_line_and_restores_audio(self):
        w = self.desk
        self.assertIsNone(w.worker)
        self.assertFalse(w.isVisible())
        w.receive(1, True, "Lead the way.", 3, b"first")
        before = self.call("poll")
        result = self.call("lookup", word="lead", revision=before["revision"])
        self.assertEqual(result["readState"], "new")
        w.receive(2, True, "Welcome back.", 5, b"second")
        now = self.call("poll",signature=before["signature"])
        self.assertTrue(now["locked"])
        self.assertEqual(now["text"], "Lead the way.")
        self.assertEqual(len(now["lines"]), 2)
        self.assertNotIn("lines", self.call("poll",signature=now["signature"]))
        row = dispatch({"op":"list"}, self.folder)[0]
        self.assertTrue(row["audio"])
        self.call("pin",revision=now["revision"])
        self.assertEqual(w.spoken, "Welcome back.")
        with self.assertRaises(ValueError):
            self.call("lookup",word="lead",revision=before["revision"])
        self.desk.game_open = True  # Avoid global key registration in the fixture.
        restored = self.call("archive",id=row["id"])
        again = self.call("archive",id=row["id"])
        self.assertEqual(again["revision"],restored["revision"])
        self.assertIn("词库原句", restored["tag"])
        self.assertEqual(restored["text"], "Lead the way.")
        self.assertEqual(w.current_clip,b"first")
        self.assertEqual(dispatch(dict(op="study"),self.folder)["words"][0]["hits"],1)

    def test_session_settings_do_not_load_recognition_or_expose_keys(self):
        self.desk.session_api = ["https://example.invalid", "model", "fake-secret"]
        with patch("desktop.Listener") as worker:
            self.assertFalse(self.call("poll")["running"])
            self.assertNotIn("fake-secret", str(self.call("poll")))
            self.assertIsNone(self.desk.hotkeys)
            with self.assertRaises(ValueError):
                self.call("start",pid=0)
            worker.assert_not_called()
