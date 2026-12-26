"""Persistent local speech.cpp ASR, over private stdin/stdout pipes."""
import base64
import json
import queue
import re
import subprocess
import threading
import time
import uuid

import numpy as np

from .config import AUTO_LANGUAGE, LANGUAGES, RESOURCE_DIR
from .hardware import NO_WINDOW, cpu_threads, runtime_environment
from .recognition import UnrecognizedSpeech, resolve_recognition


class SpeechRecognizer:
    def __init__(self, model, device, threads, cancel):
        self.cancel = cancel
        self.responses = queue.Queue()
        self.process = None
        runtime = RESOURCE_DIR / 'speech/speech.exe'
        if not runtime.is_file():
            raise RuntimeError('speech.cpp の実行ファイルが見つかりません。')
        env = runtime_environment(runtime, '-1')
        device_id = 'CPU'
        if device.backend != 'cpu':
            inventory = subprocess.run([str(runtime),'devices'], capture_output=True, text=True,
                                       encoding='utf-8',errors='replace', timeout=12,
                                       env=env,creationflags=NO_WINDOW,check=True).stdout
            matches = re.findall(r'^\s*(Vulkan\d+)\s+\w+\s+'+re.escape(device.name)+r',',inventory,re.M)
            if len(matches) != 1:
                raise RuntimeError(f'speech.cpp で {device.name} を特定できません。音声認識のCPU/GPU設定を確認してください。')
            device_id = matches[0]
        self.process = subprocess.Popen([str(runtime),'worker',str(model),'--device',device_id,
                                         '--threads',str(cpu_threads(threads))],
                                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                        text=True,encoding='utf-8',env=env,creationflags=NO_WINDOW)
        threading.Thread(target=self._read,args=(self.process.stdout,),daemon=True).start()
        try:
            message = self._next(time.monotonic()+120)
            if message.get('type') != 'ready':
                raise RuntimeError(self._error(message))
        except BaseException:
            self.close()
            raise

    def _read(self, pipe):
        try:
            for line in pipe:
                self.responses.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            self.responses.put(None)

    def _next(self, deadline):
        while not self.cancel.is_set() and time.monotonic() < deadline:
            try:
                response = self.responses.get(timeout=.1)
            except queue.Empty:
                continue
            if response is None:
                raise RuntimeError('speech.cpp が停止しました。')
            return response
        self.close()
        raise TimeoutError('speech.cpp の処理を中断しました。')

    @staticmethod
    def _error(response):
        return response.get('error',{}).get('message','speech.cpp の認識に失敗しました。')

    def transcribe(self, audio, rate, language, force_language):
        identity = uuid.uuid4().hex
        pcm = np.asarray(np.rint(np.clip(audio,-1,1)*32767),dtype='<i2')
        chunk = {'type':'chunk','id':identity,'seq':0,'pcm':base64.b64encode(pcm.tobytes()).decode('ascii')}
        request = {'type':'transcribe','id':identity,'sample_rate':rate}
        if force_language and language != AUTO_LANGUAGE:
            request['language'] = LANGUAGES[language][0]
        self.process.stdin.write(json.dumps(chunk)+'\n'+json.dumps(request)+'\n')
        self.process.stdin.flush()
        deadline = time.monotonic()+35
        while True:
            response = self._next(deadline)
            if response.get('id') != identity and response.get('id') is not None:
                continue
            if response['type'] == 'end':
                if response.get('stop') == 'model_limit':
                    raise UnrecognizedSpeech('音声認識が出力上限に達しました。')
                languages = response.get('languages') or ['']
                return resolve_recognition(response.get('text','').strip(),language,languages[0],0.0)
            if response['type'] in ('error','fatal','cancelled'):
                raise RuntimeError(self._error(response))

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=4)
