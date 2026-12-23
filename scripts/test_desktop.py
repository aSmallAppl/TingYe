"""Hidden native-window tests. Test data and credentials never enter the user database."""
from pathlib import Path
import ctypes as ct
from ctypes import wintypes as win
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from desktop import QApplication, Desk, Qt, style_app, Settings, QLineEdit
from api_profile import load_profile
from desktop_runtime import Hotkeys
from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from learning import explain


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        style_app(cls.app)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.w = Desk(Path(self.tmp.name), hotkeys=False, discover=False)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.overlay.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.app.processEvents()

    def until(self, predicate, timeout=35):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(predicate(), "Timed out waiting for desktop worker")

    def tearDown(self):
        self.w.close()
        self.until(lambda: not self.w.worker)
        self.app.processEvents()
        self.tmp.cleanup()

    def test_click_and_drag(self):
        w = self.w
        w.source_name = "Test"
        w.receive(1, True, "We retrieved the memories.", 2)
        edit = w.caption
        cursor = edit.document().find("memories")
        cursor.setPosition(cursor.selectionStart()+2)
        QTest.mouseClick(edit.viewport(), Qt.LeftButton, pos=edit.cursorRect(cursor).center())
        self.assertEqual(w.word, "memory")
        self.assertEqual(w.book.entries()[0][1:4], ("memory", "memories", w.spoken))
        self.assertTrue(w.pinned)
        w.release_line()
        w.receive(2, True, "Please lead the way.", 5)
        cursor = edit.document().find("lead the way")
        end = edit.cursorRect(cursor).center()
        cursor.setPosition(cursor.selectionStart())
        start = edit.cursorRect(cursor).center()
        QTest.mousePress(edit.viewport(), Qt.LeftButton, pos=start)
        QTest.mouseMove(edit.viewport(), end)
        QTest.mouseRelease(edit.viewport(), Qt.LeftButton, pos=end)
        self.assertEqual(w.word, "lead the way")
        self.assertIn("带路", w.sense.toPlainText())

    def test_wordbook_remove_marks_known_without_deleting_history(self):
        w = self.w
        self.assertFalse(w.book.entries())
        for _ in range(2):
            w.search.setText("retrieved")
            w.search_word()
        self.assertEqual(len(w.book.entries()), 1)
        self.assertEqual(w.book.entries()[0][1:5], ("retrieve", "retrieved", "", "手动查词"))
        import study_store
        w.star.click()
        self.assertEqual(study_store.read_state(w.book.db,"retrieve"),"known")
        self.assertFalse(w.book.entries(active_only=True))
        self.assertEqual(len(w.book.entries()),1)
        self.assertIn("重新加入",w.star.text())
        w.lookup("retrieve",linked=False,collect=True)
        self.assertFalse(w.book.in_notebook("retrieve"))
        self.assertEqual(len(study_store.history(w.book.db,"retrieve")["lookups"]),3)
        w.view_book.click()
        self.assertEqual(w.cards.count(),0)
        w.show_book(False)
        w.star.click()
        self.assertTrue(w.book.in_notebook("retrieve"))
        self.assertEqual(study_store.read_state(w.book.db,"retrieve"),"new")
        w.view_book.click()
        self.assertEqual(w.cards.count(),1)

    def test_local_suggestion_cannot_follow_a_new_selection(self):
        w = self.w
        w.source_name = "Test"
        w.receive(1,True,"The bank is by the river.",1,b"old")
        w.caption.picked.emit("bank")
        with patch("sense_router.Local.choose",return_value=1):
            w.select_sense()
            w.caption.picked.emit("river")
            self.until(lambda: not w.sense_jobs)
        self.assertNotIn("suggestion",w.dict_data)
        self.assertEqual(w.book.db.execute("SELECT COUNT(*) FROM word_notes").fetchone()[0],0)

    def test_game_auto_sense_and_manual_override(self):
        w = self.w
        w.source_name = "Game"
        w.receive(1,True,"You cannot invite a fifth member to your party.",1,b"test")
        w.session_api = ["https://api.deepseek.com/chat/completions","deepseek-flash","fake-key"]
        with patch("sense_router.request_sense",return_value=3) as ask, patch("sense_router.worker") as model:
            w.caption.picked.emit("party")
            self.until(lambda: not w.sense_jobs)
            self.assertTrue(ask.call_args.args[2])
            self.assertIn("DeepSeek",w.sense.toPlainText())
            self.assertIn("★ 3",w.sense.toPlainText())
            self.app.processEvents()
            def visible(i):
                cursor = w.sense.document().find("★ "+str(i))
                self.assertFalse(cursor.isNull())
                self.assertTrue(w.sense.cursorRect(cursor).intersects(w.sense.viewport().rect()))
            visible(3)
            option = w.dict_data["suggestion"]["options"][1]
            with patch("desktop.QInputDialog.getItem",return_value=(option,True)):
                w.local_choice.click()
            w.caption.picked.emit("party")
            self.until(lambda: not w.sense_jobs)
            self.assertIn("已确认",w.sense.toPlainText())
            self.assertEqual(w.dict_data["suggestion"]["pick"],2)
            self.app.processEvents()
            visible(2)
            ask.assert_called_once()
            model.assert_not_called()

    def test_sense_overlay_shares_cache_and_respects_switch(self):
        w = self.w
        sentence = "The bank was on the shore."
        w.source_name = "Test"
        w.session_api = ["https://api.deepseek.com/chat/completions","deepseek-flash","fake-key"]
        w.receive(1,True,sentence,1,b"old")
        w.study()
        with patch("desktop.QToolTip") as tip, patch("sense_router.request_sense",return_value=1) as ask:
            tip.isVisible.return_value = True
            w.quick_lookup("bank",QPoint(1,1),sentence,"Test",True)
            tip.text.return_value = tip.showText.call_args.args[1]
            self.until(lambda: not w.sense_jobs)
            self.assertIn("DeepSeek",tip.showText.call_args.args[1])
            w.caption.picked.emit("bank")
            self.until(lambda: not w.sense_jobs)
            self.assertTrue(w.dict_data["suggestion"]["cached"])
            w.opts["auto_sense"] = False
            w.caption.picked.emit("shore")
            self.until(lambda: not w.sense_jobs)
            self.assertNotIn("suggestion",w.dict_data)
            ask.assert_called_once()

    def test_word_overlays_and_automatic_query_log(self):
        import study_store
        w = self.w
        w.opts["study_marks"] = True
        w.source_name = "Test"
        w.receive(1,True,"We retrieved the memories.",1,b"old")
        for _ in range(2):
            w.caption.picked.emit("memories")
        db = w.book.db
        self.assertEqual(len(study_store.history(db,"memory")["lookups"]),2)
        with db:
            study_store.level(db,"retrieve","read","learning")
        w.receive(2,False,"Another memory.",2)
        w.receive(2,True,"Another memory.",2)
        self.assertEqual(study_store.history(db,"memory")["seen"],[("Test",1)])
        w.study()
        marks=w.overlay.layer.reader.extraSelections()
        self.assertEqual([m.cursor.selectedText() for m in marks],["retrieved","memories","memory"])

    def test_history_and_pin(self):
        w = self.w
        w.source_name = "Game"
        w.receive(1, False, "Early version.", 1)
        w.freeze()
        w.receive(1, True, "Revised version.", 2)
        self.assertEqual(w.spoken, "Early version.")
        for n in range(2, 104):
            w.receive(n, True, f"Line {n}.", n)
        self.assertEqual(w.lines.count(), 100)
        w.review(w.lines.item(2))
        self.assertEqual(w.spoken, "Line 101.")
        w.release_line()
        self.assertEqual(w.spoken, "Line 103.")
        self.assertTrue(w.overlay.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(w.overlay.windowFlags() & Qt.WindowDoesNotAcceptFocus)

    def test_saved_examples(self):
        w = self.w
        w.lookup("lead the way")
        w.star.click()
        w.book.save(w.word, w.surface, w.example, w.origin)
        self.assertEqual(len(w.book.entries()), 1)
        w.view_book.click()
        w.search.setText("lead")
        self.assertEqual(w.cards.count(), 1)
        w.open_card(w.cards.item(0))
        self.assertEqual(w.spoken, w.example)
        from learning import Book
        copy = Book(w.folder)
        self.assertEqual(copy.entries()[0][2], "lead the way")
        copy.db.close()
        w.search.setText("retrieved")
        w.search_word()
        self.assertEqual(w.word, "retrieve")
        self.assertFalse(w.example)

    def test_overlay_drag_and_restore(self):
        w = self.w
        o, layer = w.overlay, w.overlay.layer
        w.opts['region'] = [50, 50, 520, 210]
        w.receive(1, True, "Move and resize the captions.", 1)
        self.app.processEvents()
        before = o.geometry()
        self.assertLess(layer.width(), before.width())
        gear = layer.gear.mapToGlobal(QPoint())
        QTest.mouseClick(layer.gear, Qt.LeftButton)
        self.assertEqual(gear, layer.gear.mapToGlobal(QPoint()))
        self.assertEqual(o.mode, 'edit')

        def drag(start, delta):
            QTest.mousePress(layer, Qt.LeftButton, pos=start)
            QTest.mouseMove(layer, start + delta)
            QTest.mouseRelease(layer, Qt.LeftButton, pos=start + delta)
            self.app.processEvents()
            self.assertEqual(o.geometry(), layer.geometry())

        drag(layer.rect().center(), QPoint(20, 15))
        moved = before.translated(20, 15)
        self.assertEqual(o.geometry(), moved)
        drag(QPoint(layer.width()-3, 70), QPoint(-60, 15))
        self.assertEqual(o.geometry(), moved.adjusted(0, 0, -60, 0))
        drag(QPoint(80, layer.height()-3), QPoint(15, -30))
        self.assertEqual(o.geometry(), moved.adjusted(0, 0, -60, -30))
        drag(QPoint(3, 3), QPoint(10, 10))
        target = moved.adjusted(10, 10, -60, -30)
        w.receive(2, False, 'Keep the selected area.', 2)
        self.assertEqual(o.geometry(), target)
        path = o.path.boundingRect()
        QTest.mouseClick(layer.gear, Qt.LeftButton)
        self.assertEqual(o.mode, 'live')
        self.assertEqual(o.path.boundingRect(), path)
        self.assertEqual(json.loads(w.prefs.read_text())['region'], [80, 75, 450, 170])
        for text in ('Hi.', 'A longer sentence. ' * 80):
            w.receive(2, True, text, 3)
            self.assertEqual(o.geometry(), target)
            self.assertTrue(o.rect().contains(o.path.boundingRect().toAlignedRect()))
        other = Desk(w.folder, hotkeys=False, discover=False)
        try:
            other.overlay.setAttribute(Qt.WA_DontShowOnScreen)
            other.receive(1, True, 'Welcome back.', 1)
            self.assertEqual(other.overlay.geometry(), target)
        finally:
            other.close()

    def test_wheel_and_native_shortcut(self):
        w = self.w
        o, layer = w.overlay, w.overlay.layer
        w.opts['region'] = [20, 20, 440, 160]
        for n in range(1, 31):
            w.receive(n, True, f'Line {n}.', n)
        w.receive(31, False, 'Draft here.', 31)
        with patch.object(ct.windll.user32, 'RegisterHotKey', return_value=1):
            hotkeys = Hotkeys({'L': w.study})
        msg = win.MSG(message=0x0312, wParam=next(iter(hotkeys.registered)))
        def shortcut():
            result = hotkeys.nativeEventFilter(b'windows_dispatcher_MSG', ct.addressof(msg))
            self.assertEqual(result, (True, 0))
            self.app.processEvents()

        rect = o.geometry()
        shortcut()
        self.assertEqual(o.mode, 'study')
        self.assertFalse(w.pinned)
        self.assertEqual(layer.geometry(), rect)
        reader = layer.reader
        self.assertTrue(reader.toPlainText().endswith('Draft here.'))
        bar = reader.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())
        vp = reader.viewport()
        pos = vp.rect().center()
        wheel = QWheelEvent(QPointF(pos), QPointF(vp.mapToGlobal(pos)), QPoint(),
                            QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(vp, wheel)
        self.app.processEvents()
        offset = bar.value()
        self.assertLess(offset, bar.maximum())
        w.receive(31, True, 'New final.', 32)
        self.app.processEvents()
        self.assertEqual(bar.value(), offset)
        self.assertEqual(layer.unread, 1)
        self.assertNotIn('New final.', reader.toPlainText())
        shortcut()
        self.assertEqual(o.mode, 'live')
        self.assertEqual(o.geometry(), rect)
        self.assertEqual(o.text, 'New final.')
        QTest.mouseClick(layer.book, Qt.LeftButton)
        self.assertTrue(reader.toPlainText().endswith('New final.'))
        w.toggle_overlay()
        self.assertFalse(layer.isVisible())
        w.toggle_overlay()
        self.assertEqual(o.mode, 'live')
        self.assertFalse(reader.isVisible())

    def test_minimum_overlay(self):
        w = self.w
        w.opts['region'] = [-200, -200, 10, 10]
        w.receive(1, True, 'Long sentence ' * 30, 1)
        o = w.overlay
        self.assertEqual(o.size(), QRect(0, 0, 310, 118).size())
        self.assertTrue(o.rect().contains(o.path.boundingRect().toAlignedRect()))
        self.assertTrue(o.path.boundingRect().top() >= 46)
        self.assertTrue(self.app.screens()[0].availableGeometry().contains(o.geometry()))
        o.layer.gear.click()
        self.assertLess(o.layer.fonts.geometry().right(), o.layer.book.x())
        self.assertTrue(o.layer.fonts.rect().contains(o.layer.fonts.plus.geometry()))

    def test_replay_pulse_restarts_and_fades_without_changing_selection(self):
        w = self.w
        w.receive(1, True, "We retrieved the memories.", 1, b"original")
        w.study()
        reader = w.overlay.layer.reader
        cursor = reader.document().find("00:01")
        cursor.setPosition(cursor.selectionStart() + 2)
        where = reader.cursorRect(cursor).center()
        vp = reader.viewport()
        with patch.object(w.player, "play") as play:
            QTest.mouseClick(vp, Qt.LeftButton, pos=where)
            self.assertIn("00:01", reader.flash_cursor.selectedText())
            self.assertFalse(reader.textCursor().hasSelection())
            reader.pulse.setCurrentTime(200)
            QTest.mouseClick(vp, Qt.LeftButton, pos=where)
            self.assertLess(reader.pulse.currentTime(), 200)
            self.assertEqual(play.call_count, 2)
            lit = vp.grab().toImage()
            w.repeat.click()
            pressed = w.repeat.grab().toImage()
            self.until(lambda: not reader.pulse.currentValue() and not w.repeat.pulse.currentValue(), 2)
            self.assertNotEqual(pressed, w.repeat.grab().toImage())
            self.assertNotEqual(lit, vp.grab().toImage())
            self.assertFalse(reader.textCursor().hasSelection())

    def test_audio_linked_to_snapshot_and_not_newest(self):
        w = self.w
        w.source_name = 'Game'
        w.receive(1, True, "We retrieved the memories.", 1, b"first")
        w.study()
        reader = w.overlay.layer.reader
        w.receive(2, True, "Another sentence.", 2, b"second")
        def point(word, offset):
            cursor = reader.document().find(word)
            self.assertFalse(cursor.isNull())
            cursor.setPosition(cursor.selectionStart() + offset)
            return reader.cursorRect(cursor).center()
        with patch.object(w.player, 'play') as play, patch('desktop.QToolTip.showText'):
            w.speed.setCurrentText('0.75×')
            w.replay_latest()
            play.assert_called_with('Another sentence.', b'second', word=False, speed=.75)
            QTest.mouseClick(reader.viewport(), Qt.LeftButton, pos=point('00:01', 2))
            play.assert_called_with('We retrieved the memories.', b'first', word=False, speed=.75)
            QTest.mouseClick(reader.viewport(), Qt.RightButton, pos=point('retrieved', 4))
            play.assert_called_with('retrieved', None, word=True, speed=.75)
            self.assertEqual(reader.flash_cursor.selectedText(), "retrieved")
            self.assertFalse(w.book.entries())
            QTest.mouseClick(reader.viewport(), Qt.LeftButton, pos=point('memories', 2))
            self.assertEqual(reader.flash_cursor.selectedText(), "memories")
            rowid = w.book.entries()[0][0]
            self.assertEqual(w.book.audio(rowid), b'first')
            w.study()
            w.view_book.click()
            w.open_card(w.cards.item(0))
            w.repeat.click()
            play.assert_called_with('We retrieved the memories.', b'first', word=False, speed=.75)
            w.say_word.click()
            play.assert_called_with('memories', None, word=True, speed=.75)
            w.receive(3, True, "New sentence.", 3, b"third")
            w.repeat.click()
            self.assertEqual(play.call_args.args[1], b'first')
            w.release_line()
            w.repeat.click()
            self.assertEqual(play.call_args.args[1], b'third')

    def test_chat_local_example_voice(self):
        w = self.w
        self.configure_service()
        with patch('tutor.explain', return_value='例句：Please lead the way. 意思是请带路。'), patch.object(w.player, 'play') as play:
            w.chat.actions[0].click()
            self.until(lambda: not w.chat.pending)
            self.assertTrue(w.chat.read_aloud.isVisible())
            play.assert_not_called()
            w.chat.read_aloud.click()
            play.assert_called_once_with('Please lead the way', None, word=False, speed=1.0)

    def test_book_reuses_audio_and_reopens(self):
        from learning import Book
        w = self.w
        w.source_name = 'Game'
        w.receive(1, True, 'The old clock.', 1, b'original')
        w.lookup('old')
        w.star.click()
        w.lookup('clock')
        w.star.click()
        w.book.save('clock', 'clock', 'The old clock.', 'Game', b'different take')
        second = Book(w.folder)
        try:
            def count():
                return second.db.execute('SELECT count(*) FROM clips').fetchone()[0]
            ids = [e[0] for e in second.entries()]
            self.assertEqual(len(ids), 2)
            self.assertEqual(count(), 1)
            second.remove(ids[0])
            self.assertEqual(second.audio(ids[0]),b'original')
            self.assertEqual(len(second.entries(active_only=True)),1)
            second.delete_example(ids[0])
            self.assertEqual(second.audio(ids[1]), b'original')
            second.delete_example(ids[1])
            self.assertEqual(count(), 0)
        finally:
            second.db.close()

    def test_independent_font_controls(self):
        w = self.w
        o = w.overlay
        layer = o.layer
        fonts = layer.fonts
        w.receive(1, True, 'Lead the way.', 1)
        initial = o.path.boundingRect().height()
        QTest.mouseClick(layer.gear, Qt.LeftButton)
        self.assertTrue(fonts.isVisible())
        self.assertTrue(fonts.tabs['size'].isChecked())
        for _ in range(5):
            QTest.mouseClick(fonts.plus, Qt.LeftButton)
        self.assertGreater(o.path.boundingRect().height(), initial)
        self.assertEqual(fonts.values, {'size': 35, 'study_size': 23})
        QTest.mouseClick(fonts.tabs['study_size'], Qt.LeftButton)
        self.assertTrue(layer.reader.isVisible())
        self.assertTrue(o.path.isEmpty())
        QTest.mouseClick(fonts.minus, Qt.LeftButton)
        self.assertEqual(layer.reader.document().find('Lead').charFormat().font().pixelSize(), 22)
        w.receive(2, True, 'New line.', 2)
        self.assertEqual(fonts.values, {'size': 35, 'study_size': 22})
        self.assertEqual(w.opts['size'], 30)
        layer.gear.click()
        self.assertFalse(fonts.isVisible())
        self.assertEqual(o.text, 'New line.')
        self.assertEqual(o.mode, 'live')
        w.study()
        self.assertFalse(layer.reader.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(layer.reader.document().find('New').charFormat().font().pixelSize(), 22)
        layer.gear.click()
        self.assertTrue(fonts.tabs['study_size'].isChecked())
        layer.gear.click()
        other = Desk(w.folder, hotkeys=False, discover=False)
        try:
            settings = Settings(other)
            self.assertEqual(settings.values()['size'], 35)
            self.assertEqual(settings.values()['study_size'], 22)
            settings.reject()
        finally:
            other.close()

    def test_study_click_saves_the_selected_history_entry(self):
        w = self.w
        w.opts['region'] = [20, 20, 560, 180]
        w.source_name = 'History'
        line = "We've retrieved the memories."
        w.receive(1, True, line, 1)
        for i in range(2, 22):
            w.receive(i, True, f'Line {i}.', i)
        w.receive(22, False, "A draft.", 22)
        w.study()
        w.source_name = 'New source'
        w.receive(22, True, 'Another line.', 23)
        w.show_book(True)
        reader = w.overlay.layer.reader
        vp = reader.viewport()
        def at(word, offset=1):
            cursor = reader.document().find(word)
            self.assertFalse(cursor.isNull())
            cursor.setPosition(cursor.selectionStart() + offset)
            return reader.cursorRect(cursor).center()
        with patch('desktop.QToolTip.showText') as tip, patch.object(w.player, 'play'):
            QTest.mouseClick(vp, Qt.LeftButton, pos=at('临时'))
            QTest.mouseClick(vp, Qt.LeftButton, pos=at('00:22'))
            self.assertEqual(w.book.entries(), [])
            reader.verticalScrollBar().setValue(0)
            self.app.processEvents()
            pos = at('memories', 3)
            QTest.mouseClick(vp, Qt.LeftButton, pos=pos)
            self.assertIn('已加入生词本', tip.call_args.args[1])
            self.assertEqual(w.book.entries()[0][1:5], ('memory', 'memories', line, 'History'))
            self.assertEqual(w.cards.count(), 1)
            QTest.mouseClick(vp, Qt.LeftButton, pos=pos)
            self.assertIn('已在生词本', tip.call_args.args[1])
            QTest.mouseClick(vp, Qt.LeftButton, pos=QPoint(vp.width()-8, pos.y()))
            self.assertEqual(len(w.book.entries()), 1)
            QTest.mouseClick(vp, Qt.LeftButton, pos=at("We've", 4))
            self.assertEqual(w.book.entries()[0][2], "We've")
            start, end = at('retrieved', 0), at('the', 3)
            QTest.mousePress(vp, Qt.LeftButton, pos=start)
            QTest.mouseMove(vp, end)
            QTest.mouseRelease(vp, Qt.LeftButton, pos=end)
            self.assertEqual(len(w.book.entries()), 2)
            self.assertEqual(w.overlay.mode, 'study')
            self.assertFalse(w.pinned)

    def test_idle_hide_and_resume(self):
        w, o = self.w, self.w.overlay
        w.receive(1, True, "First.", 1)
        self.assertEqual(o.expiry.interval(), 10000)
        with patch('overlay.IDLE_MS', 160):
            o.voice_activity()
            QTest.qWait(95)
            o.voice_activity()
            QTest.qWait(95)
            self.assertTrue(o.isVisible())
            self.until(lambda: not o.isVisible(), 2)
            self.assertFalse(o.layer.isVisible())
            self.assertTrue(w.overlay_check.isChecked())
            o.voice_activity()
            w.receive(2, True, "", 2)
            self.assertFalse(o.isVisible())
            w.receive(3, False, "Next...", 3)
            self.assertTrue(o.isVisible() and o.layer.isVisible())
            self.assertEqual(o.text, "Next...")
            w.study()
            w.receive(3, True, "Next line.", 4)
            o.voice_activity()
            self.assertFalse(o.expiry.isActive())
            QTest.qWait(195)
            self.assertTrue(o.isVisible())
            o.layer.gear.click()
            self.assertEqual(o.mode, "edit")
            o.voice_activity()
            self.assertFalse(o.expiry.isActive())
            o.layer.gear.click()
            self.until(lambda: not o.isVisible(), 2)
            w.study()
            self.assertTrue(o.isVisible())
            self.assertEqual(o.mode, "study")
            w.study()
            self.until(lambda: not o.isVisible(), 2)
            w.toggle_overlay()
            self.assertTrue(o.isVisible())
            w.toggle_overlay()
            w.receive(4, True, "Stay hidden.", 5)
            self.assertFalse(o.isVisible())
            self.assertFalse(o.expiry.isActive())
            self.assertFalse(w.overlay_check.isChecked())

    def test_legacy_font_settings(self):
        self.w.prefs.write_text('{"size": 40}', encoding='utf-8')
        other = Desk(self.w.folder, hotkeys=False, discover=False)
        try:
            other.overlay.setAttribute(Qt.WA_DontShowOnScreen)
            self.assertEqual(other.opts['size'], 40)
            self.assertEqual(other.opts['study_size'], 27)
            other.receive(1, True, 'Sample text.', 1)
            other.study()
            other.opts['study_size'] = 32
            other.display_overlay()
            self.assertEqual(other.overlay.layer.reader.size_px, 32)
            self.assertEqual(other.opts['size'], 40)
        finally:
            other.close()

    def test_explain_with_stub(self):
        with self.assertRaises(ValueError):
            explain("http://example.org/", "test", "fake", "hello", "")
        with patch("learning.urllib.request.build_opener") as client:
            response = client.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"choices":[{"message":{"content":"ok"}}]}'
            msg = explain("https://example.org/v1/chat/completions", "test", "fake", "Hello.", "Hello")
            self.assertEqual(msg, "ok")
            req = client.return_value.open.call_args.args[0]
            self.assertIn(b"Hello.", req.data)
            self.assertNotIn(b"fake", req.data)

    def configure_service(self):
        dialog = Settings(self.w)
        dialog.tabs[2].click()
        api = dialog.tasks
        api.deepseek()
        api.key.setText('not-a-real-api-token')
        dialog.accept()
        self.assertTrue(dialog.result())
        return api

    def test_pdf_service_independent_of_text(self):
        api = self.configure_service()
        original = load_profile(api.profile)
        dialog = Settings(self.w)
        dialog.select(2)
        dialog.tasks.separate.setChecked(True)
        values = ["https://example.invalid/v1/chat/completions", "images", "test-key"]
        dialog.tasks.image_url.setText(values[0])
        dialog.tasks.fields["image"].setEditText(values[1])
        dialog.tasks.image_key.setText(values[2])
        dialog.accept()
        self.assertTrue(dialog.result())
        self.assertEqual(load_profile(self.w.folder / "vision.dpapi"), values)
        self.assertEqual(load_profile(api.profile), original)
        second = Settings(self.w)
        second.tasks.separate.setChecked(False)
        second.accept()
        self.assertFalse((self.w.folder / "vision.dpapi").exists())
        self.assertEqual(load_profile(api.profile), original)

    def test_merge_existing_credentials_and_change_key_once(self):
        from api_profile import save_profile
        from reader_bridge import dispatch
        import task_models as tm
        folder = self.w.folder
        url = "https://api.ofox.io/v1/chat/completions"
        for file in ("explanation.dpapi", "vision.dpapi"):
            save_profile(folder/file, [url, tm.HELIUM, "old-test-key"])
        tm.save_tasks(folder, url, url, tm.RECOMMENDED, True)
        dialog = Settings(self.w)
        self.assertEqual([t.text() for t in dialog.tabs], ["悬浮字幕","语音识别","分任务模型"])
        self.assertFalse(dialog.tasks.separate.isChecked())
        self.assertEqual({k: c.currentText() for k,c in dialog.tasks.fields.items()},tm.RECOMMENDED)
        dialog.tasks.key.setText("new-test-key")
        dialog.accept()
        self.assertTrue(dialog.result())
        self.assertFalse((folder/"vision.dpapi").exists())
        with patch("reader_bridge.explain", return_value="ok") as mock:
            for image in (None, "data:image/jpeg;base64,/9j/2Q=="):
                dispatch(dict(op="ask",quote="a",context="a",question="q",image=image), folder)
                self.assertEqual(mock.call_args.args[:3], (url, tm.FLASH, "new-test-key"))
        again = Settings(self.w)
        self.assertEqual(again.tasks.key.text(), "new-test-key")
        self.assertEqual(again.tasks.fields["read"].currentText(), tm.LUNA)
        self.assertTrue(again.tasks.fast.isChecked())
        again.reject()

    def test_separate_key_preserved_and_failed_save_rolled_back(self):
        import task_models as tm
        url = "https://api.ofox.io/v1/chat/completions"
        folder = self.w.folder
        tm.save_settings(folder, [url, tm.FLASH,"text-test"], [url,tm.HELIUM,"image-test"], {}, False)
        original = {file: file.read_bytes() for file in folder.glob("*.dpapi")}
        dialog = Settings(self.w)
        self.assertTrue(dialog.tasks.separate.isChecked())
        self.assertEqual(dialog.tasks.image_key.text(), "image-test")
        dialog.tasks.image_url.setText("https://other.example/v1/chat/completions")
        self.assertEqual(dialog.tasks.image_key.text(), "")
        self.assertEqual(dialog.tasks.key.text(), "text-test")
        dialog.tasks.separate.setChecked(False)
        dialog.tasks.key.setText("replacement")
        with patch("task_models.save_tasks", side_effect=OSError("simulated")):
            dialog.accept()
        self.assertFalse(dialog.result())
        self.assertEqual(original, {file: file.read_bytes() for file in folder.glob("*.dpapi")})
        dialog.reject()

    def test_model_settings_recommend_save_cancel_and_reset(self):
        import task_models as tm
        from api_profile import save_profile
        from tutor import chat_service
        w = self.w
        base = ["https://api.ofox.io/v1/chat/completions", tm.HELIUM, "fake-key"]
        save_profile(w.folder / "explanation.dpapi", base)
        first = Settings(w)
        first.select(2)
        first.tasks.preset.click()
        first.reject()
        self.assertFalse((w.folder / tm.FILE).exists())
        dialog = Settings(w)
        dialog.tasks.preset.click()
        dialog.accept()
        self.assertTrue(dialog.result())
        self.assertEqual(chat_service(w)[1], tm.FLASH)
        self.assertEqual(chat_service(w, tm.HELIUM)[1], tm.HELIUM)
        self.assertEqual(chat_service(w)[1], tm.FLASH)
        self.assertEqual(load_profile(w.folder / "explanation.dpapi"), [base[0], tm.FLASH, base[2]])
        again = Settings(w)
        self.assertEqual({k: c.currentText() for k,c in again.tasks.fields.items()}, tm.RECOMMENDED)
        self.assertTrue(again.tasks.fast.isChecked())
        again.tasks.follow()
        again.tasks.fields["text"].setEditText(tm.HELIUM)
        again.accept()
        self.assertEqual(chat_service(w)[1], tm.HELIUM)

    def test_remember_service_across_restarts_and_clear(self):
        w = self.w
        values = ['https://api.deepseek.com/chat/completions', 'deepseek-flash', 'not-a-real-api-token']
        with patch('tutor.explain') as request:
            d = self.configure_service()
            request.assert_not_called()
        self.assertEqual(load_profile(d.profile), values)
        w.persist()
        for raw in (d.profile.read_bytes(), w.prefs.read_bytes()):
            for value in values:
                self.assertNotIn(value.encode(), raw)
        second = Desk(w.folder, hotkeys=False, discover=False)
        try:
            self.assertTrue(second.chat.configured)
            dialog = Settings(second)
            restored = dialog.tasks
            self.assertEqual(restored.key.echoMode(), QLineEdit.Password)
            self.assertEqual([restored.endpoint.text(), restored.fields["text"].currentText(), restored.key.text()], values)
            restored.fields["text"].setEditText('different-model')
            self.assertEqual(restored.key.text(), values[-1])
            restored.endpoint.setText('https://other.example.org/v1/chat/completions')
            self.assertEqual(restored.key.text(), '')
            restored.forget.click()
            dialog.reject()
            self.assertEqual(load_profile(d.profile), values)
            dialog = Settings(second)
            dialog.tasks.forget.click()
            dialog.accept()
            self.assertFalse(restored.profile.exists())
            self.assertFalse(second.chat.configured)
            self.assertIsNone(second.session_api)
        finally:
            second.close()

    def test_session_only(self):
        d = self.configure_service()
        values = load_profile(d.profile)
        dialog = Settings(self.w)
        dialog.tasks.remember.setChecked(False)
        dialog.tasks.fields["text"].setEditText('temporary-model')
        dialog.accept()
        self.assertEqual(load_profile(d.profile), values)
        again = Settings(self.w)
        self.assertFalse(again.tasks.remember.isChecked())
        self.assertEqual(again.tasks.fields["text"].currentText(), 'temporary-model')
        again.reject()

    def test_no_plaintext_fallback_or_invalid_service(self):
        dialog = Settings(self.w)
        d = dialog.tasks
        d.endpoint.setText('https://example.org/v1?token=invalid')
        d.fields["text"].setEditText('model')
        dialog.accept()
        self.assertFalse(dialog.result())
        self.assertEqual(dialog.pages.currentIndex(), 2)
        self.assertFalse(d.profile.exists())
        d.endpoint.setText('https://example.org/v1/chat/completions')
        d.key.setText('dummy-key')
        with patch('api_profile._dpapi', side_effect=OSError('unavailable')):
            dialog.accept()
        self.assertIn('加密保存失败', d.notice.text())
        self.assertFalse(d.profile.exists())
        dialog.reject()
        d.profile.write_bytes(b'invalid profile')
        broken = Settings(self.w)
        self.assertIn('无法解密', broken.tasks.notice.text())
        self.assertFalse(any(e.currentText() for e in broken.tasks.fields.values()))
        broken.reject()

    def test_chat_buttons_and_followup(self):
        w, chat = self.w, self.w.chat
        self.assertFalse(chat.send.isEnabled())
        self.assertTrue(chat.setup.isVisible())
        self.configure_service()
        with patch('tutor.explain', return_value='用法说明') as request:
            chat.actions[0].click()
            self.until(lambda: not chat.pending)
            self.assertTrue(w.pinned)
            self.assertEqual(request.call_args.args[3:], (w.spoken, 'lead the way', '讲解本句', ()))
            self.assertEqual(chat.bubbles[-1].text(), '用法说明')
            w.receive(1, True, 'This is a different line.', 1)
            chat.input.setPlainText('可以换成 could 吗？')
            QTest.keyClick(chat.input, Qt.Key_Return, Qt.ShiftModifier)
            self.assertEqual(request.call_count, 1)
            QTest.keyClick(chat.input, Qt.Key_Return)
            self.until(lambda: not chat.pending)
            self.assertEqual(request.call_args.args[5], '可以换成 could 吗？')
            self.assertEqual(request.call_args.args[-1], (('讲解本句', 'lead the way', '用法说明'),))
            w.release_line()
            chat.actions[1].click()
            self.until(lambda: not chat.pending)
            self.assertEqual(request.call_args.args[-1], ())
            self.assertIn('语法', request.call_args.args[5])
            w.lookup('different')
            chat.actions[2].click()
            self.until(lambda: not chat.pending)
            self.assertIn('different', request.call_args.args[5])
            w.view_history.click()
            self.assertTrue(chat.isVisible())
            w.view_book.click()
            self.assertTrue(chat.isVisible())
            chat.reset.click()
            self.assertFalse(chat.turns or chat.bubbles)
            self.assertTrue(chat.empty.isVisible())

    def test_chat_error_and_late_reply(self):
        self.configure_service()
        chat = self.w.chat
        with patch('tutor.explain', side_effect=TimeoutError()):
            chat.input.setPlainText('What does it mean?')
            chat.send.click()
            self.until(lambda: not chat.pending)
            self.assertEqual(chat.input.toPlainText(), 'What does it mean?')
            self.assertIn('超时', chat.bubbles[-1].text())
            self.assertEqual(chat.turns, [])
        chat.reset.click()
        chat.done(chat.request_id-1, 'stale text', True)
        self.assertFalse(chat.bubbles)
        self.assertIsNone(QApplication.activeModalWidget())

    def test_wrapped_chat_at_minimum_size(self):
        self.configure_service()
        w, chat = self.w, self.w.chat
        w.resize(900, 610)
        question = '可以直接说 Could you lead the way 吗？' * 3
        with patch('tutor.explain', return_value='可以。这里的 could 表示礼貌的请求。\n' * 20):
            chat.input.setPlainText(question)
            chat.send.click()
            self.until(lambda: not chat.pending)
            QTest.qWait(50)
        prompt, answer = chat.bubbles[-2:]
        self.assertEqual(prompt.text(), question)
        self.assertGreater(prompt.height(), 3 * prompt.fontMetrics().height())
        self.assertLessEqual(prompt.width(), chat.scroll.viewport().width())
        self.assertLess(prompt.geometry().bottom(), answer.y())
        self.assertGreater(chat.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(chat.scroll.horizontalScrollBar().maximum(), 0)

    def test_chat_history_payload(self):
        with patch("learning.urllib.request.build_opener") as client:
            response = client.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"choices":[{"message":{"content":"ok"}}]}'
            explain('https://example.org/chat/completions', 'test', 'fake', 'Line.', 'Line',
                    'follow up', [(str(i), '', 'ok') for i in range(9)])
            messages = json.loads(client.return_value.open.call_args.args[0].data)['messages']
            self.assertEqual(len(messages), 12)
            self.assertEqual(json.loads(messages[1]['content'])['question'], '4')
            self.assertEqual(json.loads(messages[-1]['content'])['question'], 'follow up')

    def test_context_review_keeps_originals_and_open_snapshot(self):
        w = self.w
        for n in range(1, 5):
            w.receive(n, True, f"Original {n}.", n, bytes([n]))
        w.study()
        w.freeze()
        w.receive_joined(4, 4, "A combined sentence.", b"full")
        self.assertEqual(w.spoken, "Original 4.")
        self.assertEqual(w.lines.count(), 4)
        self.assertEqual(w.lines.item(0).data(Qt.UserRole)[5], bytes([4]))
        self.assertEqual(len(w.overlay.layer.reader.entries), 4)
        w.study()
        w.study()
        entries = w.overlay.layer.reader.entries
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][2], "A combined sentence.")
        self.assertEqual(entries[0][5], b"full")
        self.assertIn("连听", entries[0][3])
        w.study()
        w.release_line()
        self.assertEqual(w.current_clip, b"full")
        w.receive(5, False, "New draft.", 6)
        w.receive(5, True, "", 7)
        self.assertEqual(w.spoken, "A combined sentence.")
        w.review(w.lines.item(2))
        self.assertEqual(w.spoken, "Original 2.")
        self.assertEqual(w.current_clip, bytes([2]))

    def test_settings(self):
        s = Settings(self.w)
        self.assertEqual(s.values()["size"], 30)
        self.assertTrue(s.values()["review"])
        self.assertTrue(s.values()["music_filter"])
        s.fields["music_filter"].__self__.setChecked(False)
        self.assertFalse(s.values()["context_review"])
        s.fields["context_review"].__self__.setChecked(True)
        s.fields["review"].__self__.setChecked(False)
        self.w.opts.update(s.values())
        self.w.overlay_check.toggle()
        self.assertTrue(self.w.prefs.exists())
        self.assertFalse(json.loads(self.w.prefs.read_text(encoding="utf-8"))["review"])
        self.assertFalse(json.loads(self.w.prefs.read_text(encoding="utf-8"))["music_filter"])
        self.assertTrue(json.loads(self.w.prefs.read_text(encoding="utf-8"))["context_review"])
        s.reject()

    @unittest.skipUnless(os.environ.get("DESK_DEMO"), "set DESK_DEMO=1 to test CUDA")
    def test_cuda_demo(self):
        w = self.w
        errors = []
        w.failed = errors.append
        self.assertFalse(w.recent.isEnabled())
        w.try_it.click()
        listener = w.worker
        self.until(lambda: w.lines.count() or w.worker is None)
        self.assertFalse(errors)
        self.assertTrue(w.recent.isEnabled())
        with patch.object(w.player, "play") as play:
            w.recent.click()
            self.assertGreater(len(play.call_args.args[1].pcm()), 0)
        w.freeze()
        self.until(lambda: w.worker is None)
        self.assertFalse(w.recent.isEnabled())
        self.assertIsNone(listener.snapshot())
        self.assertEqual(w.lines.count(), 3)
        for i in range(3):
            self.assertTrue(w.lines.item(i).data(Qt.UserRole)[5].startswith(b'OggS'))
        self.assertIn("Lead the way", w.spoken)
        w.release_line()
        self.assertIn("candle", w.spoken)
        self.assertTrue(w.overlay.isVisible())
        w.study()
        self.assertIn("Lead the way", w.overlay.layer.reader.toPlainText())
        w.study()
        self.assertEqual(w.overlay.text, w.spoken)
        start = time.monotonic()
        self.until(lambda: not w.overlay.isVisible(), 12)
        self.assertGreater(time.monotonic() - start, 9.9)
        self.assertFalse(w.overlay.layer.isVisible())
        w.receive(4, True, 'After the pause.', 20)
        self.assertTrue(w.overlay.isVisible() and w.overlay.layer.isVisible())
        self.assertEqual(w.overlay.text, 'After the pause.')


if __name__ == "__main__":
    unittest.main()
