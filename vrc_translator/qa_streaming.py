"""Synthetic/referenced WAV streaming QA; no devices and no OSC output."""
import json
import os
import sys
import time
import numpy as np
from scipy.io import wavfile
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from .audio import Segmenter
from .config import DATA_DIR,AppConfig


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-streaming' not in str(DATA_DIR):
        raise RuntimeError('An isolated qa-streaming data directory is required.')
    path=sys.argv[sys.argv.index('--qa-streaming-audio')+1]
    rate,samples=wavfile.read(path)
    if samples.dtype.kind in 'iu': samples=samples.astype(np.float32)/max(abs(np.iinfo(samples.dtype).min),np.iinfo(samples.dtype).max)
    else: samples=samples.astype(np.float32)
    if samples.ndim>1: samples=samples.mean(axis=1)
    duration=24
    samples=np.tile(samples,int(np.ceil(duration*rate/len(samples))))[:duration*rate]
    window._capture=lambda:None; window.selftest_results=[]
    report={'chunks':[],'arrivals':[],'subtitle_checks':[],'activity_seen':[]}
    state={'phase':'init','deadline':time.monotonic()+120,'offset':0,'results':0}
    original_warning=QMessageBox.warning
    QMessageBox.warning=lambda *args:report.setdefault('dialogs',[]).append(str(args[2]))
    timer=QTimer(window)
    def emit(audio,sample_rate):
        accepted=window._submit('incoming',audio,sample_rate,'',True)
        report['chunks'].append({'at':time.monotonic()-state['start'],'seconds':len(audio)/sample_rate,'accepted':accepted})
    def candidate(audio,sample_rate,identity,final,voice_end):
        accepted=window._submit('incoming',audio,sample_rate,'',True,(identity,final,voice_end))
        report['chunks'].append({'at':time.monotonic()-state['start'],'seconds':len(audio)/sample_rate,
                                 'accepted':accepted,'segment':identity,'final':final})
    def finish(success,error=''):
        timer.stop(); report.update(success=success,error=error,results=window.selftest_results,log=window.log.toPlainText())
        report['subtitle_persisted']=AppConfig.load().subtitle_enabled
        (DATA_DIR/'streaming.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        QMessageBox.warning=original_warning; window.close()
    def tick():
        try:
            if time.monotonic()>state['deadline']: finish(False,'timeout '+state['phase']); return
            if report.get('dialogs'): finish(False,str(report['dialogs'])); return
            if state['phase']=='init' and window.gpu.count():
                window.fields['incoming_enabled'].setChecked(True); window.fields['outgoing_enabled'].setChecked(False)
                window.mode.setCurrentIndex(window.mode.findData('device'))
                window.fields['max_speech_s'].setValue(3)
                window.fields['incoming_language'].setCurrentIndex(window.fields['incoming_language'].findData(window.config.incoming_language))
                window.fields['subtitle_language'].setCurrentIndex(window.fields['subtitle_language'].findData(window.config.subtitle_language))
                window.osc_box.setChecked(False); window.subtitle_box.setChecked(False)
                window._start(); state['phase']='loading'
            elif state['phase']=='loading':
                if window.state=='running':
                    state['start']=time.monotonic(); state['phase']='stream'
                    report['sentence_boundaries']=window.config.sentence_boundaries
                    state['vad']=Segmenter(rate,window.config.incoming_vad_threshold,window.config.silence_ms,
                        window.config.max_speech_s,emit,on_candidate=candidate if window.config.sentence_boundaries else None)
                elif window.state=='idle': finish(False,'Load failed'); return
            elif state['phase'] in ('stream','drain'):
                activity=window.activity.text()
                if activity not in report['activity_seen']: report['activity_seen'].append(activity)
                if len(window.selftest_results)>state['results']:
                    count=len(window.selftest_results); visible=window.subtitle.isVisible()
                    report['arrivals'].append({'at':time.monotonic()-state['start'],'count':count})
                    report['subtitle_checks'].append({'count':count,'visible':visible,'enabled':window.subtitle_box.isChecked()})
                    if visible != window.subtitle_box.isChecked(): finish(False,'Subtitle visibility mismatch'); return
                    if count==1: window.subtitle_box.setChecked(True)
                    elif count==2:
                        window.subtitle_box.setChecked(False)
                        if window.subtitle.isVisible(): finish(False,'Off did not immediately hide subtitle'); return
                    state['results']=count
                if state['phase']=='stream':
                    start=state['offset']; end=min(len(samples),start+rate//10)
                    state['vad'].feed(samples[start:end]); state['offset']=end
                    window.capture_labels['incoming'].setText(f"相手 {state['vad'].frames/rate:.1f} / 3秒")
                    if end==len(samples):
                        state['vad'].feed(np.zeros(rate,dtype=np.float32)); state['phase']='drain'; state['drain']=time.monotonic()
                elif time.monotonic()-state['drain']>8:
                    if not report['arrivals'] or report['arrivals'][0]['at']>=duration:
                        finish(False,'No translation while speech continued'); return
                    if len(window.selftest_results)<3: finish(False,'Not enough incremental results'); return
                    if not all(x['seconds']<=3.001 and x['accepted'] for x in report['chunks']):
                        finish(False,'Chunk too long or queue full'); return
                    if window.osc.pending: finish(False,'Unexpected OSC'); return
                    window.grab().save(str(DATA_DIR/'streaming-ui.png'))
                    window._stop(); state['phase']='stopping'
            elif state['phase']=='stopping' and window.state=='idle':
                state['before_restart']=len(window.selftest_results)
                window._start(); state['phase']='reloading'
            elif state['phase']=='reloading' and window.state=='running':
                window._submit('incoming',None,16000,'Hello.',True); state['phase']='restart_result'
            elif state['phase']=='restart_result' and len(window.selftest_results)>state['before_restart']:
                report['restart_after_sentences']=True; window._stop(); state['phase']='restopping'
            elif state['phase']=='restopping' and window.state=='idle': finish(True)
        except Exception:
            import traceback
            finish(False,traceback.format_exc())
    timer.timeout.connect(tick); timer.start(100)
