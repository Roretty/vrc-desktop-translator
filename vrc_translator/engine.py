from __future__ import annotations
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from .config import AppConfig, DATA_DIR, RESOURCE_DIR, LANGUAGES, AUTO_LANGUAGE
from .recognition import UnrecognizedSpeech, resolve_recognition
from .sentences import SentenceBuffer
from .hardware import NO_WINDOW, resolve_device, resolve_asr_device, cpu_threads, runtime_environment
from .models import model_path, ready
from .translation_server import LlamaTranslator
from .telemetry import ResourceMonitor
from .asr_catalog import SPEECH_MODELS, active_models, select_model, supports

DLL_HANDLES = []

def configure_gpu(uuid):
    if not uuid.startswith("GPU-"): raise ValueError("使用するNVIDIA GPUを選択してください。")
    os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
    os.environ["CUDA_VISIBLE_DEVICES"] = uuid
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    folders = [RESOURCE_DIR / "gpu", RESOURCE_DIR / "llama"]
    if not (RESOURCE_DIR / "gpu").exists():
        import importlib.util
        spec = importlib.util.find_spec("nvidia")
        if spec and spec.submodule_search_locations:
            base = Path(next(iter(spec.submodule_search_locations)))
            folders.extend([base / "cublas/bin", base / "cudnn/bin"])
    for folder in folders:
        if folder.exists():
            DLL_HANDLES.append(os.add_dll_directory(str(folder)))
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]

