"""Verify ICO export, embedded PE resources and the bundled Qt icon agree."""
from pathlib import Path
import hashlib
import json
import struct
import pefile
from PIL import Image

root=Path(__file__).resolve().parents[1]
build=root/'work/dist/VRCDesktopTranslator'
icon_path=root/'assets/app.ico'
raw=icon_path.read_bytes()
reserved,kind,count=struct.unpack_from('<HHH',raw)
assert (reserved,kind,count)==(0,1,7)
expected=set()
for index in range(count):
    _,_,_,_,_,_,length,offset=struct.unpack_from('<BBBBHHII',raw,6+16*index)
    expected.add(hashlib.sha256(raw[offset:offset+length]).hexdigest())
pe=pefile.PE(str(build/'VRCDesktopTranslator.exe'))
embedded=set()
for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries:
    if entry.id!=3: continue  # RT_ICON
    for item in entry.directory.entries:
        for language in item.directory.entries:
            data=language.data.struct
            embedded.add(hashlib.sha256(pe.get_data(data.OffsetToData,data.Size)).hexdigest())
pe.close()
assert expected<=embedded,'Executable icon differs from approved export'
assert (build/'_internal/app.ico').read_bytes()==raw,'Qt icon differs from executable icon'
with Image.open(icon_path) as image:
    sizes=sorted([list(size) for size in image.ico.sizes()])
report={'success':True,'sizes':sizes,'embedded_icon_count':len(expected),
        'exe_and_qt_icon_match':True,'icon_sha256':hashlib.sha256(raw).hexdigest()}
destination=root/'work/icon-1.6.1.json'
destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
