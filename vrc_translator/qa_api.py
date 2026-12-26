"""Frozen end-to-end API/worker QA. No microphone, playback device or OSC."""
import json
import os
from pathlib import Path
import queue
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import http.client
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox,QApplication
from .config import DATA_DIR


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-api' not in str(DATA_DIR):
        raise RuntimeError('An explicit isolated qa-api directory is required')
    report={'checks':[]}; state={'phase':'init','deadline':time.monotonic()+180,'previous':time.monotonic(),'max_tick_gap':0}
    results=queue.Queue(); timer=QTimer(window)
    old_warning=QMessageBox.warning
    QMessageBox.warning=lambda *args: report.setdefault('dialogs',[]).append(str(args[2]))
    window._capture=lambda:None; window.selftest_results=[]
    key='qa-only-local-key'

    def request(path,body=None,auth=key):
        connection=http.client.HTTPConnection('127.0.0.1',state['port'],timeout=35)
        try:
            connection.request('GET' if body is None else 'POST',path,json.dumps(body).encode() if body is not None else None,
                               {'Content-Type':'application/json','Authorization':'Bearer '+auth})
            response=connection.getresponse(); data=response.read().decode()
            return response.status,data
        finally: connection.close()

    def clients():
        try:
            import psutil
            def llama_pids():
                return [p.pid for p in psutil.Process(state['worker_pid']).children(recursive=True) if p.name().lower()=='llama-server.exe']
            initial=llama_pids(); assert len(initial)==1,initial
            assert request('/health',auth='wrong')[0]==401
            status,data=request('/v1/models'); assert status==200 and 'hypixel-skyblock' in data
            examples={'Talk to George':'Georgeに話しかける','Summon Arachne':'Arachneを召喚する',
                'Mine 50 Mithril Ore':'ミスリル鉱石を50個採掘する','Heart of the Mountain':'山の心臓（HOTM）',
                'Breaking Power':'採掘力','Reach Checkpoint 3':'第3チェックポイントに到達する'}
            for source,expected in examples.items():
                status,data=request('/v1/translate',{'model':'hypixel-skyblock','text':source})
                assert status==200 and json.loads(data)['translation']==expected,(status,data)
            report['checks'].append('health-auth-model-list-and-six-hypixel-dictionary-examples')
            source='The village looks peaceful tonight.'
            payload={'model':'minecraft','messages':[{'role':'system','content':"Translate the user's message into Japanese (locale code 'ja_jp'). Reply with ONLY translated text."},
                {'role':'user','content':source}]}
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures=[pool.submit(request,'/v1/chat/completions',payload) for _ in range(4)]
                responses=[f.result() for f in futures]
            assert all(status==200 for status,data in responses),responses
            texts=[json.loads(data)['choices'][0]['message']['content'] for status,data in responses]
            assert texts[0] and len(set(texts))==1,texts
            report['model_translation']=texts[0]
            status,data=request('/v1/chat/completions',{**payload,'stream':True})
            assert status==200 and 'data: [DONE]' in data and 'chat.completion.chunk' in data
            report['checks'].append('real-model-openai-requests-concurrent-dedup-cache-and-buffered-sse')
            status,data=request('/v1/translate',{'model':'minecraft','text':'Hello brave friend.'})
            assert status==200 and json.loads(data)['translation']
            status,data=request('/v1/translate',{'model':'qwen3.5-9b','text':'Hello'})
            assert status==409
            # Force a short client deadline during a longer, otherwise valid job.
            long='Collect the ore and return to the village. '*18
            status,data=request('/v1/translate',{'model':'minecraft','text':long,'timeout':1})
            assert status in (200,502,504),(status,data)
            report['short_deadline_status']=status
            status,data=request('/v1/translate',{'model':'minecraft','text':'Have a pleasant evening.'})
            assert status==200,(status,data)
            report['checks'].append('unknown-model-rejected-and-next-request-recovers-after-short-deadline')
            final=llama_pids(); assert final==initial,(initial,final)
            report['llama_pids']=initial; report['worker_pid']=state['worker_pid']; report['checks'].append('one-shared-worker-and-one-llama-model-process')
            results.put(('clients_done',True))
        except Exception:
            import traceback
            results.put(('error',traceback.format_exc()))

    def finish(success,error=''):
        timer.stop(); QMessageBox.warning=old_warning
        report.update(success=success,error=error,max_ui_tick_gap=state['max_tick_gap'],vrc_results=window.selftest_results,
                      stats=window.api_page.server.service.snapshot() if window.api_page.server else state.get('stats'))
        (DATA_DIR/'api-qa.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        window.close()

    def tick():
        try:
            now=time.monotonic(); state['max_tick_gap']=max(state['max_tick_gap'],now-state['previous']); state['previous']=now
            if now>state['deadline']: finish(False,'Timeout: '+state['phase']); return
            if report.get('dialogs'): finish(False,str(report['dialogs'])); return
            while True:
                try: kind,value=results.get_nowait()
                except queue.Empty: break
                if kind=='error': finish(False,value); return
                if kind=='clients_done': state['phase']='voice-result'
                if kind=='restarted': state['restart_ok']=True
            phase=state['phase']
            if phase=='init' and not window.detecting and window.gpu.count():
                with socket.socket() as s: s.bind(('127.0.0.1',0)); state['port']=s.getsockname()[1]
                window.fields['incoming_enabled'].setChecked(False); window.fields['outgoing_enabled'].setChecked(False)
                window.osc_box.setChecked(False)
                page=window.api_page; page.fields['api_enabled'].setChecked(True); page.fields['api_port'].setValue(state['port'])
                page.fields['api_key'].setText(key); page.start_server(); state['phase']='loading'
            elif phase=='loading' and window.state=='running':
                assert window.api_only and not window.captures
                state['worker_pid']=window.worker.pid
                window._show_settings(4); QApplication.processEvents(); window.grab().save(str(DATA_DIR/'api-settings.png'))
                threading.Thread(target=clients,daemon=True).start(); state['phase']='clients'
                window._submit('outgoing',None,16000,'今日は別のワールドに行こう。',True)
            elif phase=='voice-result' and window.selftest_results:
                assert window.worker.pid==state['worker_pid']
                state['stats']=window.api_page.server.service.snapshot()
                assert state['stats']['cache_hits']>0
                report['checks'].append('vrc-text-job-shares-the-existing-api-model')
                window.api_page.stop_server(); state['phase']='stopping'
            elif phase=='stopping' and window.state=='idle' and not window.api_page.stopping:
                report['checks'].append('api-stop-releases-worker-and-socket')
                if '--qa-api-switch-model' in sys.argv:
                    from .catalog import VARIANTS
                    selected=sys.argv[sys.argv.index('--qa-api-switch-model')+1]
                    window.translation.setCurrentIndex(window.translation.findData(VARIANTS[selected].family))
                    window.quant.setCurrentIndex(window.quant.findData(selected)); state['switched_model']=selected
                window.api_page.start_server(); state['phase']='reloading'
            elif phase=='reloading' and window.state=='running':
                def retry():
                    try:
                        status,data=request('/v1/translate',{'model':'minecraft','text':'The village looks peaceful tonight.'})
                        assert status==200,(status,data)
                        if state.get('switched_model'):
                            value=json.loads(data)
                            assert not value['cached'],value
                            report['switched_model']=value['model']; report['switched_translation']=value['translation']
                            report['checks'].append('real-model-switch-does-not-reuse-old-model-cache')
                        results.put(('restarted',True))
                    except Exception as error: results.put(('error',str(error)))
                threading.Thread(target=retry,daemon=True).start(); state['phase']='restarted'
            elif phase=='restarted':
                # The result marker is handled separately to keep all Qt access on this thread.
                if state.get('restart_ok'): report['checks'].append('api-restart-and-translation'); finish(True)
        except Exception:
            import traceback
            finish(False,traceback.format_exc())
    timer.timeout.connect(tick); timer.start(50)
