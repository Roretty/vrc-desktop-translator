from hashlib import file_digest
from pathlib import Path
from zipfile import ZipFile
import shutil

import requests

ROOT = Path(__file__).resolve().parents[1]
NAME = "speech-0.20.0-windows-x64-vulkan.zip"
URL = f"https://github.com/nyosegawa/speech.cpp/releases/download/v0.20.0/{NAME}"
SHA256 = "cf375bfb105aa46ec982c041cd03826d7ff8aff98e31d2cc5cb103bafa3f30c2"

def prepare():
    archive = ROOT / "work" / NAME
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.is_file():
        partial = archive.with_suffix(".part")
        with requests.get(URL, stream=True, timeout=(15, 60)) as response:
            response.raise_for_status()
            with partial.open("wb") as output:
                for chunk in response.iter_content(1024 * 1024):
                    output.write(chunk)
        partial.replace(archive)
    with archive.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != SHA256:
            raise RuntimeError("speech.cpp archive hash mismatch")
    runtime = ROOT / "work/runtime/speech"
    runtime.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as zipped:
        for name in zipped.namelist():
            filename = Path(name).name
            if filename == "speech.exe" or filename.endswith(".dll"):
                with zipped.open(name) as source, (runtime / filename).open("wb") as output:
                    shutil.copyfileobj(source, output)

if __name__ == "__main__":
    prepare()