class LocalEngine:
    def __init__(self, config, status=lambda s: None, cancel=None, metrics=lambda m: None):
        self.config, self.status = config, status
        self.cancel = cancel or threading.Event()
        self.recognizers = {}
        self.asr_device = None
        self.asr_retries = {}
        self.metrics = metrics
        self.translator = None; self.monitor = None
        self.translation_cache=None

    def load(self):
        uses_audio = self.config.incoming_enabled or self.config.outgoing_enabled
        selected_models = active_models(self.config)
        for key in selected_models + [self.config.translation_model]:
            if not ready(key): raise RuntimeError("「モデル取得」からモデルを準備してください。")
        device=resolve_device(self.config.gpu_uuid)
        asr_device=resolve_asr_device(self.config.asr_gpu_uuid,device) if uses_audio else None
        self.asr_device=asr_device
        asr_cuda=asr_device is not None and asr_device.backend=='cuda'
        if asr_cuda:
            configure_gpu(asr_device.uuid)
        else:
            os.environ['CUDA_VISIBLE_DEVICES']='-1'
            os.environ['HF_HUB_OFFLINE']='1'; os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
        if device.backend=='cuda':
            probe = subprocess.run([str(device.runtime), "--list-devices"],
                capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW,
                env=runtime_environment(device.runtime,device.uuid))
            if probe.returncode or "CUDA0:" not in probe.stdout:
                raise RuntimeError("翻訳用CUDA GPUを利用できません。ドライバーの確認、またはCPUを明示的に選択してください。")
        self.metrics({'compute_backend':device.backend,'compute_device':device.name,
                      'asr_device':asr_device.name if asr_device else '使用しない',
                      'asr_compute_backend':asr_device.backend if asr_device else 'disabled',
                      'asr_device_uuid':asr_device.uuid if asr_device else ''})
        self.monitor = ResourceMonitor(self.config.gpu_uuid, self.metrics,
                                       asr_device.uuid if asr_cuda else '')
        for key in selected_models:
            if self.cancel.is_set(): return
            self.status(f"{key} を {asr_device.name} へ読み込み中…")
            self.recognizers[key] = self.load_recognizer(key)
        if self.cancel.is_set(): return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.translator = LlamaTranslator(self.config, self.status, self.cancel, self.metrics,
                                          lambda: self.monitor.latest if self.monitor else {}, device=device)
        self.translator.load()
        self.status("準備完了")

    def load_recognizer(self, key):
        if key in SPEECH_MODELS:
            from .speech_asr import SpeechRecognizer
            return SpeechRecognizer(model_path(key),self.asr_device,self.config.cpu_threads,self.cancel)
        from faster_whisper import WhisperModel
        import numpy as np
        cuda = self.asr_device.backend=='cuda'
        model = WhisperModel(str(model_path(key)),device='cuda' if cuda else 'cpu',device_index=0,
            compute_type='int8_float16' if cuda else 'int8',
            cpu_threads=2 if cuda else cpu_threads(self.config.cpu_threads),num_workers=1,local_files_only=True)
        warmup, _ = model.transcribe(np.zeros(16000,dtype=np.float32),language='ja',
            beam_size=1,vad_filter=False,condition_on_previous_text=False,max_new_tokens=1)
        list(warmup)
        return model

    def transcribe(self, audio, rate, language):
        return self.transcribe_result(audio, rate, language).text

    @property
    def asr(self):
        return self.recognizers.get(self.config.asr_model)

    @asr.setter
    def asr(self, recognizer):
        self.recognizers[self.config.asr_model] = recognizer

    def transcribe_result(self, audio, rate, language, direction='outgoing'):
        key, _ = select_model(self.config,direction,language)
        try:
            return self.recognize_with(key,audio,rate,language)
        except (UnrecognizedSpeech, OSError, RuntimeError) as error:
            backup = self.config.fallback_asr_model
            if (self.asr_device is not None and not self.cancel.is_set() and backup != key
                    and supports(backup,language) and ready(backup)):
                try:
                    return self.recognize_with(backup,audio,rate,language)
                except (UnrecognizedSpeech, OSError, RuntimeError) as backup_error:
                    error = backup_error
            if isinstance(error,UnrecognizedSpeech):
                return resolve_recognition('',language,'',0)
            raise RuntimeError(f'音声認識（{key}）: {error}') from error

    def recognize_with(self, key, audio, rate, language):
        recognizer = self.recognizers.get(key)
        expired = key in SPEECH_MODELS and recognizer is not None and recognizer.process.poll() is not None
        if (recognizer is None or expired) and self.asr_device is not None and ready(key):
            now = time.monotonic()
            if now < self.asr_retries.get(key,0):
                raise RuntimeError('音声認識の再起動待ちです。')
            self.asr_retries[key] = now + 5
            if expired: recognizer.close()
            recognizer = self.recognizers[key] = self.load_recognizer(key)
        if recognizer is None: raise RuntimeError('音声認識が無効です。音声を有効にして再開してください。')
        if key in SPEECH_MODELS:
            return recognizer.transcribe(audio,rate,language,key.startswith(('qwen3-','cohere-')))
        import numpy as np
        from scipy.signal import resample_poly
        from math import gcd
        if rate != 16000:
            divisor = gcd(rate, 16000)
            audio = resample_poly(audio, 16000 // divisor, rate // divisor)
        segments, info = recognizer.transcribe(np.asarray(audio, dtype=np.float32),
            language=None if language == AUTO_LANGUAGE else LANGUAGES[language][0],
            beam_size=3, condition_on_previous_text=False,
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 300},
            no_speech_threshold=.6)
        text = "".join(s.text for s in segments if s.no_speech_prob < .65).strip()
        return resolve_recognition(text, language, info.language, info.language_probability)

    def translate(self, text, source, target, profile=None):
        self.translator.cancel_check()
        # External structure validation happens in the parent before its cache
        # write. Never persist an intermediate, still-masked model response here.
        if profile is not None: return self.translator.translate(text,source,target,profile)
        from .profiles import defaults,translation_key
        from .translation_cache import TranslationCache
        import sqlite3
        identity=self.translator.info.get('model_key',self.config.translation_model)
        policy={**defaults()['vrchat'],'legacy_vrc':True}
        cache=None; key=None
        if self.config.api_cache_enabled and policy['cache_enabled']:
            try:
                if self.translation_cache is None:
                    self.translation_cache=TranslationCache(DATA_DIR/'translation-cache.sqlite3',self.config.api_cache_mb,self.config.api_cache_ttl)
                cache=self.translation_cache
                key=translation_key(text,source,target,identity,policy,self.config)
                found=cache.get(key)
                if found is not None: return found
            except (OSError,sqlite3.Error): cache=None
        result=self.translator.translate(text,source,target,profile) if profile else self.translator.translate(text,source,target)
        if cache:
            try: cache.put(key,result,policy['cache_ttl'])
            except (OSError,sqlite3.Error): pass
        return result

    def close(self):
        if self.translator: self.translator.close()
        if self.monitor: self.monitor.close()
        for key, recognizer in self.recognizers.items():
            if key in SPEECH_MODELS: recognizer.close()
        self.recognizers.clear()

