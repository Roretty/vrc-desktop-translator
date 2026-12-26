"""Bounded loopback translation facade. No GPU/model is created in this module."""
from concurrent.futures import Future,ThreadPoolExecutor,TimeoutError,CancelledError
from dataclasses import dataclass,field
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import hmac
import ipaddress
import json
import select
import socket
import sqlite3
import threading
import time
import uuid
from .api_protocol import parse
from .catalog import VARIANTS
from .profiles import ProfileStore,translation_key
from .shared_queue import ServiceError,PriorityGate
from .text_policy import translate_structure
from .translation_cache import TranslationCache


@dataclass
class Entry:
    future:Future=field(default_factory=Future)
    cancel:threading.Event=field(default_factory=threading.Event)
    waiters:int=0
    current:object=None
    deadline:float=0
    priority:int=3


class Ticket:
    def __init__(self,future,deadline,release=lambda:None): self.future=future; self.deadline=deadline; self._release=release
    def release(self):
        release,self._release=self._release,lambda:None; release()


class ExternalService:
    def __init__(self,config,broker,data_dir):
        self.config=config; self.broker=broker; self.data_dir=data_dir
        self.profiles=ProfileStore(data_dir/'profiles.json'); self.lock=threading.RLock(); self.entries={}; self.closed=False
        self.pool=ThreadPoolExecutor(max_workers=config.api_concurrency+8,thread_name_prefix='api-prepare')
        self.gate=PriorityGate(config.api_concurrency)
        self.total=0; self.hits=0; self.unit_hits=0; self.completed=0; self.errors=0; self.elapsed=0; self.deduplicated=0; self.last_error=''
        try: self.cache=TranslationCache(data_dir/'translation-cache.sqlite3',config.api_cache_mb,config.api_cache_ttl)
        except (OSError,sqlite3.Error): self.cache=None; self.last_error='キャッシュを開けません。保存先を確認してください。'

    def snapshot(self):
        with self.lock:
            return {**self.broker.snapshot(),'requests':len(self.entries),'total':self.total,'completed':self.completed,
                    'cache_hits':self.hits,'cache_hit_rate':self.hits/self.total if self.total else 0,
                    'average_seconds':self.elapsed/self.completed if self.completed else 0,
                    'unit_cache_hits':self.unit_hits,'deduplicated':self.deduplicated,'errors':self.errors,'last_error':self.last_error}

    def models(self):
        active=self.broker.snapshot()['model']
        profiles=self.profiles.load()
        keys=[*profiles]+([active,VARIANTS[active].family] if active else [self.config.translation_model])
        return {'object':'list','data':[{'id':key,'object':'model','created':0,'owned_by':'local',
                    'loaded_model':active,'profile':key if key in profiles else self.config.api_profile} for key in dict.fromkeys(keys)]}

    def request(self,body,chat=False):
        spec=parse(body,self.profiles.load(),self.config,self.broker.snapshot()['model'],chat)
        deadline=time.monotonic()+spec['timeout']; key=translation_key(spec['text'],spec['source'],spec['target'],spec['model'],spec['profile'],self.config)
        with self.lock:
            if self.closed: raise ServiceError('APIは停止中です。')
            self.total+=1
            if self.config.api_cache_enabled and spec['profile']['cache_enabled'] and self.cache:
                try: cached=self.cache.get(key)
                except sqlite3.Error: cached=None; self.last_error='キャッシュの読込に失敗しました。'
                if cached is not None:
                    self.hits+=1; future=Future(); future.set_result({'text':cached,'model':spec['model'],'profile':spec['profile']['id'],'cached':True})
                    return Ticket(future,deadline)
            entry=self.entries.get(key)
            if entry is None:
                if sum(not e.future.done() for e in self.entries.values())>=self.config.api_queue_size: raise ServiceError('外部リクエストが一杯です。',429,'queue_full')
                entry=Entry(deadline=time.monotonic()+self.config.api_timeout,priority=spec['priority']); self.entries[key]=entry
                entry.waiters=1; self.pool.submit(self._execute,key,spec,entry)
            else:
                entry.waiters+=1; self.deduplicated+=1
                if spec['priority']<entry.priority:
                    entry.priority=spec['priority']
                    if entry.current: self.broker.promote(entry.current,entry.priority)
            def release():
                with self.lock:
                    entry.waiters-=1
                    if entry.waiters==0 and not entry.future.done():
                        entry.cancel.set()
                        if entry.current: entry.current.cancel()
            return Ticket(entry.future,deadline,release)

    def _execute(self,key,spec,entry):
        started=time.monotonic()
        unit_keys={}
        cache_enabled=bool(self.config.api_cache_enabled and spec['profile']['cache_enabled'] and self.cache)
        def unit_key(text):
            if text not in unit_keys:
                policy={**spec['profile'],'cache_stage':'validated-masked-unit-v1'}
                unit_keys[text]=translation_key(text,spec['source'],spec['target'],spec['model'],policy,self.config)
            return unit_keys[text]
        def lookup(text):
            if not cache_enabled: return None
            try: result=self.cache.get(unit_key(text))
            except sqlite3.Error: return None
            if result is not None:
                with self.lock: self.unit_hits+=1
            return result
        def remember(text,result):
            if cache_enabled:
                try: self.cache.put(unit_key(text),result,spec['profile']['cache_ttl'])
                except sqlite3.Error: self.last_error='キャッシュの保存に失敗しました。'
        def check():
            if self.closed or entry.cancel.is_set(): raise ServiceError('リクエストはキャンセルされました。',499,'cancelled')
            if time.monotonic()>=entry.deadline: raise ServiceError('翻訳がタイムアウトしました。',504,'timeout')
            if self.broker.snapshot()['model']!=spec['model']: raise ServiceError('モデルの切り替え中です。',503,'model_changed')
        def infer(text):
            with self.gate.slot(lambda:entry.priority,check): return infer_unit(text)
        def infer_unit(text):
            check()
            future=self.broker.submit({'kind':'api','text':text,'source':spec['source'],'target':spec['target'],
                'profile':spec['profile'],'model':spec['model']},entry.priority,entry.deadline)
            with self.lock:
                entry.current=future
                if entry.cancel.is_set(): future.cancel()
            try:
                while True:
                    check()
                    try: return future.result(timeout=.1)
                    except TimeoutError: continue
            finally:
                if not future.done(): future.cancel()
                with self.lock: entry.current=None
        try:
            check()
            translated=translate_structure(spec['text'],spec['source'],spec['target'],spec['profile'],infer,check,lookup,remember)
            check()
            if self.config.api_cache_enabled and spec['profile']['cache_enabled'] and self.cache:
                try: self.cache.put(key,translated,spec['profile']['cache_ttl'])
                except sqlite3.Error: self.last_error='キャッシュの保存に失敗しました。'
            if self.config.api_log_text:
                path=self.data_dir/'api-translations.jsonl'
                with self.lock:
                    if path.exists() and path.stat().st_size>2_000_000: path.replace(path.with_suffix('.previous.jsonl'))
                    with path.open('a',encoding='utf-8') as f:
                        f.write(json.dumps({'profile':spec['profile']['id'],'source':spec['text'],'translation':translated},ensure_ascii=False)+'\n')
            with self.lock: self.completed+=1; self.elapsed+=time.monotonic()-started
            if not entry.future.done(): entry.future.set_result({'text':translated,'model':spec['model'],'profile':spec['profile']['id'],'cached':False})
        except Exception as error:
            safe=error if isinstance(error,ServiceError) else ServiceError('翻訳に失敗しました。入力の保護文字・モデルの状態を確認してください。',502,'translation_failed')
            with self.lock: self.errors+=1; self.last_error=str(safe)
            if not entry.future.done(): entry.future.set_exception(safe)
        finally:
            with self.lock: self.entries.pop(key,None)

    def close(self):
        with self.lock:
            self.closed=True
            for entry in self.entries.values():
                entry.cancel.set()
                if entry.current: entry.current.cancel()
                if not entry.future.done(): entry.future.set_exception(ServiceError('APIを停止しました。'))
        self.pool.shutdown(wait=False,cancel_futures=True)


