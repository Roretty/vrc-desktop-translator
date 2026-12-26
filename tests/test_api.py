import copy
from concurrent.futures import Future,ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import queue
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch,Mock
from vrc_translator.api_protocol import parse
from vrc_translator.config import AppConfig
from vrc_translator.external_api import ApiServer,ExternalService
from vrc_translator.profiles import defaults,ProfileStore,translation_key
from vrc_translator.shared_queue import SharedQueue,ServiceError
from vrc_translator.text_policy import ProtectedText,translate_structure,skip
from vrc_translator.translation_cache import TranslationCache
from vrc_translator.backends import TranslationBackend
from vrc_translator.engine import worker_main
from vrc_translator.translation_server import LlamaTranslator,TranslationError
from test_translation import HY_TEMPLATE,QWEN_TEMPLATE


MODEL='hy-mt2-1.8b-q8_0'


def free_port():
    with socket.socket() as s: s.bind(('127.0.0.1',0)); return s.getsockname()[1]


class FakeBroker:
    def __init__(self,delay=.01):
        self.model=MODEL; self.calls=[]; self.delay=delay; self.pool=ThreadPoolExecutor(max_workers=1); self.futures=[]
    def snapshot(self): return dict(model=self.model,ready=self.model is not None,active=0,queued=0)
    def submit(self,payload,priority,deadline):
        future=Future(); self.calls.append((payload,priority)); self.futures.append(future)
        def work():
            time.sleep(self.delay)
            if not future.done(): future.set_result(payload['text'].replace('Hello','こんにちは').replace('Damage','ダメージ'))
        self.pool.submit(work); return future
    def close(self): self.pool.shutdown(wait=True)


