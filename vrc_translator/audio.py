from __future__ import annotations
import queue
import multiprocessing as mp
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
import numpy as np
from .config import RESOURCE_DIR
from .hardware import NO_WINDOW

@dataclass(frozen=True)
class AudioDevice:
    index: int
    name: str
    loopback: bool
    default: bool = False

    @property
    def label(self):
        return self.name + ("  [既定]" if self.default else "")

def _list_devices_local():
    import pyaudiowpatch as pa
    with pa.PyAudio() as p:
        host = p.get_host_api_info_by_type(pa.paWASAPI)
        mic = [AudioDevice(i, d["name"], False, i == host["defaultInputDevice"])
               for i in range(p.get_device_count())
               if (d := p.get_device_info_by_index(i))["hostApi"] == host["index"]
               and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice")]
        try: default = p.get_default_wasapi_loopback()["index"]
        except OSError: default = -1
        loop = [AudioDevice(int(d["index"]), d["name"], True, d["index"] == default)
                for d in p.get_loopback_device_info_generator()]
        return mic, loop

def list_devices():
    """A faulty audio driver must not corrupt the GUI heap during enumeration."""
    from .audio_worker import enumerate_worker
    context = mp.get_context('spawn')
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=enumerate_worker, args=(sender,), daemon=True)
    try:
        process.start(); sender.close()
        if not receiver.poll(12): raise RuntimeError('音声デバイスの検出が応答しません。USB接続を確認してください。')
        try: kind, value = receiver.recv()
        except EOFError as error: raise RuntimeError('音声デバイスの検出処理が終了しました。再検出を試してください。') from error
        if kind != 'ok': raise RuntimeError(value)
        return value
    finally:
        receiver.close(); sender.close()
        if process.pid is not None:
            process.join(1)
            if process.is_alive(): process.terminate(); process.join(2)
            process.close()

class Segmenter:
    def __init__(self, rate, threshold, silence_ms, max_seconds, emit, *, on_candidate=None):
        if rate <= 0 or max_seconds <= 0: raise ValueError('音声の区切り秒数は正の値にしてください。')
        self.rate, self.threshold, self.silence_ms = rate, threshold, silence_ms
        self.max_seconds, self.emit = max_seconds, emit
        self.max_frames = max(1, round(rate * max_seconds))
        self.hop = max(1, rate // 100)  # Inspect short slices, even for a large device buffer.
        self.pre = deque(); self.pre_frames = 0
        self.pre_limit = min(round(.2 * rate), self.max_frames - 1)
        self.active = []; self.speech = self.silence = self.frames = 0
        self.on_candidate=on_candidate; self.segment_id=0
        self.probe_pause_ms=min(250,silence_ms/2)
        self.last_probe_voice_end=0; self.voice_end=0

    def feed(self, chunk):
        chunk = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if not len(chunk): return 0.0
        level = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2)))
        offset = 0
        while offset < len(chunk):
            remaining = self.max_frames - self.frames if self.active else self.max_frames - self.pre_frames
            count = min(self.hop, remaining, len(chunk) - offset)
            self._feed_piece(chunk[offset:offset+count])
            offset += count
        return level

    def _feed_piece(self, chunk):
        ms = len(chunk) * 1000 / self.rate
        level = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2)))
        if level >= self.threshold:
            if not self.active:
                self.active.extend(self.pre); self.frames = self.pre_frames
                self.pre.clear(); self.pre_frames = 0
            self.active.append(chunk); self.frames += len(chunk)
            self.voice_end=self.frames
            self.speech += ms; self.silence = 0
        elif self.active:
            self.active.append(chunk); self.frames += len(chunk); self.silence += ms
        else:
            self.pre.append(chunk); self.pre_frames += len(chunk)
            while self.pre_frames > self.pre_limit:
                first = self.pre.popleft(); remove = min(len(first), self.pre_frames-self.pre_limit)
                self.pre_frames -= remove
                if remove < len(first): self.pre.appendleft(first[remove:])
        if self.active and (self.silence >= self.silence_ms or self.frames >= self.max_frames):
            output = np.concatenate(self.active) if self.speech >= 250 else None
            segment_id=self.segment_id; voice_end=self.voice_end; self.segment_id+=1
            self.active = []; self.speech = self.silence = self.frames = 0
            self.last_probe_voice_end=0; self.voice_end=0
            # Emit immediately on the time cap; never wait for the next silence.
            # Reset first so exceptions/re-entrancy cannot re-emit the old audio.
            if output is not None:
                if self.on_candidate: self.on_candidate(output,self.rate,segment_id,True,voice_end)
                else: self.emit(output, self.rate)
        elif (self.on_candidate and self.active and self.speech>=250
              and self.silence>=self.probe_pause_ms and self.voice_end>self.last_probe_voice_end):
            # An actual pause plus ASR is safer than committing a word forcibly
            # cut by a periodic probe. Otherwise a tiny voiced tail can produce
            # an unrelated Whisper phrase. Keep the original silence/cap final.
            self.last_probe_voice_end=self.voice_end
            self.on_candidate(np.concatenate(self.active),self.rate,self.segment_id,False,self.voice_end)

