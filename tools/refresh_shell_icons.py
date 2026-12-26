"""Notify Windows about changed application items without clearing global caches."""
import ctypes
from pathlib import Path
import sys


def refresh(paths):
    notify=ctypes.windll.shell32.SHChangeNotify
    notify.argtypes=[ctypes.c_long,ctypes.c_uint,ctypes.c_void_p,ctypes.c_void_p]
    notify.restype=None
    parents=set()
    for item in paths:
        path=Path(item).resolve()
        if not path.exists(): raise FileNotFoundError(path)
        # SHCNE_UPDATEITEM, SHCNF_PATHW | SHCNF_FLUSH.
        notify(0x2000,0x1005,ctypes.c_wchar_p(str(path)),None)
        parents.add(path.parent)
    for parent in parents:
        notify(0x1000,0x1005,ctypes.c_wchar_p(str(parent)),None)
    print(f'Notified Windows: {len(paths)} items, {len(parents)} folders')


if __name__=='__main__': refresh(sys.argv[1:])
