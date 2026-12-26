"""Opt-in UI and automatic-language release test. No microphone or external OSC."""
import json
import os
import sys
import time
from pathlib import Path
import numpy as np
from scipy.io import wavfile
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from .config import DATA_DIR, AUTO_LANGUAGE, AppConfig


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-interface' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-interface data directory required')
    directory=Path(sys.argv[sys.argv.index('--qa-audio-dir')+1])
    cases=[('chinese-sample.wav','中国語（簡体字）'),('english.wav','英語'),('japanese.wav','日本語')]
    window._capture=lambda:None; window.selftest_results=[]
    report={'detections':[],'layouts':[],'errors':[]}
    state={'phase':'init','deadline':time.monotonic()+150,'case':0,'count':0}
    old_warning=QMessageBox.warning
    QMessageBox.warning=lambda *args: report['errors'].append(str(args[2]))
    timer=QTimer(window)

    def finish(success,error=''):
        timer.stop(); report.update(success=success,error=error,results=window.selftest_results,log=window.log.toPlainText())
        (DATA_DIR/'interface.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        QMessageBox.warning=old_warning; window.close()

    def snapshot(name):
        QApplication.processEvents()
        window.grab().save(str(DATA_DIR/f'{name}.png'))
        report['layouts'].append({'name':name,'width':window.width(),'height':window.height(),
            'chat_height':window.log.height(),'compose_visible':window.compose_text.isVisible(),
            'settings_visible':window.settings_dialog.isVisible()})
        assert window.log.height()>=110
        assert window.log.geometry().bottom()<window.compose_text.geometry().top()
        assert window.compose_text.geometry().bottom()<window.centralWidget().height()

    def next_audio():
        filename,_=cases[state['case']]
        rate,audio=wavfile.read(directory/filename)
        if audio.dtype.kind in 'iu': audio=audio.astype(np.float32)/max(abs(np.iinfo(audio.dtype).min),np.iinfo(audio.dtype).max)
        else: audio=audio.astype(np.float32)
        if audio.ndim>1: audio=audio.mean(axis=1)
        assert window._submit('incoming',audio,rate,'',True)
        state['count']=len(window.selftest_results); state['phase']='audio'

    def tick():
        try:
            if time.monotonic()>state['deadline']: finish(False,'Timeout: '+state['phase']); return
            if report['errors']: finish(False,str(report['errors'])); return
            phase=state['phase']
            if phase=='init' and window.gpu.count():
                window.fields['incoming_enabled'].setChecked(True); window.fields['outgoing_enabled'].setChecked(False)
                window.mode.setCurrentIndex(window.mode.findData('device'))
                field=window.fields['incoming_language']; field.setCurrentIndex(field.findData(AUTO_LANGUAGE))
                window.osc_box.setChecked(False); window.subtitle_box.setChecked(False)
                window.log.add_translation('incoming','今天有点卡，要不要换个房间？',[('日本語','今日はちょっと重いね。別のインスタンスに移る？')],.8,True,'自動: 中国語')
                window.log.add_translation('outgoing','うん、とりあえずフレンドのところへ行こう。',
                    [('中国語（簡体字）','嗯，先去朋友那边吧。'),('英語',"Yeah, let's go join our friend for now.")],1.2,True)
                snapshot('conversation')
                window._collapse_sidebar(); snapshot('collapsed'); window._collapse_sidebar()
                for key,value in [('chat_language_2','英語'),('chat_language_3','中国語（繁体字）')]:
                    field=window.fields[key]; field.setCurrentIndex(field.findData(value))
                window.extra_button.setChecked(True); window.test_toggle.click()
                window.resize(800,640); snapshot('compact-expanded')
                for i in range(window.tabs.count()):
                    window._show_settings(i); QApplication.processEvents()
                    window.grab().save(str(DATA_DIR/f'settings-{i}.png'))
                window._save_settings()
                assert not window.settings_dialog.isVisible()
                assert AppConfig.load().incoming_language==AUTO_LANGUAGE
                window.resize(920,760); window.test_toggle.click()
                window.log.clear(); window._start(); state['phase']='load'
            elif phase=='load':
                if window.state=='running': next_audio()
                elif window.state=='idle': finish(False,'Load failed'); return
            elif phase=='audio' and len(window.selftest_results)>state['count']:
                detection=dict(window.detected.get('incoming',{})); report['detections'].append(detection)
                expected=cases[state['case']][1]
                assert detection.get('automatic') and detection.get('language')==expected, (expected,detection)
                assert not window.osc.pending
                assert not window.subtitle.isVisible()
                state['case']+=1
                if state['case']<len(cases): next_audio()
                else:
                    state['count']=len(window.selftest_results)
                    window.compose_text.setText('こんにちは。また遊ぼう！'); window._send_text(); state['phase']='typed'
            elif phase=='typed' and len(window.selftest_results)>state['count']:
                result=window.selftest_results[-1]['translation']
                assert all(code in result for code in ('ZH-CN:','EN:','ZH-TW:'))
                assert not window.osc.pending
                snapshot('automatic-results'); report['performance']=dict(window.measurements)
                window._stop(); state['phase']='stop'
            elif phase=='stop' and window.state=='idle':
                assert window.language_panel.isEnabled() and window.voice_controls.isEnabled()
                window._show_settings(2); window._save_settings()
                assert AppConfig.load().incoming_language==AUTO_LANGUAGE
                finish(True)
        except Exception:
            import traceback
            finish(False,traceback.format_exc())
    timer.timeout.connect(tick); timer.start(100)
