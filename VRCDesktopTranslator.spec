from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata
from pathlib import Path

root = Path(SPECPATH)
datas = collect_data_files('faster_whisper') + copy_metadata('faster-whisper')
datas += [(str(root / 'vrc_translator/chatbox_ocr.ps1'), '.')]
datas += [(str(root / 'work/runtime/ocr'), 'ocr')]
datas += [(str(root / 'work/runtime/speech'), 'speech')]
openvr_binaries = [(path, dest) for path,dest in collect_dynamic_libs('openvr') if path.endswith('_64.dll')]
datas += [(str(root / 'work/runtime/llama'), 'llama'),
          (str(root / 'assets/fonts'), 'fonts'),
          (str(root / 'assets/ui'), 'ui'),
          (str(root / 'work/runtime/llama-cpu'), 'llama-cpu'),
          (str(root / 'work/runtime/llama-vulkan'), 'llama-vulkan'),
          (str(root / 'work/runtime/plamo-runtime'), 'plamo-runtime'),
          (str(root / 'work/runtime/gpu'), 'gpu'),
          (str(root / 'work/runtime/audio'), 'audio'),
          (str(root / 'work/runtime/licenses'), 'licenses'),
          (str(root / 'assets/app.ico'), '.')]
a = Analysis(['run.py'], pathex=[str(root)],
    binaries=collect_dynamic_libs('ctranslate2') + collect_dynamic_libs('onnxruntime') + openvr_binaries,
    datas=datas, hiddenimports=['scipy.signal', 'pyaudiowpatch', 'pkg_resources'],
    excludes=['torch', 'transformers', 'tkinter', 'matplotlib', 'IPython', 'pytest'],
    noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='VRCDesktopTranslator',
    console=False, icon=str(root / 'assets/app.ico'),
    version=str(root / 'version.txt'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='VRCDesktopTranslator')
