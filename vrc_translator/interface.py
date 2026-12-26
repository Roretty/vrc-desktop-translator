"""Sidebar and in-window settings, using the app's existing controls and actions."""
from PySide6.QtCore import Qt, QSize, QRectF, Property, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPainterPath
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QScrollArea, QLayout,
                              QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)


def icon(kind, color='#62543c'):
    pixmap=QPixmap(48,48); pixmap.setDevicePixelRatio(2); pixmap.fill(Qt.transparent)
    painter=QPainter(pixmap); painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(color),1.7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    if kind=='mic':
        painter.drawRoundedRect(QRectF(9,3,6,12),3,3)
        path=QPainterPath(); path.moveTo(6,11); path.cubicTo(6,21,18,21,18,11); painter.drawPath(path)
        painter.drawLine(12,19,12,22); painter.drawLine(9,22,15,22)
    elif kind=='listen':
        path=QPainterPath(); path.moveTo(4,15); path.lineTo(4,11); path.cubicTo(4,0,20,0,20,11); path.lineTo(20,15); painter.drawPath(path)
        painter.drawRoundedRect(QRectF(3,12,4,8),1,1); painter.drawRoundedRect(QRectF(17,12,4,8),1,1)
    elif kind=='send':
        path=QPainterPath(); path.moveTo(3,10); path.lineTo(21,3); path.lineTo(15,21); path.lineTo(11,13); path.closeSubpath(); painter.drawPath(path)
        painter.drawLine(11,13,21,3)
    elif kind=='subtitle':
        painter.drawRoundedRect(QRectF(3,5,18,14),2,2); painter.drawLine(6,10,18,10); painter.drawLine(6,14,13,14)
    elif kind=='pin':
        path=QPainterPath(); path.moveTo(8,3); path.lineTo(16,3); path.lineTo(15,11); path.lineTo(19,15)
        path.lineTo(5,15); path.lineTo(9,11); path.closeSubpath(); painter.drawPath(path); painter.drawLine(12,15,12,22)
    elif kind=='settings':
        painter.drawEllipse(QRectF(7,7,10,10)); painter.drawEllipse(QRectF(10,10,4,4))
        for angle in range(0,360,45):
            painter.save(); painter.translate(12,12); painter.rotate(angle); painter.drawLine(0,-8,0,-11); painter.restore()
    else:
        painter.drawRoundedRect(QRectF(3,4,18,14),2,2); painter.drawLine(7,8,17,8); painter.drawLine(7,12,14,12)
        painter.drawLine(7,18,7,22); painter.drawLine(7,22,12,18)
    painter.end(); return QIcon(pixmap)


class Switch(QCheckBox):
    """A standard checkbox with a labelled, right-aligned toggle."""
    def __init__(self, text, kind='subtitle', show_icon=True):
        super().__init__(text); self.kind=kind; self.show_icon=show_icon
        self.setMinimumHeight(42 if show_icon else 46)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self._position=0.0
        self.animation=QPropertyAnimation(self,b'position',self)
        self.animation.setDuration(140); self.animation.setEasingCurve(QEasingCurve.InOutCubic)
        self.toggled.connect(self._animate)

    def sizeHint(self): return QSize(218 if self.show_icon else 340,42 if self.show_icon else 46)

    def minimumSizeHint(self): return QSize(180,self.sizeHint().height())

    def _get_position(self): return self._position

    def _set_position(self,value): self._position=value; self.update()

    position=Property(float,_get_position,_set_position)

    def _animate(self,checked):
        self.animation.stop()
        if not self.isVisible(): self._set_position(float(checked)); return
        self.animation.setStartValue(self._position); self.animation.setEndValue(float(checked)); self.animation.start()

    def hitButton(self, position): return self.rect().contains(position)

    def paintEvent(self,event):
        painter=QPainter(self); painter.setRenderHint(QPainter.Antialiasing)
        if self.underMouse() and self.isEnabled():
            painter.setPen(Qt.NoPen); painter.setBrush(QColor('#fff9e8'))
            painter.drawRoundedRect(self.rect(),6,6)
        ink=QColor('#25231f' if self.isEnabled() else '#9b9589')
        if self.show_icon: icon(self.kind,ink.name()).paint(painter,8,(self.height()-20)//2,20,20)
        painter.setPen(ink)
        painter.drawText(self.rect().adjusted(38 if self.show_icon else 8,0,-64,0),
                         Qt.AlignVCenter|Qt.AlignLeft|Qt.TextWordWrap,self.text())
        pill=QRectF(self.width()-54,(self.height()-24)/2,44,24)
        painter.setPen(QPen(QColor('#b3a47d'),1)); painter.setBrush(QColor('#333333' if self.isChecked() and self.isEnabled() else '#d3ccbc'))
        painter.drawRoundedRect(pill,12,12)
        painter.setPen(Qt.NoPen); painter.setBrush(QColor('#ffffff' if self.isEnabled() else '#f0ece2'))
        x=pill.left()+3+20*self._position
        painter.drawEllipse(QRectF(x,pill.top()+3,18,18))
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush); painter.setPen(QPen(QColor('#96804a'),1))
            painter.drawRoundedRect(self.rect().adjusted(1,1,-1,-1),4,4)
        painter.end()