class SpeechCapture:
    def __init__(self, device, pid, config, on_utterance, on_error, on_level, on_progress=lambda seconds:None, *, direction='outgoing',on_candidate=None):
        self.device, self.pid, self.config = device, pid, config
        self.on_utterance, self.on_error, self.on_level = on_utterance, on_error, on_level
        self.on_progress = on_progress
        self.on_candidate=on_candidate if config.sentence_boundaries else None
        self.stop_event = threading.Event()
        self.thread = None; self.process = None
        self.device_process = None
        if direction not in ('incoming','outgoing'): raise ValueError('Invalid capture direction')
        self.direction=direction
        self.threshold=float(config.incoming_vad_threshold if direction=='incoming' else config.vad_threshold)
        self.chunks = queue.Queue(maxsize=50)

    def set_threshold(self,value):
        value=float(value)
        if not .001 <= value <= .3: raise ValueError('音量基準が範囲外です。')
        self.threshold=value

    def _feed_audio(self,segmenter,chunk):
        # Read the latest UI value on the capture thread; never mutate its buffers from the GUI.
        segmenter.threshold=self.threshold
        return segmenter.feed(chunk)

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.process and self.process.poll() is None:
            try: self.process.stdin.write(b"stop\n"); self.process.stdin.flush()
            except OSError: pass
        if self.thread and self.thread is not threading.current_thread(): self.thread.join(5)
        if self.process and self.process.poll() is None:
            self.process.kill(); self.process.wait(2)

    def _offer(self, chunk):
        try: self.chunks.put_nowait(chunk)
        except queue.Full:
            # Capture must never block the Windows audio thread.
            self.on_error("音声入力が追いつきません。再開するか軽量モデルを選んでください。")
            self.stop_event.set()

    def _consume(self, rate, healthy):
        segmenter = Segmenter(rate, self.threshold, self.config.silence_ms,
                              self.config.max_speech_s, self.on_utterance,on_candidate=self.on_candidate)
        while not self.stop_event.is_set():
            try: chunk = self.chunks.get(timeout=.1)
            except queue.Empty:
                if not healthy(): raise RuntimeError("音声デバイスまたは対象プロセスが終了しました。")
                chunk = np.zeros(rate // 10, dtype=np.float32)
            self.on_level(self._feed_audio(segmenter,chunk))
            self.on_progress(segmenter.frames / rate)

    def _run(self):
        try:
            if self.pid: self._process_loopback()
            else: self._device_capture()
        except Exception as error:
            if not self.stop_event.is_set(): self.on_error(str(error))

    def _device_capture(self):
        from .audio_worker import device_worker
        context = mp.get_context('spawn')
        events, sender = context.Pipe(duplex=False)
        control, command = context.Pipe(duplex=False)
        process = context.Process(target=device_worker, args=(self.device, sender, control), daemon=True)
        self.device_process = process
        try:
            process.start(); sender.close(); control.close()
            segmenter = None; deadline = time.monotonic() + 15; last_chunk = time.monotonic()
            while not self.stop_event.is_set():
                if not events.poll(.1):
                    if not process.is_alive():
                        raise RuntimeError(f'音声取り込みが終了しました（コード {process.exitcode}）。画面はそのまま使えます。停止→開始で再試行してください。')
                    if segmenter is None and time.monotonic() > deadline: raise RuntimeError('音声デバイスを開けませんでした。')
                    if segmenter and time.monotonic()-last_chunk>=.15:
                        self.on_level(self._feed_audio(segmenter,np.zeros(segmenter.rate // 10, dtype=np.float32)))
                        self.on_progress(segmenter.frames / segmenter.rate)
                        last_chunk = time.monotonic()
                    continue
                try: kind, value = events.recv()
                except (EOFError,OSError) as error:
                    raise RuntimeError('音声取り込みプロセスが終了しました。停止→開始で再試行してください。') from error
                if kind == 'error': raise RuntimeError(value)
                if kind == 'ready':
                    segmenter = Segmenter(value, self.threshold, self.config.silence_ms,
                                          self.config.max_speech_s, self.on_utterance,on_candidate=self.on_candidate)
                elif kind == 'audio' and segmenter:
                    self.on_level(self._feed_audio(segmenter,value)); last_chunk = time.monotonic()
                    self.on_progress(segmenter.frames / segmenter.rate)
        finally:
            try: command.send('stop')
            except (OSError,EOFError): pass
            if process.pid is not None:
                process.join(1)
                if process.is_alive(): process.terminate(); process.join(2)
                process.close()
            events.close(); sender.close(); control.close(); command.close(); self.device_process = None

    def _process_loopback(self):
        self.process = subprocess.Popen([str(RESOURCE_DIR / "audio/AudioBridge.exe"), str(self.pid)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        errors = []
        ready = threading.Event()
        def read_errors():
            for line in self.process.stderr:
                value = line.decode("utf-8", errors="replace").strip()
                if value == "READY": ready.set()
                else: errors.append(value)
        threading.Thread(target=read_errors, daemon=True).start()
        def read_audio():
            while not self.stop_event.is_set():
                block = self.process.stdout.read(6400)
                if not block: break
                self._offer(np.frombuffer(block, dtype="<f4").copy())
        threading.Thread(target=read_audio, daemon=True).start()
        until = time.monotonic() + 10
        try:
            while not ready.wait(.1):
                if self.stop_event.is_set(): return
                if self.process.poll() is not None or time.monotonic() > until:
                    raise RuntimeError("VRChat単独キャプチャを開始できません。再生デバイス方式を選べます。\n" + "\n".join(errors)[-1000:])
            self._consume(16000, lambda: self.process.poll() is None)
        finally:
            if self.process.poll() is None: self.process.kill()
            self.process.wait(3)
