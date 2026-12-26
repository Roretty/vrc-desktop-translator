from pathlib import Path
import zipfile
root = Path(__file__).resolve().parents[1]
with zipfile.ZipFile(root / 'outputs/VRCDesktopTranslator-source.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
    for folder in ('vrc_translator', 'native', 'tools', 'assets', 'tests'):
        for file in (root / folder).rglob('*'):
            if file.is_file() and not any(x in file.parts for x in ('__pycache__', 'bin', 'obj')):
                archive.write(file, file.relative_to(root))
    for name in ('run.py', 'README.md', 'モデル比較.md', 'requirements.txt', 'requirements-build.txt', 'build.ps1', 'VRCDesktopTranslator.spec', 'version.txt', '.gitignore'):
        archive.write(root / name, name)
