import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt, QRect, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from vrc_translator.config import AppConfig
from vrc_translator.subtitle import SubtitleWindow


class SubtitleTests(unittest.TestCase):
    def test_instruction_header_only_appears_in_preview_and_leaves_no_gap_in_real_subtitles(self):
        self.fill(1); self.qt.processEvents()
        self.assertTrue(self.window.hint.isHidden()); self.assertEqual(self.window.hint.text(),'')
        real_top=self.window.scroll.y()
        self.assertEqual(real_top,self.window.outer.contentsMargins().top())
        self.window.preview(); self.qt.processEvents()
        self.assertFalse(self.window.hint.isHidden()); self.assertIn('表示サンプル',self.window.hint.text())
        self.assertGreater(self.window.scroll.y(),real_top)
        self.window.show_history(); self.qt.processEvents()
        self.assertTrue(self.window.hint.isHidden()); self.assertEqual(self.window.scroll.y(),real_top)
        self.window.preview(); self.window.add_translation('次の原文','次の字幕'); self.qt.processEvents()
        self.assertTrue(self.window.hint.isHidden()); self.assertEqual(self.window.hint.text(),'')

    def test_background_opacity_changes_alpha_while_text_stays_opaque_and_preferences_save(self):
        self.fill(1)
        for percent,alpha in ((0,0),(50,128),(100,255)):
            self.window.configure(replace(self.config,subtitle_background_opacity=percent)); self.qt.processEvents()
            image=self.window.grab().toImage()
            self.assertEqual(image.pixelColor(20,image.height()-8).alpha(),alpha)
            self.assertEqual(self.window.windowOpacity(),1.0)
            label=self.window.text_labels[-1]; top=label.mapTo(self.window,QPoint(0,0))
            self.assertTrue(any(image.pixelColor(top.x()+x,top.y()+y).red()>245 and
                                image.pixelColor(top.x()+x,top.y()+y).alpha()==255
                                for y in range(label.height()) for x in range(label.width())))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'):
                replace(self.config,subtitle_background_opacity=45).save()
                self.assertEqual(AppConfig.load().subtitle_background_opacity,45)
                (root/'settings.json').write_text('{}',encoding='utf-8')
                self.assertEqual(AppConfig.load().subtitle_background_opacity,92)
        for invalid in (-1,101,50.5):
            with self.assertRaises(ValueError): replace(self.config,subtitle_background_opacity=invalid).validate()

    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication(['subtitle-tests','-platform','offscreen'])

    def setUp(self):
        self.window=SubtitleWindow(); self.config=AppConfig(subtitle_width=600)
        self.window.configure(self.config)

    def tearDown(self):
        self.window.timer.stop(); self.window.close(); self.window.deleteLater(); self.qt.processEvents()

    def fill(self, count=6, show=True):
        for i in range(count): self.window.add_translation(f'原文{i}',f'訳文{i}','中国語','日本語',show=show)
        self.qt.processEvents()

    def test_four_utterances_default_oldest_first_latest_last(self):
        self.fill()
        self.assertEqual([e.translation for e in self.window.visible_entries],['訳文2','訳文3','訳文4','訳文5'])
        self.assertEqual(self.window.visible_text(),'訳文2\n訳文3\n訳文4\n訳文5')

    def test_content_modes_and_optional_language_names(self):
        self.fill(1)
        self.window.configure(replace(self.config,subtitle_show_source=True,subtitle_show_languages=True))
        self.assertEqual(self.window.visible_text(),'[原文 · 中国語] 原文0\n[訳文 · 日本語] 訳文0')
        self.window.configure(replace(self.config,subtitle_show_source=True,subtitle_show_translation=False))
        self.assertEqual(self.window.visible_text(),'原文0')
        self.window.configure(replace(self.config,subtitle_show_source=False,subtitle_show_translation=False))
        self.assertFalse(self.window.isVisible()); self.assertFalse(self.window.timer.isActive())

    def test_larger_history_count_recovers_stored_entries_up_to_ten(self):
        self.fill(12)
        self.assertEqual(len(self.window.entries),10)
        self.window.configure(replace(self.config,subtitle_history_count=1))
        self.assertEqual(self.window.visible_text(),'訳文11')
        self.window.configure(replace(self.config,subtitle_history_count=10))
        self.assertEqual(len(self.window.visible_entries),10)
        self.assertEqual(self.window.visible_entries[0].source,'原文2')

    def test_hidden_capture_and_timer_expiry_can_be_recalled(self):
        self.fill(4,show=False); self.assertFalse(self.window.isVisible())
        self.assertTrue(self.window.show_history()); self.qt.processEvents()
        self.window.timer.timeout.emit(); self.assertFalse(self.window.isVisible())
        self.assertEqual(len(self.window.entries),4)
        self.assertTrue(self.window.show_history()); self.assertTrue(self.window.timer.isActive())

    def test_preview_never_enters_real_history_and_clear_removes_it(self):
        self.fill(2); self.window.preview(); self.assertEqual(len(self.window.entries),2)
        self.assertNotIn('原文0',self.window.visible_text())
        self.window.show_history(); self.assertEqual(self.window.visible_text(),'訳文0\n訳文1')
        self.window.clear_history(); self.assertFalse(self.window.entries)
        self.assertFalse(self.window.show_history()); self.assertFalse(self.window.isVisible())

    def test_plain_text_only(self):
        self.window.add_translation('<b>source</b>','<img src="https://invalid.example/a">')
        self.assertEqual(self.window.text_labels[0].textFormat(),Qt.PlainText)
        self.assertIn('<img ',self.window.visible_text())

    def test_tall_history_fits_screen_and_remains_scrollable(self):
        config=replace(self.config,subtitle_font_size=48,subtitle_show_source=True,subtitle_history_count=10,subtitle_x=600,subtitle_y=550)
        self.window.configure(config)
        rect=QRect(0,0,800,600)
        with patch.object(self.window,'_screen_geometry',return_value=rect):
            for i in range(10): self.window.add_translation('長い原文です。'*20,'長い訳文です。'*20)
            self.qt.processEvents()
            self.assertLessEqual(self.window.height(),rect.height())
            self.assertTrue(rect.contains(self.window.geometry()))
            self.assertGreater(self.window.scroll.verticalScrollBar().maximum(),0)

    def test_preferences_roundtrip_and_legacy_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'):
                config=replace(self.config,subtitle_show_source=True,subtitle_show_translation=False,subtitle_show_languages=True,subtitle_history_count=7)
                config.save(); loaded=AppConfig.load()
                self.assertTrue(loaded.subtitle_show_source); self.assertFalse(loaded.subtitle_show_translation)
                self.assertTrue(loaded.subtitle_show_languages); self.assertEqual(loaded.subtitle_history_count,7)
        self.assertEqual(AppConfig().subtitle_history_count,4)
        for count in (0,11,2.5):
            with self.assertRaises(ValueError): replace(self.config,subtitle_history_count=count).validate()

    def test_edge_resize_all_eight_directions_and_screen_limits(self):
        original=QRect(-900,100,600,300); bounds=QRect(-1200,0,1200,900)
        for edges in (Qt.LeftEdge,Qt.RightEdge,Qt.TopEdge,Qt.BottomEdge,Qt.LeftEdge|Qt.TopEdge,
                      Qt.LeftEdge|Qt.BottomEdge,Qt.RightEdge|Qt.TopEdge,Qt.RightEdge|Qt.BottomEdge):
            for delta in (QPoint(100,50),QPoint(-4000,-4000),QPoint(4000,4000)):
                result=self.window.resized_rect(original,delta,edges,bounds)
                self.assertTrue(bounds.contains(result))
                self.assertGreaterEqual(result.width(),400); self.assertGreaterEqual(result.height(),120)

    def test_drag_corner_saves_fixed_size_and_next_translation_keeps_it(self):
        with patch.object(self.window,'_screen_geometry',return_value=QRect(0,0,1200,900)):
            self.fill(4); self.window.move(100,100)
            start=self.window.geometry().bottomRight()-QPoint(2,2); end=start+QPoint(120,80)
            emitted=[]; self.window.resized.connect(lambda *args:emitted.append(args))
            def event(kind,point,button,buttons):
                return QMouseEvent(kind,QPointF(self.window.mapFromGlobal(point)),QPointF(point),button,buttons,Qt.NoModifier)
            self.window.mousePressEvent(event(QEvent.MouseButtonPress,start,Qt.LeftButton,Qt.LeftButton))
            self.window.mouseMoveEvent(event(QEvent.MouseMove,end,Qt.NoButton,Qt.LeftButton))
            self.window.mouseReleaseEvent(event(QEvent.MouseButtonRelease,end,Qt.LeftButton,Qt.NoButton))
            self.qt.processEvents(); size=self.window.size()
            self.assertEqual(len(emitted),1); self.assertEqual(self.config.subtitle_height,size.height())
            self.window.add_translation('短い原文','次の訳文'); self.qt.processEvents()
            self.assertEqual(self.window.size(),size)
