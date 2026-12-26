from collections import deque
from dataclasses import dataclass
from PySide6.QtCore import Qt, QTimer, Signal, QEvent, QPoint, QRect
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget, QScrollArea
from PySide6.QtGui import QColor, QPainter


@dataclass(frozen=True)
class SubtitleEntry:
    source: str
    translation: str
    source_language: str = ''
    target_language: str = ''

class SubtitleWindow(QWidget):
    moved = Signal(int, int)
    resized = Signal(int, int, int, int)

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName('subtitleOverlay')
        self.setStyleSheet('QWidget#subtitleOverlay {background:transparent;} QLabel {background:transparent;}')
        self.outer = QVBoxLayout(self); self.outer.setContentsMargins(20,12,20,16); self.outer.setSpacing(8)
        self.hint = QLabel(); self.hint.setWordWrap(True); self.hint.setStyleSheet('color:#89a3c0;font-size:11px;')
        self.hint.installEventFilter(self); self.outer.addWidget(self.hint)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet('QScrollArea {border:0;background:transparent;}')
        self.content = QWidget(); self.content.setStyleSheet('background:transparent;')
        self.rows = QVBoxLayout(self.content); self.rows.setContentsMargins(0,0,0,0); self.rows.setSpacing(9)
        self.scroll.setWidget(self.content); self.outer.addWidget(self.scroll)
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.timeout.connect(self.hide)
        self.offset = None; self.config = None
        self.drag_edges = Qt.Edges(); self.drag_start = None; self.drag_rect = None
        self.entries = deque(maxlen=10)  # Session memory only, independent of the selected display count.
        self.preview_entries = None; self.visible_entries = []; self.text_labels = []

    def configure(self, config):
        self.config = config
        self.update()
        if self.isVisible(): self._present(restart_timer=False)

    def paintEvent(self,event):
        painter=QPainter(self); painter.setRenderHint(QPainter.Antialiasing)
        alpha=round(255*self.config.subtitle_background_opacity/100) if self.config else 235
        painter.setPen(Qt.NoPen); painter.setBrush(QColor(0,0,0,alpha))
        painter.drawRoundedRect(self.rect(),12,12); painter.end()

    def add_translation(self, source, translation, source_language='', target_language='', show=True):
        if not source and not translation: return
        self.entries.append(SubtitleEntry(source,translation,source_language,target_language))
        self.preview_entries = None
        if show: self._present()

    def show_text(self, text):
        self.add_translation('', text)

    def show_history(self):
        self.preview_entries = None
        return self._present()

    def preview(self):
        self.preview_entries = [SubtitleEntry('你好，要不要一起去别的世界？',
            'こんにちは。一緒に別のワールドへ行かない？', '中国語', '日本語')]
        return self._present()

    def clear_history(self):
        self.entries.clear(); self.preview_entries = None; self.visible_entries = []
        self.timer.stop(); self.hide(); self._clear_rows()

    def _clear_rows(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().hide(); item.widget().deleteLater()
        self.text_labels = []

    def _screen_geometry(self):
        screens = [s.availableGeometry() for s in QApplication.screens()]
        if (self.config.subtitle_x,self.config.subtitle_y) != (-1,-1):
            point = QPoint(self.config.subtitle_x,self.config.subtitle_y)
            for rect in screens:
                if rect.contains(point): return rect
        return QApplication.primaryScreen().availableGeometry()

    def _render(self):
        self._clear_rows()
        available = self.preview_entries if self.preview_entries is not None else list(self.entries)
        self.visible_entries = available[-self.config.subtitle_history_count:]
        preview=self.preview_entries is not None
        self.hint.setVisible(preview)
        self.hint.setText('表示サンプル · 端でサイズ変更 / 中で移動 · ダブルクリックで隠す' if preview else '')
        for entry in self.visible_entries:
            row = QWidget(); lines = QVBoxLayout(row); lines.setContentsMargins(6,4,6,5); lines.setSpacing(3)
            for enabled,text,language,name,color,size in (
                (self.config.subtitle_show_source,entry.source,entry.source_language,'原文','#a9bbd1',max(14,self.config.subtitle_font_size-4)),
                (self.config.subtitle_show_translation,entry.translation,entry.target_language,'訳文','#ffffff',self.config.subtitle_font_size)):
                if not enabled or not text: continue
                label = QLabel(); label.setWordWrap(True); label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                label.setTextFormat(Qt.PlainText)
                prefix = f'[{name}' + (f' · {language}' if language else '') + '] ' if self.config.subtitle_show_languages else ''
                label.setText(prefix + text)
                label.setStyleSheet(f"font-family:'Yu Gothic UI';font-size:{size}px;color:{color};font-weight:600;")
                label.installEventFilter(self); lines.addWidget(label); self.text_labels.append(label)
            if lines.count():
                self.rows.addWidget(row); row.show()  # Include the new row in height-for-width before the next event-loop pass.
            else: row.deleteLater()
        return bool(self.text_labels)

    def _size_content(self, width, height=0):
        rect = self._screen_geometry()
        self.setFixedWidth(min(width,rect.width()))
        # Reserve scrollbar width even when hidden to avoid a wrapping feedback loop.
        self.content.setFixedWidth(max(80,self.width()-60))
        self.rows.invalidate(); self.rows.activate()
        natural = self.rows.heightForWidth(self.content.width())
        if natural < 0: natural = self.rows.sizeHint().height()
        self.content.setFixedHeight(natural)
        header=0 if self.hint.isHidden() else max(self.hint.heightForWidth(max(80,self.width()-40)),self.hint.sizeHint().height())
        overhead=28+(self.outer.spacing()+header if not self.hint.isHidden() else 0)
        desired=min(height,rect.height()) if height else min(natural+2+overhead,int(rect.height()*.75))
        self.scroll.setFixedHeight(max(20,desired-overhead))
        self.setFixedHeight(self.scroll.height()+overhead)

    def _present(self, restart_timer=True):
        if not self.config: return False
        if not self._render():
            self.timer.stop(); self.hide(); return False
        rect = self._screen_geometry()
        self._size_content(self.config.subtitle_width,self.config.subtitle_height)
        if (self.config.subtitle_x,self.config.subtitle_y) != (-1,-1) and rect.contains(self.config.subtitle_x,self.config.subtitle_y):
            x,y = self.config.subtitle_x,self.config.subtitle_y
        else:
            x,y = rect.x()+(rect.width()-self.width())//2,rect.bottom()-self.height()-60
        x = max(rect.left(),min(x,rect.right()-self.width()+1))
        y = max(rect.top(),min(y,rect.bottom()-self.height()+1))
        self.move(x,y); self.show()
        QTimer.singleShot(0,self._scroll_to_latest)
        if restart_timer: self.timer.start(self.config.subtitle_seconds*1000)
        return True

    def _scroll_to_latest(self):
        self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum())

    def visible_text(self):
        return '\n'.join(label.text() for label in self.text_labels)

    def eventFilter(self, obj, event):
        handlers = {QEvent.MouseButtonPress:self.mousePressEvent,QEvent.MouseMove:self.mouseMoveEvent,
                    QEvent.MouseButtonRelease:self.mouseReleaseEvent,QEvent.MouseButtonDblClick:self.mouseDoubleClickEvent}
        if event.type() in handlers:
            handlers[event.type()](event); return True
        return super().eventFilter(obj,event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            point=event.globalPosition().toPoint()
            self.drag_edges=self._edges_at(self.mapFromGlobal(point))
            self.drag_start=point; self.drag_rect=self.geometry()
            self.offset = point - self.pos()
            self.timer.stop()

    def _edges_at(self, point):
        edges=Qt.Edges(); margin=9
        if point.x()<margin: edges|=Qt.LeftEdge
        elif point.x()>=self.width()-margin: edges|=Qt.RightEdge
        if point.y()<margin: edges|=Qt.TopEdge
        elif point.y()>=self.height()-margin: edges|=Qt.BottomEdge
        return edges

    @staticmethod
    def resized_rect(original, delta, edges, bounds):
        rect=QRect(original); min_width=min(400,bounds.width()); min_height=min(120,bounds.height())
        if edges & Qt.LeftEdge: rect.setLeft(max(bounds.left(),min(original.left()+delta.x(),original.right()-min_width+1)))
        if edges & Qt.RightEdge: rect.setRight(min(bounds.right(),max(original.right()+delta.x(),original.left()+min_width-1)))
        if edges & Qt.TopEdge: rect.setTop(max(bounds.top(),min(original.top()+delta.y(),original.bottom()-min_height+1)))
        if edges & Qt.BottomEdge: rect.setBottom(min(bounds.bottom(),max(original.bottom()+delta.y(),original.top()+min_height-1)))
        return rect

    def mouseMoveEvent(self, event):
        point=event.globalPosition().toPoint()
        if self.drag_edges and self.drag_start is not None:
            rect=self.resized_rect(self.drag_rect,point-self.drag_start,self.drag_edges,self._screen_geometry())
            self.config.subtitle_width,self.config.subtitle_height=rect.width(),rect.height()
            self.config.subtitle_x,self.config.subtitle_y=rect.x(),rect.y()
            self._size_content(rect.width(),rect.height()); self.move(rect.topLeft())
        elif self.offset is not None: self.move(point - self.offset)
        else:
            edges=self._edges_at(self.mapFromGlobal(point))
            horizontal=bool(edges & (Qt.LeftEdge|Qt.RightEdge)); vertical=bool(edges & (Qt.TopEdge|Qt.BottomEdge))
            cursor=Qt.ArrowCursor
            if horizontal and vertical:
                cursor=Qt.SizeFDiagCursor if edges in (Qt.LeftEdge|Qt.TopEdge,Qt.RightEdge|Qt.BottomEdge) else Qt.SizeBDiagCursor
            elif horizontal: cursor=Qt.SizeHorCursor
            elif vertical: cursor=Qt.SizeVerCursor
            self.setCursor(cursor)

    def mouseReleaseEvent(self, event):
        if self.offset is not None and self.config:
            self.config.subtitle_x,self.config.subtitle_y = self.x(),self.y()
            self.moved.emit(self.x(),self.y())
            if self.drag_edges: self.resized.emit(self.x(),self.y(),self.width(),self.height())
            self.timer.start(self.config.subtitle_seconds*1000)
        self.offset = None; self.drag_edges=Qt.Edges(); self.drag_start=None

    def mouseDoubleClickEvent(self, event):
        self.hide()