class LimitedServer(ThreadingHTTPServer):
    daemon_threads=True; block_on_close=False; allow_reuse_address=False
    def __init__(self,address,handler,service):
        self.service=service; self.slots=threading.BoundedSemaphore(min(64,service.config.api_concurrency+8))
        super().__init__(address,handler)
    def process_request(self,request,address):
        if not self.slots.acquire(False):
            try: request.sendall(b'HTTP/1.1 429 Too Many Requests\r\nContent-Length: 0\r\nConnection: close\r\nRetry-After: 1\r\n\r\n')
            except OSError: pass
            self.shutdown_request(request); return
        try: super().process_request(request,address)
        except Exception: self.slots.release(); raise
    def process_request_thread(self,request,address):
        try: super().process_request_thread(request,address)
        finally: self.slots.release()
    def handle_error(self,*args): pass  # Do not print bodies, keys or socket details.


class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'; server_version='LocalTranslator'; sys_version=''
    def setup(self):
        self.request.settimeout(5); super().setup()
    def log_message(self,*args): pass
    def _json(self,status,value):
        data=json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf-8')
        self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(data))); self.send_header('Connection','close')
        self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff')
        if status==429: self.send_header('Retry-After','1')
        self.end_headers(); self.wfile.write(data); self.close_connection=True
    def _guard(self):
        config=self.server.service.config
        if self.headers.get('Origin'): raise ServiceError('ブラウザーからのクロスオリジン要求は許可しません。',403,'origin_forbidden')
        host=self.headers.get('Host','').lower()
        valid={f'{config.api_host}:{self.server.server_port}',f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
        # A wildcard LAN bind accepts the destination's literal local address,
        # but not an arbitrary DNS Host (DNS rebinding).
        try: literal=ipaddress.ip_address(host.rsplit(':',1)[0])
        except ValueError: literal=None
        if host not in valid and not (config.api_allow_lan and literal and not literal.is_global):
            raise ServiceError('Hostヘッダーが不正です。',403,'invalid_host')
        if config.api_key and not hmac.compare_digest(self.headers.get('Authorization','').encode('utf-8'), ('Bearer '+config.api_key).encode('utf-8')):
            raise ServiceError('APIキーが一致しません。',401,'unauthorized')
    def _route(self,post=False):
        ticket=None; streaming=False
        try:
            self._guard(); service=self.server.service
            if not post:
                if self.path in ('/health','/v1/health'):
                    self._json(200,{'status':'ok','engine':service.snapshot()}); return
                if self.path=='/v1/models': self._json(200,service.models()); return
                raise ServiceError('エンドポイントがありません。',404,'not_found')
            if self.path not in ('/v1/chat/completions','/v1/translate'): raise ServiceError('エンドポイントがありません。',404,'not_found')
            if self.headers.get('Transfer-Encoding'): raise ServiceError('chunkedリクエストは使用できません。',400,'unsupported_encoding')
            if self.headers.get_content_type()!='application/json': raise ServiceError('Content-Typeはapplication/jsonです。',415,'invalid_content_type')
            try: length=int(self.headers.get('Content-Length','-1'))
            except ValueError: length=-1
            if not 0<=length<=service.config.api_max_bytes: raise ServiceError('リクエストサイズが上限を超えています。',413,'body_too_large')
            data=self.rfile.read(length)
            if len(data)!=length: raise ServiceError('リクエストが途中で切れました。',400,'invalid_body')
            try: body=json.loads(data.decode('utf-8'))
            except (ValueError,UnicodeError,RecursionError): raise ServiceError('JSONが不正です。',400,'invalid_json')
            chat=self.path.endswith('chat/completions'); ticket=service.request(body,chat)
            streaming=bool(body.get('stream',False)) and chat
            identity='chatcmpl-'+uuid.uuid4().hex; created=int(time.time())
            if streaming:
                self.send_response(200); self.send_header('Content-Type','text/event-stream; charset=utf-8')
                self.send_header('Cache-Control','no-cache'); self.send_header('Connection','close'); self.end_headers()
            ping=time.monotonic()
            while True:
                if time.monotonic()>=ticket.deadline: raise ServiceError('翻訳がタイムアウトしました。',504,'timeout')
                try: result=ticket.future.result(timeout=.1); break
                except TimeoutError:
                    if streaming and time.monotonic()-ping>=.5:
                        self.wfile.write(b': waiting\n\n'); self.wfile.flush(); ping=time.monotonic()
                    elif not streaming and select.select([self.connection],[],[],0)[0]:
                        if not self.connection.recv(1,socket.MSG_PEEK): raise ConnectionResetError()
            if not chat: self._json(200,{'translation':result['text'],**{k:v for k,v in result.items() if k!='text'}}); return
            if not streaming:
                self._json(200,{'id':identity,'object':'chat.completion','created':created,'model':result['model'],
                    'choices':[{'index':0,'message':{'role':'assistant','content':result['text']},'finish_reason':'stop'}]}); return
            # Buffered SSE is intentional: validate all placeholders/JSON first.
            self._sse({'id':identity,'object':'chat.completion.chunk','created':created,'model':result['model'],
                       'choices':[{'index':0,'delta':{'role':'assistant'},'finish_reason':None}]})
            text=result['text']
            for offset in range(0,len(text),64):
                self._sse({'id':identity,'object':'chat.completion.chunk','created':created,'model':result['model'],
                           'choices':[{'index':0,'delta':{'content':text[offset:offset+64]},'finish_reason':None}]})
            self._sse({'id':identity,'object':'chat.completion.chunk','created':created,'model':result['model'],
                       'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]})
            self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush(); self.close_connection=True
        except (BrokenPipeError,ConnectionResetError,socket.timeout): pass
        except Exception as error:
            safe=error if isinstance(error,ServiceError) else ServiceError('API処理に失敗しました。',500,'internal_error')
            if ticket is None:
                with self.server.service.lock:
                    self.server.service.errors+=1; self.server.service.last_error=str(safe)
            value={'error':{'message':str(safe),'type':'translation_error','code':safe.code}}
            try:
                if streaming: self._sse(value); self.wfile.write(b'data: [DONE]\n\n'); self.close_connection=True
                else: self._json(safe.status,value)
            except OSError: pass
        finally:
            if ticket: ticket.release()
    def _sse(self,value):
        self.wfile.write(('data: '+json.dumps(value,ensure_ascii=False)+'\n\n').encode()); self.wfile.flush()
    def do_GET(self): self._route()
    def do_POST(self): self._route(True)
    def do_OPTIONS(self): self._json(403,{'error':{'code':'origin_forbidden','message':'CORS is disabled'}})


class ApiServer:
    def __init__(self,config,broker,data_dir):
        self.service=ExternalService(config,broker,data_dir); self.http=None; self.thread=None
        try:
            config.validate_api()
            self.http=LimitedServer((config.api_host,config.api_port),Handler,self.service)
        except Exception:
            self.service.close(); raise
        self.thread=threading.Thread(target=self.http.serve_forever,kwargs={'poll_interval':.1},daemon=True,name='local-api-http')
        self.thread.start()
    @property
    def port(self): return self.http.server_port
    def close(self):
        self.service.close()
        self.http.shutdown(); self.http.server_close(); self.thread.join(2)
