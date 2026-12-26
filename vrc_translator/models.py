from __future__ import annotations
import hashlib
import json
import threading
import time
from urllib.parse import quote
from .config import DATA_DIR
from .catalog import VARIANTS, FAMILIES
from .asr_catalog import SPEECH_MODELS

ASR_MODELS = {"base": "base（低遅延）", "small": "small（バランス）",
              "medium": "medium（高精度）", "large-v3-turbo": "large-v3-turbo（上位・高速）",
              "large-v3": "large-v3（最高グレード・VRAM大）"}
ASR_MODELS = {key:f'Whisper {label}' for key,label in ASR_MODELS.items()}
ASR_MODELS.update({key:f'speech.cpp · {row[0]}' for key,row in SPEECH_MODELS.items()})
TRANSLATION_MODELS = FAMILIES
SPECS = {
    "small": ("Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120", None),
    "base": ("Systran/faster-whisper-base", "main", None),
    "qwen3-4b": ("lmstudio-community/Qwen3-4B-Instruct-2507-GGUF", "4edb920b6f14e3b9284d4502a6485103d72cde05", "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"),
    "qwen2.5-3b": ("Qwen/Qwen2.5-3B-Instruct-GGUF", "7dabda4d13d513e3e842b20f0d435c732f172cbe", "qwen2.5-3b-instruct-q4_k_m.gguf"),
}
SPECS.update({v.key: (v.repo, v.revision, v.filename) for v in VARIANTS.values()})
SPECS.update({key: ('sakasegawa/'+row[1], 'main', row[2]) for key,row in SPEECH_MODELS.items()})
SPECS.update({
    'medium': ('Systran/faster-whisper-medium', '08e178d48790749d25932bbc082711ddcfdfbc4f', None),
    'large-v3': ('Systran/faster-whisper-large-v3', 'edaa852ec7e145841d8ffdb056a99866b5f0a478', None),
    'large-v3-turbo': ('mobiuslabsgmbh/faster-whisper-large-v3-turbo', '0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf', None),
})

class Cancelled(Exception):
    pass

def model_dir(key):
    return DATA_DIR / "models" / key

def model_path(key):
    filename = SPECS[key][2]
    return model_dir(key) / filename if filename else model_dir(key)

def ready(key):
    try:
        manifest = json.loads((model_dir(key) / "ready.json").read_text())
        return bool(manifest) and all((model_dir(key) / x["path"]).stat().st_size == x["size"] for x in manifest)
    except (OSError, ValueError, KeyError):
        return False

def matches_manifest(path, meta, cancel):
    size = meta["size"]
    is_lfs = "lfs" in meta
    expected = meta["lfs"]["oid"] if is_lfs else meta["oid"]
    digest = hashlib.sha256() if is_lfs else hashlib.sha1(f"blob {size}\0".encode())
    with path.open("rb") as src:
        while block := src.read(4 * 1024 * 1024):
            if cancel.is_set(): raise Cancelled()
            digest.update(block)
    return digest.hexdigest() == expected

def verify_local(folder, gguf, progress, cancel):
    try:
        files = json.loads((folder / "ready.json").read_text(encoding="utf-8"))
        names = {meta["path"] for meta in files}
        if gguf:
            if names != {gguf}: return False
        else:
            required = {"config.json", "model.bin", "tokenizer.json"}
            vocabulary = {"vocabulary.txt", "vocabulary.json"}
            if not required <= names or not names & vocabulary: return False
            if names - required - vocabulary - {"preprocessor_config.json"}: return False
        if len(files) != len(names): return False
        total = sum(meta["size"] for meta in files)
        done = 0
        for meta in files:
            if cancel.is_set(): raise Cancelled()
            path = folder / meta["path"]
            if path.stat().st_size != meta["size"]: return False
            progress(done * 100 / total, f"{folder.name}: {path.name} を検証中")
            if not matches_manifest(path, meta, cancel): return False
            done += meta["size"]
        return True
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return False

def download(key, progress, cancel: threading.Event):
    """Stream to .part files; hash before commit; inference never downloads."""
    repo, revision, gguf = SPECS[key]
    folder = model_dir(key)
    if verify_local(folder, gguf, progress, cancel):
        progress(100, f"{key}: 使用できます")
        return
    import requests
    folder.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers["User-Agent"] = "VRCDesktopTranslator/1.0"
    progress(0, f"{key}: 配布情報を確認中")
    if revision == "main":
        response = session.get(f"https://huggingface.co/api/models/{repo}", timeout=(10, 30))
        response.raise_for_status(); revision = response.json()["sha"]
    response = session.get(f"https://huggingface.co/api/models/{repo}/tree/{revision}", timeout=(10, 30))
    response.raise_for_status()
    available = {x.get('path') for x in response.json()}
    required = {gguf} if gguf else {"config.json", "model.bin", "tokenizer.json"}
    if not gguf:
        required |= available & {'vocabulary.txt', 'vocabulary.json', 'preprocessor_config.json'}
        if not available & {'vocabulary.txt', 'vocabulary.json'}:
            raise RuntimeError('音声認識モデルの語彙ファイルがありません。')
    files = [x for x in response.json() if x.get("path") in required]
    if {x["path"] for x in files} != required:
        raise RuntimeError("モデルの配布ファイルが不足しています。")
    total, done = sum(x["size"] for x in files), 0
    for meta in files:
        if cancel.is_set(): raise Cancelled()
        name, size = meta["path"], meta["size"]
        target = folder / name
        part = target.with_suffix(target.suffix + ".part")
        if target.exists() and target.stat().st_size == size:
            check_path = target
        else:
            offset = part.stat().st_size if part.exists() else 0
            if offset >= size: offset = 0
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{quote(name)}?download=true"
            with session.get(url, stream=True, headers=headers, timeout=(15, 30)) as response:
                response.raise_for_status()
                if response.status_code != 206: offset = 0
                elif not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                    raise RuntimeError("取得位置を検証できません。再試行してください。")
                with part.open("ab" if offset else "wb") as out:
                    last = 0.0
                    for chunk in response.iter_content(1024 * 1024):
                        if cancel.is_set(): raise Cancelled()
                        out.write(chunk); offset += len(chunk)
                        if time.monotonic() - last > .15:
                            progress((done + offset) * 100 / total,
                                     f"{key}: {(done + offset) / 1e9:.2f} / {total / 1e9:.2f} GB")
                            last = time.monotonic()
            if part.stat().st_size != size:
                raise RuntimeError("取得が途中で終了しました。再試行で再開できます。")
            check_path = part
        progress((done + size) * 100 / total, f"{key}: ファイルを検証中")
        if not matches_manifest(check_path, meta, cancel):
            check_path.rename(check_path.with_name(check_path.name + f".invalid-{int(time.time())}"))
            raise RuntimeError("モデルの検証に失敗しました。再度取得してください。")
        if check_path == part: part.replace(target)
        done += size
    (folder / "ready.json").write_text(json.dumps(files), encoding="utf-8")
    progress(100, f"{key}: 使用できます")
