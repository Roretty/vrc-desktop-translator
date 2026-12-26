"""One PortAudio owner per process; never initialize it in competing threads."""
import ctypes
import queue
import time
import threading


def _prepare():
    # Native driver faults terminate only this helper, not the Qt application.
    ctypes.windll.kernel32.SetErrorMode(0x0002)
    from .processes import kill_children_on_exit
    return kill_children_on_exit()


def enumerate_worker(connection):
    guard = _prepare()
    try:
        from .audio import _list_devices_local
        connection.send(('ok', _list_devices_local()))
    except Exception as error:
        connection.send(('error', str(error)))
    finally:
        connection.close()


def device_worker(device, output, control):
    guard = _prepare()
    # Only process-local synchronization. Killing a native helper must not leave
    # an interprocess Event/Queue lock permanently owned by the dead process.
    stop = threading.Event(); chunks = queue.Queue(maxsize=50)
    try:
        import numpy as np
        import pyaudiowpatch as pa
        with pa.PyAudio() as manager:
            host = manager.get_host_api_info_by_type(pa.paWASAPI)['index']
            info = next((manager.get_device_info_by_index(i) for i in range(manager.get_device_count())
                         if (candidate := manager.get_device_info_by_index(i))['hostApi'] == host
                         and candidate['name'] == device.name
                         and bool(candidate.get('isLoopbackDevice')) == device.loopback
                         and candidate['maxInputChannels'] > 0), None)
            if info is None: raise RuntimeError('選択した音声デバイスが見つかりません。再検出してください。')
            rate, channels = int(info['defaultSampleRate']), min(2, int(info['maxInputChannels']))
            output.send(('ready', rate))
            overflow = False
            def callback(raw, count, timing, status):
                nonlocal overflow
                if stop.is_set(): return (None, pa.paComplete)
                chunk = np.frombuffer(raw, dtype=np.float32).reshape(-1, channels).mean(axis=1)
                try: chunks.put_nowait(chunk.copy())
                except queue.Full: overflow = True
                return (None, pa.paComplete if overflow else pa.paContinue)
            stream = manager.open(format=pa.paFloat32, channels=channels, rate=rate, input=True,
                input_device_index=int(info['index']), frames_per_buffer=rate // 10, stream_callback=callback)
            try:
                while not stop.is_set():
                    if control.poll():
                        try: control.recv()
                        except EOFError: pass
                        stop.set(); break
                    if overflow: raise RuntimeError('音声入力が追いつきません。停止→開始で再開してください。')
                    if not stream.is_active(): raise RuntimeError('音声デバイスが停止しました。')
                    try: chunk = chunks.get(timeout=.1)
                    except queue.Empty: continue
                    output.send(('audio', chunk))
            finally:
                stop.set()
                stream.close()
    except Exception as error:
        try: output.send(('error', str(error)))
        except (OSError,EOFError): pass
    finally:
        control.close(); output.close()