class CacheTests(unittest.TestCase):
    def test_disk_lru_ttl_and_cross_process_clear_epoch(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'cache.sqlite3'; a=TranslationCache(path,max_mb=1); b=TranslationCache(path,max_mb=1)
            a.put('one','日本語'); self.assertEqual(b.get('one'),'日本語')
            b.clear(); self.assertIsNone(a.get('one'))
            a.put('expired','old',ttl=-1); self.assertIsNone(b.get('expired'))
            a.put('large1','a'*600000); a.put('large2','b'*600000)
            self.assertLessEqual(a.stats()['bytes'],1024*1024)
            self.assertLessEqual(a.memory_bytes,1024*1024)
            self.assertEqual(a.stats()['entries'],1)

    def test_key_separates_model_profile_prompt_dictionary_and_limits(self):
        with tempfile.TemporaryDirectory() as directory,patch('vrc_translator.profiles.model_identity',side_effect=lambda m:(m,)),patch('vrc_translator.config.DATA_DIR',Path(directory)):
            config=AppConfig(); profile=defaults()['general']
            key=translation_key('hello','英語','日本語',MODEL,profile,config)
            changed=copy.deepcopy(profile); changed['prompt']+=' different'
            self.assertNotEqual(key,translation_key('hello','英語','日本語',MODEL,changed,config))
            self.assertNotEqual(key,translation_key('hello','英語','日本語','another',profile,config))
            (Path(directory)/'glossary.txt').write_text('different glossary',encoding='utf-8')
            self.assertNotEqual(key,translation_key('hello','英語','日本語',MODEL,profile,config))


class StructureTests(unittest.TestCase):
    def test_numeric_templates_reuse_validated_translation_and_restore_current_values(self):
        cache={}; calls=[]
        def infer(text):
            calls.append(text); return text.replace('You received','受け取った').replace('Coins','コイン')
        def translate(text):
            return translate_structure(text,'英語','日本語',defaults()['minecraft'],infer,lookup=cache.get,remember=cache.__setitem__)
        self.assertEqual(translate('You received 25 Coins'),'受け取った 25 コイン')
        self.assertEqual(translate('You received 999 Coins'),'受け取った 999 コイン')
        self.assertEqual(len(calls),1)
        self.assertNotIn('999',next(iter(cache)))

    def test_compact_marker_collision_and_invalid_results_are_not_cached(self):
        p=ProtectedText('Literal VRCEXT0X and 50','英語','日本語',defaults()['minecraft'])
        self.assertNotEqual(p.prefix,'VRCEXT')
        self.assertEqual(p.restore(p.text),'Literal VRCEXT0X and 50')
        remember=Mock()
        with self.assertRaises(ValueError):
            translate_structure('Hello 50','英語','日本語',defaults()['minecraft'],lambda t:'broken',remember=remember)
        remember.assert_not_called()

    def test_dictionary_label_with_number_and_colon_does_not_use_gpu(self):
        self.assertEqual(translate_structure('Mining Speed: +160','英語','日本語',defaults()['hypixel-skyblock'],Mock(side_effect=AssertionError())), '採掘速度: +160')

    def test_hypixel_examples_skip_gpu_and_preserve_names(self):
        cases={'Talk to George':'Georgeに話しかける','Summon Arachne':'Arachneを召喚する',
               'Mine 50 Mithril Ore':'ミスリル鉱石を50個採掘する','Heart of the Mountain':'山の心臓（HOTM）',
               'Breaking Power':'採掘力','Reach Checkpoint 3':'第3チェックポイントに到達する'}
        infer=Mock(side_effect=AssertionError('Dictionary example should not use GPU'))
        for source,target in cases.items():
            self.assertEqual(translate_structure(source,'英語','日本語',defaults()['hypixel-skyblock'],infer),target)

    def test_format_placeholder_private_mod_markers_urls_newlines_and_json(self):
        profile=defaults()['minecraft']
        text='§aDamage 50 %1$s %player% {amount} \ue0000\ue001 https://example.invalid/a\r\n[[CGT_0]]Hello[[/CGT_0]]'
        output=translate_structure(text,'英語','日本語',profile,lambda t:t.replace('Damage','ダメージ').replace('Hello','こんにちは'))
        self.assertEqual(output,text.replace('Damage','ダメージ').replace('Hello','こんにちは'))
        raw=json.dumps({'text':'Hello','count':50,'color':'red','clickEvent':{'action':'run_command','value':'/warp hub'},'identifier':'minecraft:stone'})
        translated=json.loads(translate_structure(raw,'英語','日本語',profile,lambda t:t.replace('Hello','こんにちは')))
        self.assertEqual(translated['text'],'こんにちは'); self.assertEqual(translated['count'],50)
        self.assertEqual(translated['color'],'red'); self.assertEqual(translated['clickEvent']['value'],'/warp hub')
        self.assertEqual(translated['identifier'],'minecraft:stone')

    def test_corrupted_or_reordered_markers_fail_closed(self):
        p=ProtectedText('§aHello %s','英語','日本語',defaults()['minecraft'])
        with self.assertRaises(ValueError): p.restore('translation without markers')
        markers=list(p.mapping)
        with self.assertRaises(ValueError): p.restore(' '.join(reversed(markers)))

    def test_numeric_and_commands_bypass_inference_and_bilingual_terms(self):
        for text in ('50 / 100','§612,345','/warp hub','Run /warp hub now','https://example.invalid/a'):
            self.assertTrue(skip(text))
        p=defaults()['hypixel-skyblock']; p['bilingual']=True
        self.assertEqual(translate_structure('Breaking Power','英語','日本語',p,Mock()),'採掘力 [Breaking Power]')
        # The JA dictionary must not leak Japanese into an EN->ZH request.
        p['dictionary']=[{'source':'Ore','target':'鉱石'}]
        protected=ProtectedText('Ore','英語','中国語（簡体字）',p)
        self.assertEqual(protected.text,'Ore')


class ProtocolTests(unittest.TestCase):
    def test_real_alltranslator_and_chatglot_request_shapes(self):
        cfg=AppConfig(api_profile='minecraft')
        all_body={'model':'minecraft','temperature':0,'messages':[
            {'role':'system','content':"You are a translation engine. Translate the user's message into Japanese (locale code 'ja_jp'). Reply with ONLY the translated text."},
            {'role':'user','content':'Damage %s'}]}
        result=parse(all_body,defaults(),cfg,MODEL,True)
        self.assertEqual((result['text'],result['target']),('Damage %s','日本語'))
        chat_body={'model':'minecraft','messages':[{'role':'system','content':'You are a translation engine for Minecraft chat messages.'},
            {'role':'user','content':'Translate the following Minecraft chat message into Japanese. Preserve player names, commands, URLs, placeholders, and formatting markers when possible. Return only translated text without explanations. Source language hint: en.\n\nMessage:\n[[CGT_0]]Hello[[/CGT_0]]'}]}
        result=parse(chat_body,defaults(),cfg,MODEL,True)
        self.assertEqual(result['text'],'[[CGT_0]]Hello[[/CGT_0]]'); self.assertEqual(result['source'],'英語')

    def test_bad_models_language_roles_privilege_and_non_text_are_rejected(self):
        for body in ({'text':'hello','model':'missing'},{'text':'x','priority':0},{'text':'x','source':'bogus'},
                     {'text':'x','stream':'false'},{'text':'\ud800'}):
            with self.assertRaises(ServiceError): parse(body,defaults(),AppConfig(),MODEL)
        with self.assertRaises(ServiceError): parse({'messages':[{'role':'user','content':[{'type':'image_url','image_url':{'url':'http://invalid'}}]}]},defaults(),AppConfig(),MODEL,True)
        profile=defaults(); profile['general']['model']='qwen3.5-9b'
        with self.assertRaises(ServiceError) as error: parse({'text':'Hi'},profile,AppConfig(),MODEL)
        self.assertEqual(error.exception.status,409)

    def test_profile_storage_validation_and_model_specific_prompts(self):
        p=defaults()['minecraft']; p['prompt']='Minecraft domain, never use VRChat context.'
        with tempfile.TemporaryDirectory() as d:
            store=ProfileStore(Path(d)/'profiles.json'); store.save(p); self.assertEqual(store.load()['minecraft'],p)
        hy=TranslationBackend('hy-mt2-7b',{'tokenizer.chat_template':HY_TEMPLATE}).prepare('Hello','英語','日本語',True,p)['prompt']
        self.assertIn('Additional context:',hy); self.assertNotIn('<|im_start|>system',hy)
        qw=TranslationBackend('qwen3.5-9b',{'tokenizer.chat_template':QWEN_TEMPLATE}).prepare('Hello','英語','日本語',True,p)['prompt']
        self.assertIn('<|im_start|>system',qw); self.assertIn('<think>\n\n</think>',qw)
        p=defaults()['hypixel-skyblock']
        for family,template in [('hy-mt2-1.8b',HY_TEMPLATE),('qwen3.5-9b',QWEN_TEMPLATE)]:
            prompt=TranslationBackend(family,{'tokenizer.chat_template':template}).prepare('Mithril Ore','英語','中国語（簡体字）',True,p)['prompt']
            self.assertNotIn('ミスリル',prompt)

    def test_external_profiles_use_real_installed_gguf_templates_for_all_families(self):
        from vrc_translator.models import ready,model_path
        from vrc_translator.gguf_meta import read_metadata
        from vrc_translator.catalog import VARIANTS
        checked=0
        for key in (MODEL,'hy-mt2-7b-q4_k_m','translategemma-4b-q8_0','qwen3.5-9b-q3_k_m'):
            if not ready(key): continue
            backend=TranslationBackend(VARIANTS[key].family,read_metadata(model_path(key)))
            prompt=backend.prepare('Hello friend.','英語','日本語',True,defaults()['minecraft'])['prompt']
            self.assertIn('Hello friend.',prompt); self.assertIn('Minecraft',prompt); self.assertNotIn('casual VRChat',prompt)
            if key.startswith('translategemma'): self.assertIn('source',prompt.lower())
            checked+=1
        if not checked: self.skipTest('No actual model files available')


class QueueTests(unittest.TestCase):
    def test_all_five_priority_levels_preserve_one_non_preemptive_slot(self):
        broker=SharedQueue(); jobs=queue.Queue(1); controls=queue.Queue(); broker.attach(jobs,controls); broker.set_ready(MODEL)
        try:
            first=broker.submit({'kind':'api','name':'active'},4,time.monotonic()+5); active=jobs.get(timeout=1)
            futures=[]
            for priority in (4,3,2,1,0): futures.append(broker.submit({'kind':'x','priority':priority},priority,time.monotonic()+5))
            with self.assertRaises(queue.Empty): jobs.get(timeout=.05)
            broker.complete(active['id'],'done'); self.assertEqual(first.result(1),'done')
            order=[]
            for _ in range(5):
                item=jobs.get(timeout=1); order.append(item['priority']); broker.complete(item['id'])
            self.assertEqual(order,[0,1,2,3,4])
        finally: broker.close()

    def test_worker_api_envelopes_errors_and_vrc_ack_do_not_break_next_job(self):
        stop=threading.Event(); events=queue.Queue()
        class Jobs(queue.Queue):
            def get(self,*args,**kwargs):
                if self.empty(): stop.set(); raise queue.Empty
                return super().get(*args,**kwargs)
        jobs=Jobs(); common={'kind':'api','text':'Hello','source':'英語','target':'日本語',
                            'profile':defaults()['minecraft'],'deadline':time.monotonic()+5,'model':MODEL}
        jobs.put({**common,'id':'wrong','model':'qwen3.5-9b'})
        jobs.put({**common,'id':'expired','deadline':time.monotonic()-1})
        jobs.put({**common,'id':'valid'})
        jobs.put({'kind':'vrc','id':'vrc','deadline':time.monotonic()+5,'item':('outgoing',None,16000,'テスト',time.monotonic(),True)})
        engine=Mock(); engine.translator.info={'model_key':MODEL}; engine.translate.return_value='訳文'
        with patch('vrc_translator.engine.LocalEngine',return_value=engine),patch('vrc_translator.processes.kill_children_on_exit'):
            worker_main(asdict(AppConfig()),jobs,events,stop)
        done={value['id']:value for kind,value in list(events.queue) if kind=='job_done'}
        self.assertEqual(done['wrong']['error']['status'],409); self.assertEqual(done['expired']['error']['status'],504)
        self.assertEqual(done['valid']['result'],'訳文'); self.assertIn('vrc',done)

    def test_stream_socket_cancel_interrupts_blocked_read_and_next_request_works(self):
        started=threading.Event(); release=threading.Event(); calls=[]
        class ServerHandler(BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*args): pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                if self.path=='/tokenize':
                    body=b'{"tokens":[1]}'
                    self.send_response(200); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body); return
                calls.append(True); self.send_response(200); self.send_header('Connection','close'); self.end_headers()
                if len(calls)==1:
                    self.wfile.write(b'data: {"content":"partial"}\n\n'); self.wfile.flush(); started.set(); release.wait(2)
                else:
                    self.wfile.write(('data: '+json.dumps({'content':'訳文','stop':True,'timings':{}})+'\n\n').encode()); self.wfile.flush()
                self.close_connection=True
        http=ThreadingHTTPServer(('127.0.0.1',0),ServerHandler); http.daemon_threads=True
        thread=threading.Thread(target=http.serve_forever,daemon=True); thread.start()
        translator=LlamaTranslator(AppConfig(),lambda _:None,threading.Event(),lambda _:None)
        translator.port=http.server_port; translator.server=Mock(); translator.server.poll.return_value=None
        translator.info={'context':1536}; translator.backend=Mock(); translator.backend.prepare.return_value={'prompt':'hello'}
        translator.backend.finish.side_effect=lambda t:t
        cancelled=threading.Event(); translator.request_cancelled=cancelled.is_set
        try:
            with tempfile.TemporaryDirectory() as d,patch('vrc_translator.translation_server.DATA_DIR',Path(d)),ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(translator.translate,'hello','英語','日本語')
                self.assertTrue(started.wait(2)); cancelled.set()
                # The actual worker control loop retries every 50 ms, covering
                # cancellation concurrent with socket creation/detachment.
                deadline=time.monotonic()+1
                while not future.done() and time.monotonic()<deadline:
                    translator.abort_request(); time.sleep(.02)
                self.assertTrue(future.done(),'Cancellation must wake the reader within one second')
                with self.assertRaises(TranslationError): future.result()
                release.set(); translator.request_cancelled=lambda:False
                self.assertEqual(translator.translate('next','英語','日本語'),'訳文')
        finally: release.set(); http.shutdown(); http.server_close(); thread.join(2)

    def test_cancel_timeout_stop_and_model_switch_clear_waiters(self):
        broker=SharedQueue(); jobs=queue.Queue(1); control=queue.Queue(); broker.attach(jobs,control); broker.set_ready(MODEL)
        try:
            current=broker.submit({'kind':'api'},3,time.monotonic()+.15); item=jobs.get(timeout=1)
            with self.assertRaises(ServiceError) as error: current.result(1)
            self.assertEqual(error.exception.status,504); self.assertEqual(control.get(timeout=1),('cancel',item['id']))
            broker.complete(item['id']); pending=broker.submit({'kind':'api'},3,time.monotonic()+5)
            broker.detach()
            with self.assertRaises(ServiceError): pending.result(1)
            broker.attach(jobs,control); broker.set_ready('qwen3.5-9b-q3_k_m')
            self.assertEqual(broker.snapshot()['model'],'qwen3.5-9b-q3_k_m')
        finally: broker.close()


