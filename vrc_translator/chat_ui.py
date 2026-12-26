"""Conversation-first desktop UI. No third-party artwork or UI source is copied."""
from collections import deque
from datetime import datetime
from html import escape
from PySide6.QtWidgets import QTextBrowser
from .theme import STYLE

def escaped(text):
    return escape(str(text)).replace('\n', '<br>')


class ConversationLog(QTextBrowser):
    """Chronological transcript: incoming on the left, outgoing on the right."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = deque(maxlen=160)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setMinimumHeight(110)
        self._render()

    def appendPlainText(self, text):
        self.entries.append(('notice', str(text)))
        self._render()

    def add_translation(self, direction, source, translations, seconds, test_only=False, detection=''):
        label = ('自分 · 送信' if direction == 'outgoing' else '相手 · 受信')
        if test_only: label += ' · 確認用／送信なし'
        stamp = datetime.now().strftime('%H:%M')
        meta = f'{label}  ·  {stamp}  ·  {seconds:.1f}秒'
        if detection: meta += f'  ·  {detection}'
        body = '<br>'.join(f'<span style="color:#6b604e;font-size:12px">{escaped(lang)}　</span>'
                          f'<span style="font-size:16px;color:#25231f">{escaped(text)}</span>'
                          for lang, text in translations)
        color='#805d20' if direction=='outgoing' else '#73517b'
        entry = (f'<span style="color:{color};font-size:12px">{escaped(meta)}</span><br>'
                 f'<span style="color:#615b51;font-size:14px">{escaped(source)}</span><br>{body}')
        self.entries.append((direction, entry))
        self._render()

    def clear(self):
        self.entries.clear()
        self._render()

    def _render(self):
        rows = []
        for kind, text in self.entries:
            if kind == 'notice':
                rows.append(f'<p style="color:#645c4c;font-size:13px">{escaped(text)}</p>')
                continue
            alignment='right' if kind=='outgoing' else 'left'
            rows.append(f'<p align="{alignment}" style="margin-top:8px;margin-bottom:18px">{text}</p>')
        content = ''.join(rows) if rows else (
            '<p align="center" style="color:#6b604e;font-size:17px"><br><br>会話はここに表示されます</p>')
        self.setHtml(content)
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())
