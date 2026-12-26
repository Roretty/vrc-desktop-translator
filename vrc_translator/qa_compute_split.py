"""Opt-in CPU/3050 split test using fixtures only. Never records or sends OSC."""
import json
import os
import sys
import time
import numpy as np
from scipy.io import wavfile
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from .catalog import VARIANTS
from .config import DATA_DIR


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-compute-split' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-compute-split directory required')
    path=sys.argv[sys.argv.index('--qa-audio-file')+1]
    rate,audio=wavfile.read(path)
    if audio.dtype.kind in 'iu': audio=audio.astype(np.float32)/max(abs(np.iinfo(audio.dtype).min),np.iinfo(audio.dtype).max)
    else: audio=audio.astype(np.float32)
    if audio.ndim>1: audio=audio.mean(axis=1)
    window._capture=lambda:None; window.selftest_results=[]
    report={'runs':[],'errors':[]}; stage={'phase':'init','index':0,'deadline':time.monotonic()+180}
    timer=QTimer(window); old_warning=QMessageBox.warning
    QMessageBox.warning=lambda *args:report['errors'].append(str(args[2]))

    def finish(success,error=''):
        timer.stop(); report.update(success=success,error=error,log=window.log.toPlainText())
        (DATA_DIR/'compute-split.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        QMessageBox.warning=old_warning; window.close()

    def tick():
        try:
            if time.monotonic()>stage['deadline']: finish(False,'timeout '+stage['phase']); return
            if report['errors']: finish(False,str(report['errors'])); return
            if stage['phase']=='init' and window.gpu.count() and not window.detecting:
                gpu=next(d for d in window.gpus if d.backend=='cuda' and '3050' in d.name)
                # No 5080 inference: split placement is proved using CPU + 3050.
                stage['cases']=[(gpu.uuid,gpu.uuid,'hy-mt2-1.8b-q8_0','base'),
                                (gpu.uuid,'cpu','hy-mt2-1.8b-q8_0','base'),
                                ('cpu',gpu.uuid,'hy-mt2-1.8b-q8_0','base'),
                                ('cpu','cpu','hy-mt2-1.8b-q8_0','base'),
                                (gpu.uuid,'cpu','hy-mt2-7b-q4_k_m','small')]
                stage['phase']='next'
            if stage['phase']=='next':
                translation,recognition,key,asr=stage['cases'][stage['index']]
                for box,choice in ((window.gpu,translation),(window.asr_gpu,recognition),(window.asr,asr)):
                    box.setCurrentIndex(box.findData(choice))
                window.translation.setCurrentIndex(window.translation.findData(VARIANTS[key].family))
                window.quant.setCurrentIndex(window.quant.findData(key))
                window.fields['incoming_enabled'].setChecked(False); window.fields['outgoing_enabled'].setChecked(True)
                for field,value in [('mic_language','日本語'),('chat_language','中国語（簡体字）'),('chat_language_2',''),('chat_language_3','')]:
                    box=window.fields[field]; box.setCurrentIndex(box.findData(value))
                window.osc_box.setChecked(False); window.subtitle_box.setChecked(False)
                window.fields['allow_cpu_offload'].setChecked(False)
                window.selftest_results=[]; window._start(); stage.update(phase='loading',deadline=time.monotonic()+180)
            elif stage['phase']=='loading':
                if window.state=='idle': finish(False,'Load failed'); return
                if window.state=='running':
                    translation,recognition,_,_=stage['cases'][stage['index']]
                    assert window.measurements['asr_device_uuid']==recognition
                    assert window.measurements['compute_backend']==('cpu' if translation=='cpu' else 'cuda')
                    window._submit('outgoing',audio,rate,'',True); stage['phase']='speech'
            elif stage['phase']=='speech' and window.selftest_results:
                window._submit('outgoing',None,16000,'今日は重いね。別のインスタンスへ移ろう。',True)
                stage['phase']='text'
            elif stage['phase']=='text' and len(window.selftest_results)>=2:
                assert not window.osc.pending
                translation,recognition,_,_=stage['cases'][stage['index']]
                if translation!='cpu': assert window.measurements['cpu_layers']==0
                report['runs'].append({'translation_uuid':translation,'asr_uuid':recognition,
                    'results':window.selftest_results[:],'metrics':dict(window.measurements)})
                window._show_settings(3); window.grab().save(str(DATA_DIR/f"metrics-{stage['index']}.png"))
                window._show_conversation(); window._stop(); stage['phase']='stopping'
            elif stage['phase']=='stopping' and window.state=='idle':
                stage['index']+=1
                if stage['index']==len(stage['cases']): finish(True); return
                stage['phase']='next'
        except Exception:
            import traceback
            finish(False,traceback.format_exc())
    timer.timeout.connect(tick); timer.start(100)