class ServiceTests(unittest.TestCase):
    def test_number_variant_unit_cache_avoids_second_gpu_job_and_respects_clear(self):
        service=ExternalService(AppConfig(),self.broker,self.root)
        try:
            first=service.request({'text':'Hello 50'});self.assertEqual(first.future.result(2)['text'],'こんにちは 50');first.release()
            second=service.request({'text':'Hello 700'});self.assertEqual(second.future.result(2)['text'],'こんにちは 700');second.release()
            self.assertEqual(len(self.broker.calls),1);self.assertEqual(service.snapshot()['unit_cache_hits'],1)
            service.cache.clear()
            third=service.request({'text':'Hello 900'});self.assertEqual(third.future.result(2)['text'],'こんにちは 900');third.release()
            self.assertEqual(len(self.broker.calls),2)
        finally: service.close()

    def setUp(self):
        self.directory=tempfile.TemporaryDirectory(); self.root=Path(self.directory.name)
        self.patches=[patch('vrc_translator.config.DATA_DIR',self.root),patch('vrc_translator.profiles.model_identity',side_effect=lambda m:(m,))]
        for p in self.patches: p.start()
        self.broker=FakeBroker(.04)
    def tearDown(self):
        self.broker.close()
        for p in reversed(self.patches): p.stop()
        self.directory.cleanup()

    def test_dedup_cache_clear_and_model_namespaces(self):
        service=ExternalService(AppConfig(),self.broker,self.root)
        try:
            a=service.request({'text':'Hello'}); b=service.request({'text':'Hello'})
            self.assertEqual(a.future.result(2)['text'],'こんにちは'); self.assertEqual(b.future.result(2)['text'],'こんにちは')
            a.release(); b.release(); self.assertEqual(len(self.broker.calls),1)
            c=service.request({'text':'Hello'}); self.assertTrue(c.future.result(1)['cached']); c.release()
            service.cache.clear(); d=service.request({'text':'Hello'}); d.future.result(2); d.release()
            self.assertEqual(len(self.broker.calls),2)
            self.broker.model='qwen3.5-9b-q3_k_m'; e=service.request({'text':'Hello'}); e.future.result(2); e.release()
            self.assertEqual(len(self.broker.calls),3)
        finally: service.close()

    def test_external_chat_overtakes_remaining_bulk_lines_and_admission_is_bounded(self):
        self.broker.delay=.15; config=AppConfig(api_concurrency=1,api_queue_size=8)
        service=ExternalService(config,self.broker,self.root)
        try:
            bulk=service.request({'text':'Hello one\nHello two\nHello three','priority':3})
            end=time.monotonic()+1
            while not self.broker.calls and time.monotonic()<end: time.sleep(.005)
            chat=service.request({'text':'Hello chat','priority':2})
            chat.future.result(3); bulk.future.result(3); chat.release(); bulk.release()
            self.assertEqual([call[0]['text'] for call in self.broker.calls[:2]],['Hello one','Hello chat'])
            tickets=[service.request({'text':'Waiting message '+chr(65+i)}) for i in range(8)]
            with self.assertRaises(ServiceError) as error: service.request({'text':'Ninth pending message'})
            self.assertEqual(error.exception.status,429)
            for ticket in tickets: ticket.release()
        finally: service.close()

    def test_last_waiter_disconnect_cancels_active_job_but_duplicate_waiter_survives(self):
        self.broker.delay=.2; service=ExternalService(AppConfig(),self.broker,self.root)
        try:
            a=service.request({'text':'Hello'}); b=service.request({'text':'Hello'}); a.release()
            self.assertEqual(b.future.result(2)['text'],'こんにちは'); b.release()
            c=service.request({'text':'Another sentence'})
            deadline=time.monotonic()+1
            while len(self.broker.futures)<2 and time.monotonic()<deadline: time.sleep(.01)
            c.release()
            with self.assertRaises(ServiceError): c.future.result(2)
            self.assertTrue(self.broker.futures[-1].cancelled())
        finally: service.close()

    def test_api_server_auth_openai_translate_models_sse_limits_and_restart(self):
        config=AppConfig(api_port=free_port(),api_key='test-local-secret',api_max_chars=128)
        server=ApiServer(config,self.broker,self.root)
        def request(method,path,body=None,key='test-local-secret',headers=None):
            connection=http.client.HTTPConnection('127.0.0.1',server.port,timeout=3)
            try:
                hs={'Content-Type':'application/json','Authorization':'Bearer '+key,**(headers or {})}
                connection.request(method,path,json.dumps(body).encode() if body is not None else None,hs)
                response=connection.getresponse(); return response.status,response.read().decode()
            finally: connection.close()
        try:
            self.assertEqual(request('GET','/health',key='wrong')[0],401)
            self.assertEqual(request('GET','/health')[0],200)
            status,body=request('GET','/v1/models'); self.assertEqual(status,200); self.assertIn('hypixel-skyblock',body); self.assertNotIn(config.api_key,body)
            status,body=request('POST','/v1/translate',{'model':'hypixel-skyblock','text':'Talk to George'})
            self.assertEqual(status,200); self.assertEqual(json.loads(body)['translation'],'Georgeに話しかける')
            payload={'model':'general','messages':[{'role':'user','content':'Hello'}]}
            status,body=request('POST','/v1/chat/completions',payload)
            self.assertEqual(status,200); self.assertEqual(json.loads(body)['choices'][0]['message']['content'],'こんにちは')
            status,body=request('POST','/v1/chat/completions',{**payload,'stream':True})
            self.assertEqual(status,200); self.assertIn('data: [DONE]',body); self.assertIn('chat.completion.chunk',body)
            self.assertEqual(request('POST','/v1/translate',{'text':'x'*129})[0],413)
            self.assertEqual(request('GET','/health',headers={'Origin':'https://invalid.example'})[0],403)
            self.assertEqual(request('GET','/health',headers={'Host':'rebind.invalid'})[0],403)
            self.assertEqual(request('POST','/v1/translate',{'text':'hello','model':'not-loaded'})[0],409)
        finally: server.close()
        second=ApiServer(config,self.broker,self.root); second.close()

    def test_lan_requires_explicit_opt_in_and_auth(self):
        for config in (AppConfig(api_host='0.0.0.0'),AppConfig(api_host='0.0.0.0',api_allow_lan=True)):
            with self.assertRaises(ValueError): config.validate()
        AppConfig(api_host='0.0.0.0',api_allow_lan=True,api_key='safe-key').validate()

