"""Opt-in device/ASR/translation QA with referenced WAV; no capture or OSC."""
import json
import os
import sys
import time
import numpy as np
from scipy.io import wavfile
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from .config import DATA_DIR


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-hardware' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-hardware data directory required')
    path=sys.argv[sys.argv.index('--qa-hardware-audio')+1]
    rate,audio=wavfile.read(path)
    if audio.dtype.kind in 'iu': audio=audio.astype(np.float32)/max(abs(np.iinfo(audio.dtype).min),np.iinfo(audio.dtype).max)
    else: audio=audio.astype(np.float32)
    if audio.ndim>1: audio=audio.mean(axis=1)
    window._capture=lambda:None
    report={'runs':[]}; state={'phase':'init','deadline':time.monotonic()+240}
    timer=QTimer(window); original_warning=QMessageBox.warning
    QMessageBox.warning=lambda *args:report.setdefault('dialogs',[]).append(str(args[2]))

    def finish(success,error=''):
        timer.stop(); report.update(success=success,error=error,log=window.log.toPlainText())
        (DATA_DIR/'hardware.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        QMessageBox.warning=original_warning; window.close()

    def tick():
        try:
            if time.monotonic()>state['deadline']: finish(False,'timeout '+state['phase']); return
            if report.get('dialogs'): finish(False,str(report['dialogs'])); return
            if state['phase']=='init' and window.gpu.count() and not window.detecting:
                selected=[next(d for d in window.gpus if d.backend=='cpu')]
                selected += [d for d in window.gpus if d.backend=='vulkan' and 'AMD Radeon(TM)' in d.name][:1]
                selected += [d for d in window.gpus if d.backend=='cuda' and '3050' in d.name][:1]
                state['devices']=selected; state['index']=0; state['phase']='next'
                variants=['hy-mt2-1.8b-q8_0']
                if '--qa-hardware-models' in sys.argv:
                    variants+=['hy-mt2-7b-q4_k_m','translategemma-4b-q8_0','qwen3.5-9b-q3_k_m']
                state['cases']=[(d,key) for d in selected for key in variants]
                report['detected']=[d.label for d in window.gpus]
                report['system']=window.system_label.text()
            if state['phase']=='next':
                device,key=state['cases'][state['index']]
                window.gpu.setCurrentIndex(window.gpu.findData(device.uuid)); window._light_models()
                from .catalog import VARIANTS
                window.translation.setCurrentIndex(window.translation.findData(VARIANTS[key].family))
                window.quant.setCurrentIndex(window.quant.findData(key))
                window.fields['incoming_enabled'].setChecked(False); window.fields['outgoing_enabled'].setChecked(True)
                window.fields['mic_language'].setCurrentIndex(window.fields['mic_language'].findData('日本語'))
                window.fields['chat_language'].setCurrentIndex(window.fields['chat_language'].findData('中国語（簡体字）'))
                for key in ('chat_language_2','chat_language_3'): window.fields[key].setCurrentIndex(window.fields[key].findData(''))
                window.osc_box.setChecked(False); window.fields['allow_cpu_offload'].setChecked(False)
                window.selftest_results=[]; window._start(); state['phase']='loading'; state['deadline']=time.monotonic()+240
            elif state['phase']=='loading':
                if window.state=='idle': finish(False,'Load failed'); return
                if window.state=='running':
                    window._show_settings(1)
                    window.settings_dialog.grab().save(str(DATA_DIR/f"device-{state['index']}.png"))
                    window._show_conversation()
                    window._submit('outgoing',audio,rate,'',True); state['phase']='speech'
            elif state['phase']=='speech' and window.selftest_results:
                window._submit('outgoing',None,16000,'とりあえずフレンドのところ行ってくる。',True)
                state['phase']='text'
            elif state['phase']=='text' and len(window.selftest_results)>=2:
                if window.osc.pending: finish(False,'Unexpected OSC'); return
                report['runs'].append({'device':window.gpu.currentText(),'results':window.selftest_results[:],
                    'metrics':dict(window.measurements)})
                (DATA_DIR/f"engine-{state['index']}.log").write_text((DATA_DIR/'engine.log').read_text(encoding='utf-8',errors='replace'),encoding='utf-8')
                window._stop(); state['phase']='stopping'
            elif state['phase']=='stopping' and window.state=='idle':
                state['index']+=1
                if state['index']==len(state['cases']): finish(True); return
                state['phase']='next'
        except Exception:
            import traceback
            finish(False,traceback.format_exc())
    timer.timeout.connect(tick); timer.start(100)
