"""Synthetic slider/meter and alpha verification; never opens an audio device or AI."""
import json
import os
import time
from PySide6.QtCore import QTimer, Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider
from .config import DATA_DIR, AppConfig


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-sliders' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-sliders data directory required')
    deadline=time.monotonic()+45
    report={'checks':[],'background_alpha':{}}

    def check():
        try:
            if window.detecting or not window.gpu.count():
                if time.monotonic()>deadline: raise RuntimeError('Device detection timed out')
                QTimer.singleShot(150,check); return
            window.osc_box.setChecked(False); window._show_settings(0)
            sentence=window.fields['sentence_boundaries']; assert sentence.isChecked()
            sentence.setChecked(False); window._save_settings()
            assert not AppConfig.load().sentence_boundaries
            sentence.setChecked(True); window._save_settings()
            assert AppConfig.load().sentence_boundaries
            report['checks'].append('sentence-boundaries-switch-saves-both-states')
            old_upper=window.fields['max_speech_s'].value()
            window.fields['silence_s'].setValue(.45); window._save_settings()
            assert AppConfig.load().silence_ms==450 and AppConfig.load().max_speech_s==old_upper
            window._show_settings(0)
            scroll=window.tabs.widget(0); scroll.ensureWidgetVisible(window.fields['silence_s'])
            QApplication.processEvents(); window.grab().save(str(DATA_DIR/'timing-seconds.png'))
            scroll.ensureWidgetVisible(window.osc_settings); QApplication.processEvents()
            window.grab().save(str(DATA_DIR/'audio-timing-osc.png'))
            report['checks'].append('silence-seconds-convert-save-and-preserve-upper-limit')
            window._show_settings(2); scroll=window.tabs.widget(2); scroll.verticalScrollBar().setValue(0)
            QApplication.processEvents(); window.grab().save(str(DATA_DIR/'settings-opacity.png'))
            window.fields['subtitle_show_translation'].setChecked(True)
            window.subtitle.configure(window._read_config()); window.subtitle.preview()
            original_text=window.subtitle.visible_text()
            for opacity,alpha in ((0,0),(50,128),(100,255)):
                control=window.fields['subtitle_background_opacity']
                control.setValue(opacity); QApplication.processEvents()
                image=window.subtitle.grab().toImage()
                actual=image.pixelColor(20,image.height()-8).alpha()
                assert actual==alpha,(opacity,actual)
                assert window.subtitle.visible_text()==original_text
                assert window.subtitle.windowOpacity()==1.0
                report['background_alpha'][str(opacity)]=actual
                window.subtitle.grab().save(str(DATA_DIR/f'overlay-{opacity}.png'))
            control.slider.setFocus(); QTest.keyClick(control.slider,Qt.Key_Home)
            assert control.value()==0
            QTest.keyClick(control.slider,Qt.Key_End); assert control.value()==100
            control.setValue(55)
            assert AppConfig.load().subtitle_background_opacity==55
            report['checks'].append('background-only-alpha-and-keyboard-save')
            window.state='running'
            for group in (window.audio_device_settings,window.audio_timing_settings,window.osc_settings,window.detail_widget):
                group.setEnabled(False)
            sensitivity=window.fields['vad_threshold']; assert sensitivity.isEnabled()
            sensitivity.setValue(.009); sensitivity.set_monitoring(True)
            speaker=window.fields['incoming_vad_threshold']; assert speaker.isEnabled()
            speaker.setValue(.025); speaker.set_monitoring(True)
            window._show_settings(0); scroll=window.tabs.widget(0)
            scroll.ensureWidgetVisible(window.speaker_sensitivity_settings); QApplication.processEvents()
            for name,level,speaker_level in (('quiet',.003,.002),('voice',.035,.05)):
                window.events.put(('capture',(window.generation,'level',('outgoing',level))))
                window.events.put(('capture',(window.generation,'level',('incoming',speaker_level))))
                window._poll(); QApplication.processEvents()
                assert sensitivity.slider.level==level
                assert speaker.slider.level==speaker_level
                window.grab().save(str(DATA_DIR/f'microphone-{name}.png'))
            window.events.put(('capture',(window.generation,'level',('outgoing',.003))))
            window.events.put(('capture',(window.generation,'level',('incoming',.004))))
            window._poll(); QApplication.processEvents()
            assert sensitivity.slider.peak_level>=.035 and speaker.slider.peak_level>=.05
            window.grab().save(str(DATA_DIR/'audio-peak-hold.png'))
            slider=sensitivity.slider; option=QStyleOptionSlider(); slider.initStyleOption(option)
            handle=slider.style().subControlRect(QStyle.CC_Slider,option,QStyle.SC_SliderHandle,slider)
            QTest.mousePress(slider,Qt.LeftButton,pos=handle.center())
            QTest.mouseMove(slider,QPoint(slider.width()-12,slider.height()//2))
            QTest.mouseRelease(slider,Qt.LeftButton,pos=QPoint(slider.width()-12,slider.height()//2))
            assert sensitivity.value()>.1,sensitivity.value()
            assert speaker.value()==.025
            assert sensitivity.slider.level<sensitivity.value()
            window.grab().save(str(DATA_DIR/'microphone-dragged.png'))
            sensitivity.setValue(.009)
            speaker.slider.setFocus(); QTest.keyClick(speaker.slider,Qt.Key_End)
            assert speaker.value()==.3 and sensitivity.value()==.009
            speaker.setValue(.03); window._save_sensitivity()
            saved=AppConfig.load()
            assert (saved.vad_threshold,saved.incoming_vad_threshold)==(.009,.03)
            report['checks'].append('independent-microphone-speaker-event-meters-live-adjust-and-save')
            sensitivity.set_monitoring(False); assert sensitivity.slider.level==0
            speaker.set_monitoring(False); assert speaker.slider.peak_level==0
            window.state='idle'
            for group in (window.audio_device_settings,window.audio_timing_settings,window.osc_settings,window.detail_widget):
                group.setEnabled(True)
            window._show_conversation(); window.resize(800,640)
            window.asr.setCurrentIndex(window.asr.findData('large-v3-turbo'))
            for index in range(window.translation.count()):
                window.translation.setCurrentIndex(index); QApplication.processEvents()
                label=window.model_summary
                assert label.width()<=window.sidebar_scroll.viewport().width()
                assert label.height()>=label.heightForWidth(label.width())
                window.sidebar_scroll.ensureWidgetVisible(label); QApplication.processEvents()
                window.grab().save(str(DATA_DIR/f'model-{index}-compact.png'))
            report['checks'].append('four-model-summaries-with-large-asr-fit-compact-sidebar')
            report['success']=True
        except Exception:
            import traceback
            report.update(success=False,error=traceback.format_exc())
        finally:
            if 'success' in report:
                window.state='idle'
                (DATA_DIR/'sliders-ui.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                window.close()

    QTimer.singleShot(1800,check)
