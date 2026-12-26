"""Read Shell's file icons for this application; no desktop capture or UI input."""
import json
import sys
from pathlib import Path
from PySide6.QtCore import QFileInfo
from PySide6.QtWidgets import QApplication,QFileIconProvider
from PySide6.QtGui import QIcon

root=Path(__file__).resolve().parents[1]
out=root/'work'/sys.argv[1]; out.mkdir(parents=True,exist_ok=True)
app=QApplication([]); provider=QFileIconProvider()
if len(sys.argv)!=4: raise SystemExit('Usage: inspect_shell_icons.py OUTPUT_NAME EXE SHORTCUT')
paths={'exe':Path(sys.argv[2]),'shortcut':Path(sys.argv[3])}
for name,path in paths.items():
    if path.exists(): provider.icon(QFileInfo(str(path))).pixmap(64,64).save(str(out/f'{name}.png'))
QIcon(str(root/'assets/app.ico')).pixmap(64,64).save(str(out/'approved.png'))
print(json.dumps({'directory':str(out),'files':[p.name for p in out.glob('*.png')]}))
