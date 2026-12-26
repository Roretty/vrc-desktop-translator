"""Read-only resource sampling. GPU numbers are device-wide, not per-process."""
import csv
import io
import os
import subprocess
import threading
import time
from .hardware import NO_WINDOW

def gpu_snapshot(uuid):
    if not uuid.startswith('GPU-'): return {}  # Vulkan/CPU metrics must not show another GPU's usage.
    try:
        output=subprocess.run(['nvidia-smi','-i',uuid,'--query-gpu=memory.used,memory.total,utilization.gpu',
                               '--format=csv,noheader,nounits'],capture_output=True,text=True,
                              timeout=3,creationflags=NO_WINDOW,check=True)
        used,total,util=next(csv.reader(io.StringIO(output.stdout)))
        return {'vram_mb':float(used),'vram_total_mb':float(total),'gpu_percent':float(util)}
    except (OSError,ValueError,subprocess.SubprocessError,StopIteration): return {}

class ResourceMonitor:
    def __init__(self,uuid,callback,asr_uuid=''):
        self.uuid=uuid; self.asr_uuid=asr_uuid; self.callback=callback; self.stop=threading.Event(); self.latest={}
        self.thread=threading.Thread(target=self.run,daemon=True); self.thread.start()

    def run(self):
        import psutil
        root=psutil.Process(os.getpid()); known={}; logical=psutil.cpu_count() or 1
        while not self.stop.is_set():
            data=gpu_snapshot(self.uuid); ram=cpu=0
            if self.asr_uuid:
                asr=data if self.asr_uuid==self.uuid else gpu_snapshot(self.asr_uuid)
                data.update({'asr_'+key:value for key,value in asr.items()})
            try:
                processes=[root,*root.children(recursive=True)]
                active={p.pid for p in processes}
                for process in processes:
                    try:
                        tracked=known.setdefault(process.pid,process)
                        ram+=tracked.memory_info().rss; cpu+=tracked.cpu_percent(None)
                    except psutil.Error: pass
                known={pid:p for pid,p in known.items() if pid in active}
                data.update(ram_mb=ram/1048576,cpu_percent=cpu/logical)
            except psutil.Error: pass
            data['measured_at']=time.time(); self.latest=data
            self.callback(data)
            self.stop.wait(1.5)

    def close(self):
        self.stop.set(); self.thread.join(3.5)
