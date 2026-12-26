"""Export the approved PNG into Windows ICO sizes without redesigning the image."""
from pathlib import Path
import shutil
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
SIZES=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)]


def prepare_icon():
    source=ROOT/'assets/app.png'
    destination=ROOT/'assets/app.ico'
    with Image.open(source) as image:
        image.save(destination,format='ICO',sizes=SIZES)
    with Image.open(destination) as icon:
        if icon.ico.sizes()!=set(SIZES): raise RuntimeError('Missing Windows icon size')
    runtime=ROOT/'work/runtime'; runtime.mkdir(parents=True,exist_ok=True)
    shutil.copy2(destination,runtime/'app.ico')
    print('Windows ICO sizes verified: '+', '.join(str(size[0]) for size in SIZES))


if __name__=='__main__': prepare_icon()
