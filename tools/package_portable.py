"""Clean portable release: never includes personal data, models, or logs."""
from pathlib import Path
import sys
import zipfile

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from vrc_translator import __version__
build=root/'work/dist/VRCDesktopTranslator'
destination=root/f'outputs/VRCDesktopTranslator-{__version__}-portable.zip'
prefix=Path('VRCDesktopTranslator')
with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
    for file in build.rglob('*'):
        if not file.is_file(): continue
        relative=file.relative_to(build)
        if relative.parts[0] in ('data','benchmarks'): continue
        archive.write(file,prefix/relative)
    for source in (root/'README.md',root/'outputs/はじめに.txt',root/'outputs/動作確認.md',root/'モデル比較.md'):
        archive.write(source,prefix/source.name)
with zipfile.ZipFile(destination) as archive:
    assert not any('/data/' in name or '/benchmarks/' in name for name in archive.namelist())
    bad=archive.testzip()
    if bad: raise RuntimeError('Archive CRC mismatch: '+bad)
print(destination)
