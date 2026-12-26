"""Offline, readable white/beige theme inspired by Feathercloth's normal palette."""
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QListView, QStyledItemDelegate
from .config import FROZEN, ROOT, RESOURCE_DIR


def load_fonts(app):
    folder=RESOURCE_DIR/'fonts' if FROZEN else ROOT/'assets/fonts'
    font=folder/'NotoSansJP.ttf'
    if font.exists(): QFontDatabase.addApplicationFont(str(font))
    text_font=QFont()
    text_font.setFamilies(['Segoe UI','Meiryo UI','Yu Gothic UI','Noto Sans JP'])
    text_font.setPixelSize(15); text_font.setWeight(QFont.Normal)
    text_font.setStyleStrategy(QFont.PreferAntialias)
    app.setFont(text_font)


def style_choices(window):
    for field in window.findChildren(QComboBox):
        view = QListView(field)
        view.setUniformItemSizes(True)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        field.setView(view)
        field.setItemDelegate(QStyledItemDelegate(field))
        view.setCurrentIndex(field.model().index(field.currentIndex(),field.modelColumn(),field.rootModelIndex()))
        field.setMaxVisibleItems(10)


STYLE="""
QWidget {font-family:'Segoe UI','Meiryo UI','Yu Gothic UI','Noto Sans JP';font-size:15px;font-weight:400;color:#25231f;}
QMainWindow,QDialog,QWidget#root,QWidget#page,QWidget#conversationPage,QWidget#settingsPage {background:#ffffff;}
QWidget#sidebar,QWidget#sidebarBody,QScrollArea#sidebarScroll {background:#fff2cc;border:0;}
QLabel#brand {font-size:17px;font-weight:700;}
QLabel#title {font-size:20px;font-weight:700;}
QLabel#muted,QLabel#activity {color:#645c4c;font-size:13px;}
QLabel#sectionLabel {color:#61543b;font-size:13px;padding-top:9px;}
QLabel#badge {color:#51452f;background:#fff9e8;border:1px solid #c8ba8b;border-radius:5px;padding:3px 8px;font-size:11px;}
QWidget#languagePanel {background:transparent;border:0;}
QGroupBox {background:#ffffff;border:1px solid #ddd3b5;border-radius:8px;margin-top:13px;padding:17px 14px 14px;}
QGroupBox::title {subcontrol-origin:margin;left:14px;color:#51452f;padding:0 6px;}
QPushButton {color:#25231f;background:#ffffff;border:1px solid #c8ba8b;border-radius:6px;padding:8px 12px;min-height:20px;}
QPushButton:hover {background:#fff9e8;border-color:#96804a;}
QPushButton:focus {border-color:#6d5a2c;}
QPushButton#primary {color:#ffffff;background:#333333;border:1px solid #333333;font-weight:700;}
QPushButton#primary:hover {background:#4b4234;border-color:#96804a;}
QPushButton:disabled {background:#f4f1e9;color:#9b9589;border-color:#e0dacd;}
QPushButton#quiet {background:transparent;border:1px solid transparent;color:#62543c;padding:4px 8px;}
QPushButton#quiet:hover {background:#fff9e8;border-color:#c8ba8b;color:#25231f;}
QPushButton#collapse {background:transparent;border:0;font-size:24px;padding:0;}
QPushButton#navigation {text-align:left;background:transparent;border:1px solid transparent;border-radius:6px;padding:12px;}
QPushButton#navigation:hover {background:#fff9e8;border-color:#c8ba8b;}
QPushButton#navigation:checked {background:#ffffff;border-color:#96804a;color:#25231f;font-weight:700;}
QComboBox,QSpinBox,QDoubleSpinBox,QLineEdit,QPlainTextEdit {background:#ffffff;color:#25231f;border:1px solid #c8ba8b;border-radius:6px;padding:7px;selection-background-color:#ffe599;selection-color:#000000;}
QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus,QLineEdit:focus {border-color:#96804a;}
QComboBox:disabled,QSpinBox:disabled,QDoubleSpinBox:disabled {background:#f6f3eb;color:#8d8577;border-color:#e1d9c7;}
QComboBox {padding-right:38px;combobox-popup:0;}
QComboBox:hover {border-color:#96804a;}
QComboBox::drop-down {subcontrol-origin:border;subcontrol-position:top right;width:32px;background:#fff9e8;border-left:1px solid #ddd3b5;border-top-right-radius:6px;border-bottom-right-radius:6px;}
QComboBox::drop-down:hover {background:#fff2cc;}
QComboBox::drop-down:disabled {background:#f6f3eb;border-color:#e1d9c7;}
QComboBox::down-arrow {image:url("@UI@/chevron-down.svg");width:12px;height:12px;}
QComboBox QAbstractItemView {background:#ffffff;color:#25231f;border:1px solid #c8ba8b;border-radius:6px;padding:4px;outline:0;selection-background-color:#fff2cc;selection-color:#25231f;}
QComboBox QAbstractItemView::item {min-height:24px;padding:6px 10px;border:0;border-radius:4px;}
QComboBox QAbstractItemView::item:hover {background:#fff9e8;color:#25231f;}
QComboBox QAbstractItemView::item:selected {background:#fff2cc;color:#25231f;}
QSpinBox,QDoubleSpinBox {padding-right:32px;}
QSpinBox::up-button,QDoubleSpinBox::up-button {subcontrol-origin:border;subcontrol-position:top right;width:26px;background:#fff9e8;border-left:1px solid #ddd3b5;border-top-right-radius:6px;}
QSpinBox::down-button,QDoubleSpinBox::down-button {subcontrol-origin:border;subcontrol-position:bottom right;width:26px;background:#fff9e8;border-left:1px solid #ddd3b5;border-top:1px solid #ddd3b5;border-bottom-right-radius:6px;}
QSpinBox::up-button:hover,QSpinBox::down-button:hover,QDoubleSpinBox::up-button:hover,QDoubleSpinBox::down-button:hover {background:#fff2cc;}
QSpinBox::up-button:disabled,QSpinBox::down-button:disabled,QDoubleSpinBox::up-button:disabled,QDoubleSpinBox::down-button:disabled {background:#f6f3eb;}
QSpinBox::up-arrow,QDoubleSpinBox::up-arrow {image:url("@UI@/chevron-up.svg");width:10px;height:10px;}
QSpinBox::down-arrow,QDoubleSpinBox::down-arrow {image:url("@UI@/chevron-down.svg");width:10px;height:10px;}
QComboBox,QSpinBox,QDoubleSpinBox,QLineEdit {min-height:22px;}
QLineEdit#compose {padding:12px;font-size:15px;background:#ffffff;}
QTextBrowser {background:#ffffff;border:0;padding:8px;selection-background-color:#ffe599;selection-color:#000000;}
QScrollArea,QTabWidget::pane {border:0;background:#ffffff;}
QTabBar::tab {background:#fff9e8;padding:10px 18px;color:#645c4c;}
QTabBar::tab:selected {background:#fff2cc;color:#25231f;border-bottom:2px solid #96804a;}
QProgressBar {background:#ede7d6;color:#51452f;border:0;border-radius:3px;text-align:center;min-height:6px;max-height:18px;}
QProgressBar::chunk {background:#bba56d;border-radius:3px;}
QCheckBox {spacing:9px;}
QCheckBox:disabled {color:#9b9589;}
QCheckBox::indicator {width:24px;height:16px;border:1px solid #b3a47d;border-radius:8px;background:#eee8d7;}
QCheckBox::indicator:checked {background:#5c5038;border-color:#96804a;}
QCheckBox::indicator:unchecked:hover {border-color:#6d5a2c;}
QSlider::groove:horizontal {height:10px;background:#e9e1cc;border-radius:5px;}
QSlider::sub-page:horizontal {background:#bba56d;border-radius:5px;}
QSlider::handle:horizontal {background:#ffffff;border:2px solid #62543c;width:16px;margin:-5px 0;border-radius:9px;}
QSlider::handle:horizontal:hover,QSlider::handle:horizontal:focus {border-color:#96804a;}
QScrollBar:vertical {background:transparent;width:8px;margin:0;}
QScrollBar::handle:vertical {background:#c8ba8b;border-radius:4px;min-height:26px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar:horizontal {background:transparent;height:8px;margin:0;}
QScrollBar::handle:horizontal {background:#c8ba8b;border-radius:4px;min-width:26px;}
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0;}
QToolTip {background:#fff9e8;color:#25231f;border:1px solid #c8ba8b;padding:6px;font-size:13px;}
""".replace('@UI@', (RESOURCE_DIR/'ui' if FROZEN else ROOT/'assets/ui').as_posix())
