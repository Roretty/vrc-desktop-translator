from __future__ import annotations
import json
import re
import secrets
import socket
import subprocess
import time
import urllib.request
import http.client
import io
import select
import threading
from contextlib import contextmanager
from .backends import TranslationBackend
from .catalog import VARIANTS, FAMILIES
from .config import DATA_DIR, RESOURCE_DIR
from .gguf_meta import read_metadata
from .hardware import NO_WINDOW, resolve_device, list_vulkan_devices, cpu_threads, runtime_environment
from .models import model_path, ready
from .telemetry import gpu_snapshot

class TranslationError(RuntimeError): pass


class _InterruptibleReader(io.RawIOBase):
    def __init__(self,owner): super().__init__(); self.owner=owner
    def readable(self): return True
    def readinto(self,buffer):
        owner=self.owner; expires=time.monotonic()+owner.timeout
        while True:
            owner.check()
            if time.monotonic()>=expires: raise TimeoutError('Local inference read timed out')
            if select.select([owner.socket],[],[],.05)[0]:
                owner.check(); return owner.socket.recv_into(buffer)
    def close(self):
        if not self.closed: self.owner.release_reader()
        super().close()


class _InterruptibleSocket:
    """HTTPResponse-compatible reader with cooperative cancellation polling.

    On Windows, shutdown from another thread need not wake an already blocked
    buffered recv immediately. Poll before recv instead of leaving a hidden read
    thread behind, and retain the socket until HTTPResponse closes its file.
    """
    def __init__(self,sock,check,timeout):
        self.socket=sock; self.check=check; self.timeout=timeout
        self.readers=0; self.closed=False; self.lock=threading.Lock()
    def __getattr__(self,name): return getattr(self.socket,name)
    def makefile(self,mode='rb',*args,**kwargs):
        if mode!='rb': raise ValueError('Only binary HTTP response reads are supported')
        with self.lock: self.readers+=1
        return io.BufferedReader(_InterruptibleReader(self))
    def release_reader(self):
        with self.lock:
            self.readers-=1
            if self.closed and not self.readers: self.socket.close()
    def close(self):
        with self.lock:
            self.closed=True
            if not self.readers: self.socket.close()

