"""Build-time only: fetch verified llama.cpp and assemble portable native runtime."""
from pathlib import Path
import hashlib
import importlib.metadata
import shutil
import sys
import zipfile
import requests

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / 'work'
RUNTIME = WORK / 'runtime'
URL = 'https://github.com/ggml-org/llama.cpp/releases/download/b11223/llama-b11223-bin-win-cuda-12.4-x64.zip'
SHA256 = '469c7fe904021e825369a4567ead94a4bf08784d319947512c0242dbea0c3aca'

PORTABLE_RUNTIMES = {
    'cpu': 'ce7449915ae43a574e0bd6fbe70a9722e57e901fd9e318a4338fbbf0872ad6d3',
    'vulkan': 'b450e71cfb2204955db784590af51b3f81fbc3bde0c5687f7a85c89edc977fd4',
}

def prepare_portable():
    for backend, digest in PORTABLE_RUNTIMES.items():
        filename = f'llama-b11223-bin-win-{backend}-x64.zip'
        archive = WORK / filename
        if not archive.exists():
            partial = archive.with_suffix('.part')
            with requests.get('https://github.com/ggml-org/llama.cpp/releases/download/b11223/' + filename,
                              stream=True, timeout=(15,60)) as response:
                response.raise_for_status()
                with partial.open('wb') as output:
                    for block in response.iter_content(1024*1024): output.write(block)
            with partial.open('rb') as file:
                if hashlib.file_digest(file,'sha256').hexdigest() != digest:
                    raise RuntimeError(f'{backend} archive hash mismatch')
            partial.replace(archive)
        with archive.open('rb') as file:
            if hashlib.file_digest(file,'sha256').hexdigest() != digest:
                raise RuntimeError(f'{backend} archive hash mismatch')
        target = RUNTIME / f'llama-{backend}'; target.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(archive) as zipped:
            for name in zipped.namelist():
                basename = Path(name).name
                if basename.endswith('.dll') or basename == 'llama-server.exe' or basename.startswith('LICENSE'):
                    with zipped.open(name) as source, (target / basename).open('wb') as dest:
                        shutil.copyfileobj(source,dest)
        print(f'{backend}: official b11223 archive verified')

def prepare_plamo(backends=('cpu','vulkan')):
    release = 'b13407'
    builds = {
        'cpu': ('cpu', 'b7b6f662e356df2e35a6ed129361c509f5e79b552aad1f8afe55c6d38160cba1'),
        'vulkan': ('vulkan', '122068b208c132cce6fc75c0a4f027e0079c991c144185195a428619d872c488'),
    }
    for backend in backends:
        build, expected = builds[backend]
        archive = WORK / f'plamo-{build}.zip'
        if not archive.exists():
            filename = f'llama-{release}-bin-win-{build}-x64.zip'
            url = f'https://github.com/ggml-org/llama.cpp/releases/download/{release}/{filename}'
            staged = archive.with_suffix('.part')
            with requests.get(url, stream=True, timeout=(15,60)) as response:
                response.raise_for_status()
                with staged.open('wb') as output:
                    for chunk in response.iter_content(1024*1024):
                        output.write(chunk)
            staged.replace(archive)
        with archive.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest() != expected:
                raise RuntimeError(f'PLaMo {backend} archive hash mismatch')
        target = RUNTIME / 'plamo-runtime' / backend
        target.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(archive) as zipped:
            for name in zipped.namelist():
                basename = Path(name).name
                if basename.endswith('.dll') or basename == 'llama-server.exe' or basename.startswith('LICENSE'):
                    with zipped.open(name) as source, (target / basename).open('wb') as dest:
                        shutil.copyfileobj(source,dest)
        print(f'PLaMo {backend}: official {release} archive verified')

def prepare():
    prepare_portable()
    prepare_plamo()
    for name in ('llama', 'gpu', 'audio', 'licenses'): (RUNTIME / name).mkdir(parents=True, exist_ok=True)
    archive = WORK / 'llama-b11223.zip'
    if not archive.exists():
        with requests.get(URL, stream=True, timeout=(15, 60)) as response:
            response.raise_for_status()
            with archive.open('wb') as out:
                for block in response.iter_content(1024*1024): out.write(block)
    with archive.open('rb') as file:
        if hashlib.file_digest(file, 'sha256').hexdigest() != SHA256:
            raise RuntimeError('llama.cpp archive hash mismatch')
    with zipfile.ZipFile(archive) as zipped:
        for name in zipped.namelist():
            basename = Path(name).name
            if basename.endswith('.dll') or basename == 'llama-server.exe' or basename.startswith('LICENSE'):
                with zipped.open(name) as source, (RUNTIME / 'llama' / basename).open('wb') as dest:
                    shutil.copyfileobj(source, dest)
    import nvidia
    base = Path(next(iter(nvidia.__path__)))
    for file in base.rglob('*.dll'): shutil.copy2(file, RUNTIME / 'gpu' / file.name)
    shutil.copy2(WORK / 'audio-bridge/AudioBridge.exe', RUNTIME / 'audio/AudioBridge.exe')
    for dist in importlib.metadata.distributions():
        for file in dist.files or []:
            if any(word in str(file).lower() for word in ('license', 'copying')):
                path = Path(dist.locate_file(file))
                if path.is_file() and path.stat().st_size < 5_000_000:
                    target = RUNTIME / 'licenses' / dist.metadata['Name'] / str(file).replace('/', '_').replace('\\', '_')
                    target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(path, target)
    urls = {
        'llama.cpp-MIT.txt': 'https://raw.githubusercontent.com/ggml-org/llama.cpp/b11223/LICENSE',
        'NAudio-MIT.txt': 'https://raw.githubusercontent.com/naudio/NAudio/main/LICENSE',
        'Qwen3-4B-Apache2.txt': 'https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507/raw/main/LICENSE',
        'Qwen3.5-Apache2.txt': 'https://huggingface.co/Qwen/Qwen3.5-9B/raw/c202236235762e1c871ad0ccb60c8ee5ba337b9a/LICENSE',
        'Hy-MT2-Apache2.txt': 'https://huggingface.co/tencent/Hy-MT2-1.8B/raw/9a341cd1b679d3efd23b46e847b01745a71ed792/LICENSE.txt',
        'Gemma-Terms.html': 'https://ai.google.dev/gemma/terms',
        'Qwen2.5-3B-LICENSE.txt': 'https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/raw/7dabda4d13d513e3e842b20f0d435c732f172cbe/LICENSE',
        'Qt-LGPL-3.0.txt': 'https://raw.githubusercontent.com/qt/qtbase/v6.8.3/LICENSES/LGPL-3.0-only.txt',
        'Qt-GPL-3.0.txt': 'https://raw.githubusercontent.com/qt/qtbase/v6.8.3/LICENSES/GPL-3.0-only.txt',
        'Python-3.12-LICENSE.txt': 'https://raw.githubusercontent.com/python/cpython/3.12/LICENSE',
    }
    for name, url in urls.items():
        dest = RUNTIME / 'licenses' / name
        if not dest.exists():
            response = requests.get(url, timeout=30); response.raise_for_status(); dest.write_bytes(response.content)
    from prepare_icon import prepare_icon
    prepare_icon()

if __name__ == '__main__': prepare()