def _clear_layout(layout, keep):
    while layout.count():
        item=layout.takeAt(0)
        if item.widget():
            widget=item.widget()
            if widget in keep: widget.setParent(None)
            else: widget.hide(); widget.deleteLater()
        elif item.layout(): _clear_layout(item.layout(),keep)


def _section(text):
    label=QLabel(text); label.setObjectName('sectionLabel'); return label


def install_shell(window, old_root, performance_button, clear_button):
    root=QWidget(); root.setObjectName('root'); shell=QHBoxLayout(root)
    shell.setContentsMargins(0,0,0,0); shell.setSpacing(0)
    window.takeCentralWidget(); window.setCentralWidget(root)
    window.sidebar_stack=QStackedWidget(); shell.addWidget(window.sidebar_stack)
    window.pages=QStackedWidget(); shell.addWidget(window.pages,1)

    window.sidebar=QWidget(); window.sidebar.setObjectName('sidebar')
    side=QVBoxLayout(window.sidebar); side.setContentsMargins(10,10,10,12); side.setSpacing(8)
    brand_row=QHBoxLayout(); side.addLayout(brand_row)
    window.brand=QLabel('VRC <span style="color:#805d20">Translator</span>'); window.brand.setObjectName('brand')
    brand_row.addWidget(window.brand,1)
    window.collapse_button=QPushButton('‹'); window.collapse_button.setObjectName('collapse')
    window.collapse_button.setFixedSize(28,32); window.collapse_button.setToolTip('左の操作欄を折りたたむ')
    window.collapse_button.clicked.connect(window._collapse_sidebar); brand_row.addWidget(window.collapse_button)
    body=QWidget(); body.setObjectName('sidebarBody'); controls=QVBoxLayout(body)
    body.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
    controls.setSizeConstraint(QLayout.SetNoConstraint)
    controls.setContentsMargins(0,0,0,0); controls.setSpacing(3)
    window.start_button.setMinimumWidth(0); window.start_button.setMinimumHeight(38); controls.addWidget(window.start_button)
    voice=window.voice_controls.layout()
    _clear_layout(voice,{window.fields['incoming_enabled'],window.fields['outgoing_enabled']})
    voice.setDirection(QVBoxLayout.TopToBottom); voice.setContentsMargins(0,0,0,0); voice.setSpacing(0)
    for key in ('outgoing_enabled','incoming_enabled'): voice.addWidget(window.fields[key])
    controls.addWidget(window.voice_controls)
    controls.addWidget(window.osc_box); controls.addWidget(window.subtitle_box)
    window.pin_box=Switch('最前面に固定','pin'); window.pin_box.setChecked(window.config.main_on_top)
    window.fields['main_on_top']=window.pin_box; window.pin_box.toggled.connect(window._pin_window); controls.addWidget(window.pin_box)

    language_keys=('mic_language','chat_language','incoming_language','subtitle_language')
    keep={*[window.fields[k] for k in language_keys],window.extra_button,window.extra_languages,window.detected_label}
    languages=window.language_panel.layout(); _clear_layout(languages,keep)
    # Moving the old layout to a temporary owner releases the panel's layout slot.
    spare=QWidget(); spare.setLayout(languages); spare.deleteLater()
    language_layout=QVBoxLayout(window.language_panel); language_layout.setContentsMargins(6,12,6,8); language_layout.setSpacing(6)
    language_layout.addWidget(_section('自分の言語'))
    for key in ('mic_language','chat_language'):
        if key=='chat_language': language_layout.addWidget(_section('翻訳先言語'))
        field=window.fields[key]; field.setMinimumWidth(0); field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        field.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        field.setMinimumContentsLength(12); language_layout.addWidget(field)
    language_layout.addWidget(window.extra_button)
    extra_keys=('chat_language_2','chat_language_3'); extra_layout=window.extra_languages.layout()
    _clear_layout(extra_layout,{window.fields[k] for k in extra_keys}); extra_layout.setDirection(QVBoxLayout.TopToBottom)
    for number,key in enumerate(extra_keys,2):
        window.fields[key].setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        window.fields[key].setMinimumWidth(0); window.fields[key].setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        window.fields[key].setMinimumContentsLength(12)
        extra_layout.addWidget(_section(f'翻訳先言語 {number}')); extra_layout.addWidget(window.fields[key])
    language_layout.addWidget(window.extra_languages)
    language_layout.addSpacing(8); language_layout.addWidget(_section('相手の言語 → 字幕'))
    for key in ('incoming_language','subtitle_language'):
        field=window.fields[key]; field.setMinimumWidth(0); field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        field.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        field.setMinimumContentsLength(12); language_layout.addWidget(field)
    language_layout.addWidget(window.detected_label); controls.addWidget(window.language_panel)
    controls.addWidget(_section('選択中のモデル')); controls.addWidget(window.model_summary)
    controls.addStretch()
    window.sidebar_scroll=QScrollArea(); window.sidebar_scroll.setObjectName('sidebarScroll')
    window.sidebar_scroll.setWidgetResizable(True); window.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    window.sidebar_scroll.setWidget(body); side.addWidget(window.sidebar_scroll,1)
    window.sidebar_rail=QWidget(); rail=QVBoxLayout(window.sidebar_rail); rail.setContentsMargins(0,0,0,0)
    window.rail_start=QPushButton(); window.rail_start.setIcon(icon('chat')); window.rail_start.setFixedHeight(38)
    window.rail_start.clicked.connect(window.start_button.click); rail.addWidget(window.rail_start)
    history=QPushButton(); history.setIcon(icon('subtitle')); history.setFixedHeight(38)
    history.setToolTip('字幕再表示'); history.clicked.connect(window._show_subtitle_history); rail.addWidget(history); rail.addStretch()
    side.addWidget(window.sidebar_rail,1); window.sidebar_rail.hide()
    window.settings_button.setIcon(icon('settings')); side.addWidget(window.settings_button)
    window.sidebar_stack.addWidget(window.sidebar)

    window.conversation_page=QWidget(); window.conversation_page.setObjectName('conversationPage')
    conversation=QVBoxLayout(window.conversation_page); conversation.setContentsMargins(14,10,14,10); conversation.setSpacing(8)
    head=QHBoxLayout(); conversation.addLayout(head)
    heading=QLabel('会話'); heading.setObjectName('title'); head.addWidget(heading)
    badge=QLabel('LOCAL'); badge.setObjectName('badge'); head.addWidget(badge); head.addStretch()
    window.subtitle_history_button.setIcon(icon('subtitle')); head.addWidget(window.subtitle_history_button)
    head.addWidget(clear_button)
    conversation.addWidget(window.log,1)
    audio=QHBoxLayout(); conversation.addLayout(audio)
    for key in ('incoming','outgoing'):
        window.capture_labels[key].setMinimumWidth(0); audio.addWidget(window.capture_labels[key])
        audio.addWidget(window.meters[key],1)
    window.status.setObjectName('muted'); window.status.setWordWrap(True); conversation.addWidget(window.status)
    window.activity.setObjectName('activity'); conversation.addWidget(window.activity)
    compose=QHBoxLayout(); compose.setSpacing(8); conversation.addLayout(compose)
    window.compose_text.setMinimumHeight(44); compose.addWidget(window.compose_text,1)
    window.send_button.setIcon(icon('send','#ffffff')); window.send_button.setMinimumHeight(44)
    window.send_button.setMinimumWidth(76); compose.addWidget(window.send_button)
    footer=QHBoxLayout(); conversation.addLayout(footer)
    hint=QLabel('Enterで実行'); hint.setObjectName('muted'); footer.addWidget(hint,1)
    footer.addWidget(window.test_toggle); conversation.addWidget(window.test_panel)
    window.pages.addWidget(window.conversation_page)

    window.settings_dialog.setObjectName('settingsPage'); window.settings_dialog.setMinimumSize(0,0)
    window.settings_dialog.layout().setContentsMargins(18,14,18,14)
    window.tabs.tabBar().hide(); window.pages.addWidget(window.settings_dialog)
    settings_head=QWidget(); settings_header=QHBoxLayout(settings_head); settings_header.setContentsMargins(0,0,0,8)
    window.settings_title=QLabel('設定'); window.settings_title.setObjectName('title'); settings_header.addWidget(window.settings_title,1)
    back=QPushButton('戻る'); back.setObjectName('quiet'); back.clicked.connect(window._save_settings); settings_header.addWidget(back)
    window.settings_dialog.layout().insertWidget(0,settings_head)
    window.settings_navigation=QWidget(); window.settings_navigation.setObjectName('sidebar')
    navigation=QVBoxLayout(window.settings_navigation); navigation.setContentsMargins(12,18,12,14); navigation.setSpacing(6)
    nav_title=QLabel('設定'); nav_title.setObjectName('title'); navigation.addWidget(nav_title); navigation.addSpacing(18)
    window.settings_nav_buttons=[]
    for index in range(window.tabs.count()):
        button=QPushButton(window.tabs.tabText(index)); button.setObjectName('navigation'); button.setCheckable(True)
        button.clicked.connect(lambda checked=False,i=index:window._show_settings(i))
        window.settings_nav_buttons.append(button); navigation.addWidget(button)
    dictionary=QPushButton('中国語辞書'); dictionary.setObjectName('navigation'); dictionary.clicked.connect(window._edit_dictionary); navigation.addWidget(dictionary)
    navigation.addStretch(); return_button=QPushButton('戻る'); return_button.clicked.connect(window._save_settings); navigation.addWidget(return_button)
    window.sidebar_stack.addWidget(window.settings_navigation)
    window.tabs.currentChanged.connect(window._settings_navigation_changed)
    window._settings_navigation_changed(window.tabs.currentIndex())
    window._set_sidebar_collapsed(window.config.sidebar_collapsed)
    window._pin_window(window.config.main_on_top)
    window._update_send_label(); window.osc_box.toggled.connect(window._update_send_label)
    old_root.deleteLater()
