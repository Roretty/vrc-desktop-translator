import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock
from vrc_translator.chatbox_gpu_ocr import decode, pick_adapter
import numpy as np

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
from vrc_translator.chatbox_overlay import ChatboxTrack, find_bubbles


class ChatboxRefreshTests(unittest.TestCase):
    def test_same_bubble_is_reread_and_only_changed_text_is_retranslated(self):
        qt = QApplication.instance() or QApplication(['chatbox-tests', '-platform', 'offscreen'])
        broker = Mock()
        broker.snapshot.return_value = {'model': 'test'}
        def submit(job, priority, deadline):
            future = Future()
            future.set_result(f"translated: {job['text']}")
            return future
        broker.submit.side_effect = submit
        track = ChatboxTrack(SimpleNamespace(broker=broker, chatbox_ocr_status=Mock()))
        image = QImage(200, 80, QImage.Format.Format_RGB32)
        rect = image.rect()
        original = '你好'
        def recognize(crop, code):
            future = Future()
            future.set_result((original, 'test'))
            return future
        def update(now):
            track.update(rect, image, rect, 1., recognize, '中国語（簡体字）', '日本語', False, now=now)
        try:
            update(10.)
            update(10.1)
            self.assertEqual(track.text, 'translated: 你好')
            update(11.2)
            update(11.3)
            self.assertEqual(broker.submit.call_count, 1)
            original = '你好吗'
            update(12.4)
            update(12.5)
            self.assertEqual(track.text, 'translated: 你好吗')
            self.assertEqual(broker.submit.call_count, 2)
        finally:
            track.label.close()


class ChatboxDetectionTests(unittest.TestCase):
    def test_gpu_selection_by_name_and_auto_default_adapter(self):
        cards = [(0, "NVIDIA GeForce RTX 5080"), (2, "NVIDIA GeForce RTX 3050")]
        self.assertEqual(pick_adapter(cards, 'auto'), cards[0])
        self.assertEqual(pick_adapter(cards, cards[1][1]), cards[1])
        with self.assertRaises(RuntimeError):
            pick_adapter(cards, 'unavailable')

    def test_decoder_keeps_repeated_letters_separated_by_blank(self):
        scores = np.eye(3)[[1, 1, 0, 1, 2, 2]]
        self.assertEqual(decode(scores, ['', '怪', '呢']), ('怪怪呢', 1.0))

    def test_finds_gray_rotated_chatbox_without_matching_nearby_white_shapes(self):
        image = QImage(1600, 900, QImage.Format.Format_RGB32)
        image.fill(QColor("#775034"))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(350, 240)
        painter.rotate(22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(45, 54, 54))
        painter.drawRoundedRect(QRect(-240, -38, 480, 76), 24, 24)
        painter.setBrush(Qt.GlobalColor.white)
        for x in range(-210, 211, 30):
            painter.drawRect(x, -12, 14, 24)
        painter.drawRect(-175, 65, 190, 10)
        painter.end()
        bubbles = find_bubbles(image)
        self.assertEqual(len(bubbles), 1)
        self.assertTrue(bubbles[0].contains(350, 240))

    def test_skips_warm_background_without_chatbox(self):
        image = QImage(450, 300, QImage.Format.Format_RGB32)
        image.fill(QColor("#775034"))
        self.assertFalse(find_bubbles(image))
