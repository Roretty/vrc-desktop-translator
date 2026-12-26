"""Release regression: real audio devices, but never retain/transcribe/send audio."""
import json
import os
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from .config import DATA_DIR
from .telemetry import gpu_snapshot


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-stability' not in str(DATA_DIR):
        raise RuntimeError('An isolated qa-stability directory is required.')
    from . import app as app_module
    real_pid = app_module.vrchat_pid
    app_module.vrchat_pid = lambda: None
    window.selftest_results = []
    report = {'checks': [], 'dialogs': []}
    state = {'phase':'init','round':0,'deadline':time.monotonic()+240}
    original_submit = window._submit
    def submit(direction,audio,rate,text,test_only):
        if audio is not None: return True  # discard all live speech before ASR
        return original_submit(direction,audio,rate,text,test_only)
    window._submit = submit
    original_warning = QMessageBox.warning
    QMessageBox.warning = lambda *args: report['dialogs'].append(str(args[2]))
    timer = QTimer(window)
    def phase(value): state['phase']=value; state['since']=time.monotonic()
    def setup():
        # Round 0: absent VRChat + unavailable ASR still permits text-only use.
        # Rounds 1/2: real microphone + playback device, simultaneously.
        window.mode.setCurrentIndex(window.mode.findData('process' if state['round']==0 else 'device'))
        window.fields['incoming_enabled'].setChecked(True)
        window.fields['outgoing_enabled'].setChecked(state['round']!=0)
        window.asr.setCurrentIndex(window.asr.findData('medium' if state['round']==0 else 'base'))
        window.osc_box.setChecked(False)
        window._start(); phase('loading')
    def finish(success,error=''):
        timer.stop()
        report.update(success=success,error=error,results=window.selftest_results,log=window.log.toPlainText())
        report['after_stop']=gpu_snapshot(window.config.gpu_uuid)
        (DATA_DIR/'stability.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        app_module.vrchat_pid=real_pid; QMessageBox.warning=original_warning
        window.close()
    def tick():
        try:
            if time.monotonic()>state['deadline']: finish(False,'timeout '+state['phase']); return
            if report['dialogs']: finish(False,str(report['dialogs'])); return
            current=state['phase']
            if current=='init' and window.gpu.count():
                report['before_gpu']=gpu_snapshot(window.gpu.currentData()); setup()
            elif current=='loading':
                if window.state=='running':
                    if state['round']==0 and (not window.standalone or window.captures):
                        finish(False,'Missing VRChat did not suspend only its capture'); return
                    phase('capture')
                elif window.state=='idle': finish(False,'Model load failed'); return
            elif current=='capture':
                if state['round']:
                    if len(window.captures)!=2: finish(False,'Expected two real audio helpers'); return
                    if time.monotonic()-state['since']<5: return
                    if not all(c.device_process and c.device_process.is_alive() for c in window.captures):
                        finish(False,'Audio helper exited'); return
                report['checks'].append({'round':state['round'],'model':dict(window.measurements),
                    'audio_helpers':[c.device_process.pid for c in window.captures if c.device_process],
                    'vrchat_absent':True})
                state['count']=len(window.selftest_results)
                window.compose_text.setText('こんにちは。別のワールドに行こう。'); window._send_text(); phase('translate')
            elif current=='translate' and len(window.selftest_results)>state['count']:
                if window.osc.pending: finish(False,'OSC was queued with sending off'); return
                window.grab().save(str(DATA_DIR/f"ui-{state['round']}.png"))
                if state['round']==1:
                    # Simulate one native input helper crash. GUI, the other input,
                    # AI and text translation must stay usable.
                    window.captures[0].device_process.terminate(); phase('audio_fault')
                else: window._stop(); phase('stopping')
            elif current=='audio_fault' and time.monotonic()-state['since']>2:
                if window.state!='running' or not window.captures[1].device_process.is_alive():
                    finish(False,'Audio crash killed GUI or other input'); return
                report['checks'].append({'audio_crash_isolated':True})
                state['count']=len(window.selftest_results)
                window.compose_text.setText('また遊ぼう。'); window._send_text(); phase('recovery')
            elif current=='recovery' and len(window.selftest_results)>state['count']:
                report['checks'].append({'text_after_audio_crash':True}); window._stop(); phase('stopping')
            elif current=='stopping' and window.state=='idle':
                state['round']+=1
                if state['round']==3: finish(True)
                else: setup()
        except Exception:
            import traceback
            finish(False,traceback.format_exc())
    timer.timeout.connect(tick); timer.start(100)