def worker_main(raw_config, jobs, events, stop, control=None):
    from .processes import kill_children_on_exit
    engine = None
    control_done=threading.Event(); active_lock=threading.RLock()
    active={'id':None,'deadline':None,'cancel':threading.Event()}
    def controls():
        while not control_done.is_set():
            try: message=control.get(timeout=.05)
            except queue.Empty: message=None
            except (OSError,ValueError,EOFError): return
            with active_lock:
                if message and message==('cancel',active['id']): active['cancel'].set()
                if active['deadline'] and time.monotonic()>=active['deadline']: active['cancel'].set()
                if (stop.is_set() or active['cancel'].is_set()) and engine and engine.translator:
                    engine.translator.abort_request()
    try:
        job_handle = kill_children_on_exit()
        config = AppConfig(**raw_config)
        engine = LocalEngine(config, lambda s: events.put(("status", s)), stop,
                             lambda m: events.put(("metrics", m)))
        if control is not None: threading.Thread(target=controls,daemon=True,name='inference-cancellation').start()
        engine.load()
        if stop.is_set(): return
        events.put(("ready", None))
        sentences={direction:SentenceBuffer(config.max_speech_s) for direction in ('incoming','outgoing')}
        sentence_test_only={direction:False for direction in sentences}

        def translate_result(direction,text,source,test_only,start):
            targets=config.chat_targets() if direction=='outgoing' else [config.subtitle_language]
            label='マイク' if direction=='outgoing' else '相手'
            translations=[]
            for target in targets:
                if stop.is_set(): break
                events.put(('activity',f'{label}: {target}へ翻訳中…'))
                try:
                    translations.append((target,engine.translate(text,source,target)))
                except (RuntimeError,ValueError,OSError) as error:
                    if not stop.is_set():
                        events.put(('warning',f'{label}・翻訳（{target}）: {error}'))
            if translations and not stop.is_set():
                events.put(('translation',(direction,text,translations,time.monotonic()-start,test_only)))
                events.put(('activity',f'{label}: 翻訳完了。次の区間を取り込み中です。'))

        def translate_recognition(direction,result,start,test_only=False):
            if not result.text or stop.is_set(): return
            events.put(('recognition',{'direction':direction,'language':result.language,
                'probability':result.probability,'automatic':result.automatic}))
            translate_result(direction,result.text,result.language,test_only,start)

        while not stop.is_set():
            for direction,buffer in sentences.items():
                for result in buffer.due(time.monotonic()):
                    try: translate_recognition(direction,result,time.monotonic(),sentence_test_only[direction])
                    except Exception as error:
                        if not stop.is_set(): events.put(('warning',f'この発話は送信していません: {error}'))
            try: item = jobs.get(timeout=.2)
            except queue.Empty: continue
            envelope=item if isinstance(item,dict) else None
            if envelope:
                with active_lock:
                    active.update(id=envelope['id'],deadline=envelope['deadline'],cancel=threading.Event())
                engine.translator.request_cancelled=lambda:active['cancel'].is_set()
                engine.translator.request_deadline=envelope['deadline']
                if envelope['kind']=='api':
                    try:
                        if time.monotonic()>=envelope['deadline']: raise TimeoutError()
                        actual=engine.translator.info.get('model_key',config.translation_model)
                        if envelope['model']!=actual:
                            events.put(('job_done',{'id':envelope['id'],'error':{'message':'ロード中のモデルが変わりました。','status':409,'code':'model_changed'}}))
                        else:
                            result=engine.translate(envelope['text'],envelope['source'],envelope['target'],envelope['profile'])
                            events.put(('job_done',{'id':envelope['id'],'result':result}))
                    except Exception:
                        timed_out=time.monotonic()>=envelope['deadline']
                        events.put(('job_done',{'id':envelope['id'],'error':{'message':'翻訳がタイムアウトしました。' if timed_out else '翻訳を完了できませんでした。入力長・モデル・保護文字を確認してください。',
                            'status':504 if timed_out else 502,'code':'timeout' if timed_out else 'translation_failed'}}))
                    finally:
                        with active_lock: active.update(id=None,deadline=None,cancel=threading.Event())
                        engine.translator.request_deadline=None; engine.translator.request_cancelled=lambda:False
                    continue
                item=envelope['item']
                # Acknowledge voice/GUI jobs on every path, including ASR-only
                # candidates and discarded old audio, before the next dispatch.
                events.put(('job_started',{'id':envelope['id']}))
            direction, audio, rate, text, timestamp, test_only = item[:6]
            sentence=item[6] if len(item)>6 else None
            if audio is not None and time.monotonic() - timestamp > 20:
                events.put(("warning", "待ち時間が長くなった古い発話を破棄しました。"))
                if envelope:
                    events.put(('job_done',{'id':envelope['id']}))
                    engine.translator.request_deadline=None; engine.translator.request_cancelled=lambda:False
                    with active_lock: active.update(id=None,deadline=None,cancel=threading.Event())
                continue
            start = time.monotonic()
            source = config.mic_language if direction == 'outgoing' else config.incoming_language
            label = 'マイク' if direction == 'outgoing' else '相手'
            try:
                if audio is not None:
                    events.put(('activity',f'{label}: {len(audio)/rate:.1f}秒の音声を認識中…'))
                    if sentence is not None and config.sentence_boundaries:
                        segment_id,final,voice_end=sentence
                        buffer=sentences[direction]
                        if segment_id!=buffer.segment_id:
                            for previous in buffer.flush():
                                translate_recognition(direction,previous,start,sentence_test_only[direction])
                            buffer.reset()
                        sentence_test_only[direction]=test_only
                        results=buffer.push(audio,rate,segment_id,final,timestamp,
                            lambda a,r:engine.transcribe_result(a,r,source,direction),voice_end)
                        for result in results: translate_recognition(direction,result,start,test_only)
                        if buffer.pending:
                            events.put(('activity',f'{label}: 文末を確認中…'))
                        elif not results:
                            events.put(('activity',f'{label}: 音声入力待ち'))
                        continue
                    else:
                        result=engine.transcribe_result(audio,rate,source,direction)
                        if result.text:
                            translate_recognition(direction,result,start,test_only)
                        else:
                            events.put(('activity',f'{label}: この区間は音声認識できませんでした。入力音量・認識言語を確認してください。'))
                        continue
                if text and not stop.is_set():
                    translate_result(direction,text,source,test_only,start)
            except Exception as error:
                sentences[direction].flush()  # Discard failed audio without replaying committed samples.
                if not stop.is_set(): events.put(('warning', f'この発話は送信していません: {error}'))
            finally:
                if envelope:
                    events.put(('job_done',{'id':envelope['id']}))
                    engine.translator.request_deadline=None; engine.translator.request_cancelled=lambda:False
                    with active_lock: active.update(id=None,deadline=None,cancel=threading.Event())
    except Exception as error:
        # Expected setup failures belong in a readable GUI message, not a traceback.
        from .translation_server import TranslationError
        if isinstance(error, TranslationError): events.put(('error', str(error)))
        else:
            import traceback
            events.put(("error", f"{error}\n\n{traceback.format_exc()}"))
    finally:
        control_done.set()
        if engine: engine.close()
        events.put(("finished", None))
