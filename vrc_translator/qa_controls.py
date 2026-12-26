"""Isolated native caption, popup, spin-button and window-state verification."""
import json
import os
import time
from PySide6.QtCore import QTimer, Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSpinBox
from .config import DATA_DIR
from .window_theme import CAPTION_COLORS, apply_caption_colors


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-controls' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-controls data directory required')
    report={'checks':[]}
    deadline=time.monotonic()+45

    def colors(widget):
        # Caption colors are documented as Set-only attributes, not Get attributes.
        assert apply_caption_colors(widget), 'DWM rejected caption colors'
        return {str(attribute):hex(value) for attribute,value in CAPTION_COLORS.items()}

    def finish(error=None):
        report['success']=error is None
        if error: report['error']=error
        (DATA_DIR/'controls-ui.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        window.close()

    def check():
        try:
            if window.detecting or not window.gpu.count():
                if time.monotonic()>deadline: raise RuntimeError('Device detection timed out')
                QTimer.singleShot(150,check); return
            report['caption_colors']=colors(window)
            report['checks'].append('native-caption-colors')
            assert not window.windowFlags() & Qt.FramelessWindowHint
            original=window.geometry()
            window.showMaximized(); QApplication.processEvents(); assert window.isMaximized()
            window.showNormal(); QApplication.processEvents(); assert not window.isMaximized()
            window.setGeometry(original)
            window.showMinimized(); QApplication.processEvents(); assert window.isMinimized()
            window.showNormal(); QApplication.processEvents(); assert not window.isMinimized()
            window.resize(1100,780); QApplication.processEvents()
            report['checks'].append('native-maximize-minimize-restore')
            pin=window.pin_box.isChecked()
            window.pin_box.setChecked(not pin); QApplication.processEvents(); colors(window)
            window.pin_box.setChecked(pin); QApplication.processEvents(); colors(window)
            report['checks'].append('caption-after-always-on-top-toggle')
            field=window.fields['chat_language']; original_index=field.currentIndex()
            original_data=field.currentData()
            field.showPopup(); QTest.qWait(80)
            assert field.view().isVisible()
            report['popup_before']={'row':field.view().currentIndex().row(),'combo':field.currentIndex(),'enabled':field.isEnabled()}
            report['popup_size']={'width':field.view().width(),'height':field.view().height(),
                                 'row_height':field.view().sizeHintForRow(0),'count':field.count(),
                                 'scroll_max':field.view().verticalScrollBar().maximum()}
            assert field.view().height() >= min(field.count(),5)*field.view().sizeHintForRow(0)
            field.view().window().grab().save(str(DATA_DIR/'language-popup.png'))
            QTest.keyClick(field.view(),Qt.Key_Down)
            report['popup_down']={'row':field.view().currentIndex().row(),'combo':field.currentIndex()}
            QTest.keyClick(field.view(),Qt.Key_Return)
            assert field.currentIndex()==original_index+1, (field.currentIndex(),original_index)
            field.showPopup(); QTest.qWait(80); QTest.keyClick(field.view(),Qt.Key_Escape)
            assert field.currentIndex()==original_index+1
            field.setCurrentIndex(original_index); assert field.currentData()==original_data
            report['checks'].append('popup-select-and-escape-retain-language-data')
            window._show_settings(1); QApplication.processEvents()
            window.gpu.showPopup(); QTest.qWait(80)
            window.gpu.view().window().grab().save(str(DATA_DIR/'device-popup.png'))
            QTest.keyClick(window.gpu.view(),Qt.Key_Escape)
            window.grab().save(str(DATA_DIR/'settings-models.png'))
            window._show_settings(3); window.advanced_toggle.click(); QApplication.processEvents()
            spin=window.fields['context_size']; value=spin.value()
            option=QStyleOptionSpinBox(); spin.initStyleOption(option)
            up=spin.style().subControlRect(QStyle.CC_SpinBox,option,QStyle.SC_SpinBoxUp,spin)
            down=spin.style().subControlRect(QStyle.CC_SpinBox,option,QStyle.SC_SpinBoxDown,spin)
            assert up.width()>0 and down.width()>0
            QTest.mouseClick(spin,Qt.LeftButton,pos=up.center()); assert spin.value()==value+spin.singleStep()
            QTest.mouseClick(spin,Qt.LeftButton,pos=down.center()); assert spin.value()==value
            report['checks'].append('styled-spin-up-down-buttons')
            window.grab().save(str(DATA_DIR/'settings-numbers.png'))
            window._show_conversation()
            window.grab().save(str(DATA_DIR/'conversation.png'))
            finish()
        except Exception:
            import traceback
            finish(traceback.format_exc())

    QTimer.singleShot(1800,check)