class LlamaTranslator:
    def __init__(self,config,status,cancel,metrics,resources=lambda:{},device=None):
        self.config=config; self.status=status; self.cancel=cancel; self.metrics=metrics
        self.server=None; self.log=None; self.info={}; self.token=secrets.token_hex(24)
        # This client only talks to 127.0.0.1 over HTTP. Initializing the default
        # HTTPS handler can fail on Windows certificate stores even while offline.
        # Model downloads use their own normal HTTPS client; TLS is not weakened.
        self.opener=urllib.request.OpenerDirector()
        for handler in (urllib.request.ProxyHandler({}),urllib.request.HTTPHandler(),
                        urllib.request.HTTPDefaultErrorHandler(),urllib.request.HTTPErrorProcessor()):
            self.opener.add_handler(handler)
        self.resources=resources
        self.device=device
        self.request_cancelled=lambda:False; self.request_deadline=None; self.active_connection=None; self.active_socket=None

    def _runtime(self,key):
        if VARIANTS[key].family.startswith('plamo-3-translate-'):
            return RESOURCE_DIR / 'plamo-runtime' / self.device.backend / 'llama-server.exe'
        return self.device.runtime

    def _arguments(self,key,context,cpu_fit=False):
        device=self.device; cpu=device.backend=='cpu'; cuda=device.backend=='cuda'
        args=[str(self._runtime(key)),'-m',str(model_path(key)),
            '--host','127.0.0.1','--port',str(self.port),'--api-key',self.token,
            '--device',device.device_id,'--split-mode','none','--main-gpu','0',
            '-c',str(context),'-b','128','-ub','64','-np','1',
            '-t',str(2 if cuda else cpu_threads(self.config.cpu_threads)),'--no-webui',
            '--fit','off' if cpu else 'on','--fit-target',str(self.config.vram_margin_mb+256),
            '--fit-ctx',str(context),'-fa','on' if cuda else 'auto',
            '-ctk','q8_0' if cuda else 'f16','-ctv','q8_0' if cuda else 'f16',
            '--no-context-shift','--cache-ram','0','--skip-chat-parsing','--chat-template','chatml','--log-verbosity','4']
        if cpu: args+=['-ngl','0','--no-kv-offload','--no-op-offload']
        elif not cpu_fit: args+=['-ngl',str(self.config.gpu_layers) if self.config.gpu_layers>=0 else 'all']
        return args

    def request(self,path,data=None,timeout=120):
        if self.request_deadline is not None: timeout=max(.1,min(timeout,self.request_deadline-time.monotonic()))
        if path in ('/completion','/tokenize'): return self._completion_request(data,timeout,path)
        request=urllib.request.Request(f'http://127.0.0.1:{self.port}{path}',
            data=json.dumps(data).encode() if data is not None else None,
            headers={'Content-Type':'application/json','Authorization':'Bearer '+self.token})
        return self.opener.open(request,timeout=timeout)

    @contextmanager
    def _completion_request(self,data,timeout,path='/completion'):
        connection=http.client.HTTPConnection('127.0.0.1',self.port,timeout=timeout)
        self.active_connection=connection
        try:
            self.cancel_check()
            connection.connect()
            connection.sock=_InterruptibleSocket(connection.sock,self.cancel_check,timeout)
            self.active_socket=connection.sock
            self.cancel_check()
            connection.request('POST',path,body=json.dumps(data).encode(),
                headers={'Content-Type':'application/json','Authorization':'Bearer '+self.token})
            self.cancel_check()
            response=connection.getresponse()
            self.cancel_check()
            if response.status!=200: raise TranslationError('推論サーバーがリクエストを受け付けませんでした。')
            with response: yield response
        finally:
            connection.close(); self.active_connection=None
            if self.active_socket: self.active_socket.close()
            self.active_socket=None

    def abort_request(self):
        # Called by the worker's control thread. Closing this request's socket
        # interrupts a blocked SSE read and lets llama.cpp cancel only that task.
        active_socket=self.active_socket or (self.active_connection.sock if self.active_connection else None)
        if active_socket:
            try: active_socket.shutdown(socket.SHUT_RDWR); return True
            except OSError: pass
        return False

    def _log_text(self):
        if self.log: self.log.flush()
        try: return (DATA_DIR/'engine.log').read_text(encoding='utf-8',errors='replace')
        except OSError: return ''

    def _start(self,key,context,cpu_fit=False):
        self.close(); self.cancel_check()
        self.status(f'{VARIANTS[key].family} / {VARIANTS[key].quant} を{self.device.name}へ読み込み中…')
        meta=read_metadata(model_path(key)); self.backend=TranslationBackend(VARIANTS[key].family,meta)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0)); self.port=sock.getsockname()[1]
        self.log=(DATA_DIR/'engine.log').open('w',encoding='utf-8')
        args=self._arguments(key,context,cpu_fit)
        # Raw /completion is rendered with the original GGUF template locally.
        # A benign server template prevents startup probes of strict Gemma templates.
        start=time.monotonic()
        self.server=subprocess.Popen(args,stdout=self.log,stderr=self.log,creationflags=NO_WINDOW,
            env=runtime_environment(self._runtime(key),self.device.uuid if self.device.backend=='cuda' else '-1'))
        until=start+180
        while time.monotonic()<until:
            self.cancel_check()
            if self.server.poll() is not None: raise TranslationError('選択した処理デバイスへの読み込みに失敗しました。モデル容量・ドライバーを確認してください。')
            try:
                with self.request('/health',timeout=1) as response: healthy=json.load(response).get('status')=='ok'
                if healthy:
                    log=self._log_text(); matches=re.findall(r'offloaded (\d+)/(\d+) layers to GPU',log)
                    if self.device.backend=='cpu':
                        total=int(meta[meta['general.architecture']+'.block_count'])+1; layers=0
                    elif not matches: raise TranslationError('翻訳AIのGPU配置を確認できないため、開始できません。')
                    else: layers,total=map(int,matches[-1])
                    cpu_layers=total-layers
                    if self.device.backend!='cpu' and cpu_layers and (not self.config.allow_cpu_offload or cpu_layers>self.config.max_cpu_layers):
                        raise TranslationError(f'CPUで計算するAIブロックが{cpu_layers}個必要です。小さいモデルの圧縮形式・音声認識モデルを選んでください。')
                    snapshot=gpu_snapshot(self.config.gpu_uuid)
                    if self.device.backend=='vulkan':
                        current=next((d for d in list_vulkan_devices() if d.uuid==self.device.uuid),None)
                        if current and current.free_mb < self.config.vram_margin_mb:
                            raise TranslationError('GPUに残す空きメモリを確保できません。小さいモデルの圧縮形式を選んでください。')
                    if snapshot and snapshot['vram_total_mb']-snapshot['vram_mb']<self.config.vram_margin_mb:
                        free=snapshot['vram_total_mb']-snapshot['vram_mb']
                        raise TranslationError(f'VRAMの空きが{free:.0f}MBで、残す空き容量の設定{self.config.vram_margin_mb}MBを下回っています。')
                    self.info={'model':VARIANTS[key].family,'quant':VARIANTS[key].quant,'model_key':key,
                        'load_seconds':time.monotonic()-start,'gpu_layers':layers,'total_layers':total,
                        'cpu_layers':cpu_layers,'context':context,'kv_cache':'q8_0' if self.device.backend=='cuda' else 'f16',
                        'compute_backend':self.device.backend,'compute_device':self.device.name}
                    self.metrics({**snapshot,**self.info}); return
            except (OSError,ValueError): pass
            self.cancel.wait(.2)
        raise TranslationError('モデル読み込みがタイムアウトしました。')

    def load(self):
        self.device=self.device or resolve_device(self.config.gpu_uuid)
        key=self.config.translation_model
        if key not in VARIANTS or not ready(key): raise TranslationError('翻訳モデルを取得してください。')
        if VARIANTS[key].family.startswith('plamo-3-translate-') and self.device.backend=='cuda':
            # Select the same physical GPU via the PLaMo runtime's Vulkan backend.
            matches=[d for d in list_vulkan_devices() if d.name==self.device.name]
            if len(matches)!=1:
                raise TranslationError('PLaMo用のGPUを特定できません。設定でVulkanデバイスかCPUを選択してください。')
            self.device=matches[0]
        if not self._runtime(key).exists(): raise TranslationError('実行部品がありません。アプリのフォルダを丸ごとコピーしてください。')
        if self.device.backend!='cuda':
            import psutil
            memory=psutil.virtual_memory()
            reserve=min(4*2**30,max(1024**3,memory.total*.1))
            if memory.available < model_path(key).stat().st_size*1.2+reserve:
                raise TranslationError('システムRAMの空きが不足しています。小さいモデル・量子化を選択してください。')
        if self.device.backend=='cpu':
            try: self._start(key,self.config.context_size); return
            except Exception: self.close(); raise
        requested=VARIANTS[key]
        candidates=[key]
        if self.config.auto_quant:
            candidates += [v.key for v in sorted(VARIANTS.values(),key=lambda x:x.size,reverse=True)
                           if v.family==requested.family and v.size<requested.size and ready(v.key)]
        errors=[]; overall=time.monotonic()
        for candidate in candidates:
            contexts=list(dict.fromkeys([self.config.context_size,min(1024,self.config.context_size)]))
            for context in contexts:
                self.cancel_check()
                try:
                    self._start(candidate,context)
                    self.info['load_seconds']=time.monotonic()-overall
                    self.metrics(self.info)
                    if candidate!=key: self.status(f'メモリ調整: {VARIANTS[candidate].quant}で選択GPUを使用します。')
                    return
                except TranslationError as error:
                    errors.append(str(error)); self.close()
                    self.status(f'{error} コンテキスト・取得済み量子化を調整しています…')
        if self.config.allow_cpu_offload:
            try:
                self._start(candidates[-1],min(1024,self.config.context_size),cpu_fit=True)
                self.info['load_seconds']=time.monotonic()-overall; self.metrics(self.info); return
            except TranslationError as error: errors.append(str(error)); self.close()
        raise TranslationError((errors[-1] if errors else '読み込みに失敗しました。')+
            '\n小さいモデルの圧縮形式、またはbase/small音声認識を選んで再開してください。音声認識用CPU/GPUも変更できます。engine.logに詳細があります。')

    def cancel_check(self):
        if self.cancel.is_set(): raise TranslationError('停止しました。')
        if self.request_cancelled(): raise TranslationError('リクエストはキャンセルされました。')
        if self.request_deadline is not None and time.monotonic()>=self.request_deadline: raise TranslationError('リクエストがタイムアウトしました。')

    def translate(self,text,source,target,profile=None):
        if not text: return ''
        if source==target: return text
        self.cancel_check()
        if not self.server or self.server.poll() is not None: raise TranslationError('翻訳エンジンが停止しています。停止→開始で復旧できます。')
        payload=self.backend.prepare(text,source,target,self.config.glossary_enabled,profile) if profile else self.backend.prepare(text,source,target,self.config.glossary_enabled)
        max_tokens=min(profile['max_tokens'],self.config.max_output_tokens) if profile else self.config.max_output_tokens
        # Count the actual templated prompt, never silently truncate speech.
        with self.request('/tokenize',{'content':payload['prompt'],'add_special':True},timeout=10) as response:
            token_count=len(json.load(response)['tokens'])
        if token_count+max_tokens>self.info['context']:
            raise TranslationError('入力が長すぎます。短く区切るか、コンテキストを広げて再開してください。')
        payload.setdefault('stop',['<end_of_turn>','<|im_end|>','<｜hy_place▁holder▁no▁2｜>'])
        payload.update(stream=True,n_predict=max_tokens,cache_prompt=True)
        start=time.monotonic(); first=None; chunks=[]; final=None
        try:
            with self.request('/completion',payload) as response:
                for raw in response:
                    self.cancel_check()
                    if not raw.startswith(b'data:'): continue
                    raw=raw[5:].strip()
                    if raw==b'[DONE]': break
                    event=json.loads(raw)
                    if 'error' in event: raise TranslationError(str(event['error']))
                    content=event.get('content','')
                    if content and first is None: first=time.monotonic()-start
                    chunks.append(content)
                    if event.get('stop'): final=event
        except OSError as error:
            raise TranslationError('翻訳エンジンが応答できません。VRAM不足の場合は停止して軽いモデルで再開してください。') from error
        elapsed=time.monotonic()-start
        if final is None: raise TranslationError('翻訳が途中で切断されたため送信しません。')
        if final.get('stop_type')=='limit' or final.get('truncated'):
            raise TranslationError('翻訳が出力上限に達しました。短く区切るか出力上限を増やしてください。未完成文は送信しません。')
        translated=self.backend.finish(''.join(chunks))
        timings=final.get('timings',{})
        measure={**self.info,**self.resources(),'target':target,'ttft_seconds':first,'translation_seconds':elapsed,
            'tokens_per_second':timings.get('predicted_per_second'),
            'output_tokens':timings.get('predicted_n'),'prompt_tokens':token_count}
        self.metrics(measure)
        # Only performance values, never the transcript or translation.
        path=DATA_DIR/'performance.jsonl'
        if path.exists() and path.stat().st_size>2_000_000: path.replace(path.with_suffix('.previous.jsonl'))
        with path.open('a',encoding='utf-8') as output: output.write(json.dumps(measure,ensure_ascii=False)+'\n')
        return translated

    def close(self):
        if self.server:
            if self.server.poll() is None:
                self.server.terminate()
                try: self.server.wait(3)
                except subprocess.TimeoutExpired: self.server.kill(); self.server.wait()
            self.server=None
        if self.log: self.log.close(); self.log=None
