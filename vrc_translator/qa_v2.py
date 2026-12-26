"""Opt-in release QA. Uses synthetic text and a random LOCAL test UDP port only."""
import json
import os
import socket
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from .catalog import VARIANTS
from .config import DATA_DIR
from .telemetry import gpu_snapshot

def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-v2' not in str(DATA_DIR):
        raise RuntimeError('QA requires an explicit isolated qa-v2 data directory.')
    socket_test=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    socket_test.bind(('127.0.0.1',0)); socket_test.setblocking(False)
    window._capture=lambda:None; window.selftest_results=[]
    report={'checks':[],'packets':[],'results':window.selftest_results}
    state={'phase':'init','round':0,'count':0,'deadline':time.monotonic()+300,'phase_time':time.monotonic()}
    cases=[('hy-mt2-1.8b-q8_0',320),('hy-mt2-7b-q4_k_m',2048),
           ('hy-mt2-7b-q4_k_m',320),('translategemma-4b-q8_0',320),('qwen3.5-9b-q3_k_m',320)]
    old_warning=QMessageBox.warning
    QMessageBox.warning=lambda *args:report['checks'].append({'unexpected_dialog':str(args[2])})
    timer=QTimer(window)
    def phase(name): state['phase']=name; state['phase_time']=time.monotonic()
    def setup(key,margin):
        window.translation.setCurrentIndex(window.translation.findData(VARIANTS[key].family))
        window.quant.setCurrentIndex(window.quant.findData(key))
        window.asr.setCurrentIndex(window.asr.findData('base'))
        window.fields['incoming_enabled'].setChecked(False); window.fields['outgoing_enabled'].setChecked(True)
        for key,value in [('chat_language','中国語（簡体字）'),('chat_language_2','英語'),('chat_language_3','中国語（繁体字）')]:
            field=window.fields[key]; field.setCurrentIndex(field.findData(value))
        window.fields['osc_port'].setValue(socket_test.getsockname()[1])
        window.fields['vram_margin_mb'].setValue(margin); window.osc_box.setChecked(True)
        window.fields['allow_cpu_offload'].setChecked(False)  # Make the memory refusal case independent of saved user preferences.
    def finish(success,error=''):
        timer.stop(); report.update(success=success,error=error,log=window.log.toPlainText())
        report['after_stop_gpu']=gpu_snapshot(window.config.gpu_uuid)
        (DATA_DIR/'qa-v2.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        QMessageBox.warning=old_warning; socket_test.close(); window.close()
    def tick():
        try:
            if time.monotonic()>state['deadline']: finish(False,'timeout: '+state['phase']); return
            while True:
                try: packet=socket_test.recv(8192)
                except BlockingIOError: break
                from pythonosc.osc_packet import OscPacket
                message=OscPacket(packet).messages[0].message
                report['packets'].append({'address':message.address,'params':message.params,'phase':state['phase']})
            current=state['phase']
            if current=='init' and window.gpu.count():
                report['before_gpu']=gpu_snapshot(window.gpu.currentData())
                setup(*cases[0]); window._start(); window._stop(); phase('cancel')
            elif current=='cancel' and window.state=='idle':
                report['checks'].append({'load_cancel':True}); window._start(); phase('load')
            elif current=='load':
                if state['round']==1 and window.state=='idle':
                    if 'VRAM' not in window.log.toPlainText(): finish(False,'Load refused without VRAM diagnostic'); return
                    report['checks'].append({'memory_rejected_gui_alive':True}); phase('next')
                elif window.state=='running':
                    if state['round']==1: finish(False,'Expected safe VRAM refusal'); return
                    report['checks'].append({'model':cases[state['round']][0],'load':dict(window.measurements)})
                    state['count']=len(window.selftest_results)
                    window.test_text.setText('今日は重いね。別のインスタンスに行こう。'); window._test_translation(); phase('test')
                elif window.state=='idle' and time.monotonic()-state['phase_time']>3:
                    finish(False,'Unexpected load failure'); return
            elif current=='test' and len(window.selftest_results)>state['count']:
                if any(p['phase']=='test' for p in report['packets']): finish(False,'Test input emitted OSC'); return
                for i in range(window.tabs.count()):
                    window._show_settings(i); QApplication.processEvents()
                    window.settings_dialog.grab().save(str(DATA_DIR/f"ui-{state['round']}-{i}.png"))
                window._show_conversation()
                state['count']=len(window.selftest_results)
                state['packets_before_send']=len(report['packets'])
                window.compose_text.setText('こんにちは。また遊ぼう！'); window._send_text(); phase('send')
            elif current=='send' and len(window.selftest_results)>state['count']:
                if window.osc.pending: return
                phase('drain')
            elif current=='drain' and time.monotonic()-state['phase_time']>.2:
                new_packets=report['packets'][state['packets_before_send']:]
                emitted=' '.join(str(p['params'][0]) for p in new_packets if p['address']=='/chatbox/input')
                if not all(label in emitted for label in ('ZH-CN:','EN:','ZH-TW:')):
                    finish(False,'Typed text did not emit all three languages'); return
                report['checks'].append({'typed_send':True,'model':cases[state['round']][0]})
                window._stop(); phase('stop')
            elif current=='stop' and window.state=='idle': phase('next')
            elif current=='next':
                state['round']+=1
                if state['round']>=len(cases): finish(True); return
                setup(*cases[state['round']]); window._start(); phase('load')
        except Exception:
            import traceback
            finish(False,traceback.format_exc())
    timer.timeout.connect(tick); timer.start(100)
