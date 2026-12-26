import csv
import io
import os
import json
import hashlib
import platform
import re
import subprocess
from dataclasses import dataclass
from .config import RESOURCE_DIR

NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def runtime_environment(runtime, cuda_uuid=None):
    env=os.environ.copy()
    # The child executable needs the bundled MSVC runtime even on a clean PC.
    env['PATH']=os.pathsep.join((str(runtime.parent),str(RESOURCE_DIR/'gpu'),str(RESOURCE_DIR),env.get('PATH','')))
    if cuda_uuid is not None:
        # Translation is a child process; its GPU must not inherit the ASR mask.
        env['CUDA_DEVICE_ORDER']='PCI_BUS_ID'
        env['CUDA_VISIBLE_DEVICES']=cuda_uuid
    return env

@dataclass(frozen=True)
class GPU:
    uuid: str
    name: str
    memory_mb: int
    backend: str = 'cuda'
    device_id: str = 'CUDA0'
    free_mb: int = 0

    @property
    def label(self):
        if self.backend == 'cpu': return f'CPU · {self.name}'
        suffix = 'CUDA' if self.backend == 'cuda' else 'Vulkan / 共有メモリを含む'
        return f"{self.name}  ({self.memory_mb / 1024:.0f} GB · {suffix})"

    @property
    def runtime(self):
        folder = 'llama' if self.backend == 'cuda' else f'llama-{self.backend}'
        return RESOURCE_DIR / folder / 'llama-server.exe'


def cpu_threads(requested=0):
    import psutil
    return requested or min(8,max(1,(psutil.cpu_count(logical=False) or os.cpu_count() or 2)-2))


def parse_vulkan_devices(output):
    devices=[]; occurrences={}
    pattern=r'^\s*(Vulkan\d+): (.+) \((\d+) MiB, (\d+) MiB free\)\s*$'
    for line in output.splitlines():
        match=re.match(pattern,line)
        if not match: continue
        device_id,name,total,free=match.groups()
        # Save identity by name, not the runtime's reorderable adapter number.
        ordinal=occurrences.get(name,0); occurrences[name]=ordinal+1
        identity=hashlib.sha256(name.encode('utf-8')).hexdigest()[:20]
        devices.append(GPU(f'vulkan:{identity}:{ordinal}',name,int(total),'vulkan',device_id,int(free)))
    return devices


def list_vulkan_devices():
    runtime=RESOURCE_DIR/'llama-vulkan/llama-server.exe'
    if not runtime.exists(): return []
    try:
        result=subprocess.run([str(runtime),'--list-devices'],capture_output=True,
            encoding='utf-8',errors='replace',timeout=15,creationflags=NO_WINDOW,check=True,env=runtime_environment(runtime))
        return parse_vulkan_devices(result.stdout)
    except (OSError,ValueError,subprocess.SubprocessError): return []


def system_info():
    import psutil
    info={'cpu':platform.processor() or 'CPU','cores':psutil.cpu_count(logical=False) or 1,
          'threads':psutil.cpu_count() or 1,'ram_gb':round(psutil.virtual_memory().total/2**30,1),'adapters':[]}
    if os.name == 'nt':
        try:
            script="[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; @{cpu=(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name); adapters=@(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name)} | ConvertTo-Json -Compress"
            result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],
                capture_output=True,encoding='utf-8-sig',errors='replace',timeout=12,creationflags=NO_WINDOW,check=True)
            raw=json.loads(result.stdout); info['cpu']=raw['cpu'].strip(); info['adapters']=raw['adapters']
        except (OSError,ValueError,KeyError,subprocess.SubprocessError): pass
    return info


def list_compute_devices(cpu_name='CPU'):
    return [*list_gpus(),*list_vulkan_devices(),GPU('cpu',cpu_name,0,'cpu','none')]


def preferred_device(devices, saved=''):
    existing=next((d for d in devices if d.uuid==saved),None)
    if existing: return existing
    return next((d for d in devices if d.backend=='cuda' and '3050' in d.name),None) or next(
        (d for d in devices if d.backend=='cuda'),None) or next(
        (d for d in devices if d.backend=='vulkan'),devices[-1])


def resolve_device(identity):
    if identity=='cpu': return GPU('cpu','CPU',0,'cpu','none')
    devices=list_vulkan_devices() if identity.startswith('vulkan:') else list_gpus()
    device=next((d for d in devices if d.uuid==identity),None)
    if device is None:
        raise RuntimeError('選択した処理デバイスが見つかりません。「デバイス・GPUを再検出」で、このPCのGPUまたはCPUを選んでください。自動的なCPU退避は行いません。')
    return device


def resolve_asr_device(identity, translation_device):
    if not identity:
        return translation_device if translation_device.backend=='cuda' else resolve_device('cpu')
    if identity!='cpu' and not identity.startswith('GPU-'):
        raise ValueError('音声認識にはCPUまたはNVIDIA GPUを選択してください。')
    return resolve_device(identity)

def list_gpus():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=uuid,name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW, check=True)
        return [GPU(a.strip(), b.strip(), int(c.strip())) for a, b, c in csv.reader(io.StringIO(result.stdout))]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []

def vrchat_pid():
    result = subprocess.run(["tasklist", "/FI", "IMAGENAME eq VRChat.exe", "/FO", "CSV", "/NH"],
                            capture_output=True, timeout=5, creationflags=NO_WINDOW)
    for row in csv.reader(io.StringIO(result.stdout.decode("mbcs", errors="replace"))):
        if len(row) > 1 and row[0].lower() == "vrchat.exe":
            return int(row[1])
    return None
