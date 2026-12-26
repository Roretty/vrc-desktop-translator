"""Local PP-OCRv5 recognition on a selected Windows graphics adapter."""
import ctypes as ct
from ctypes import wintypes as wt
import uuid

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from .config import RESOURCE_DIR


class AdapterDescription(ct.Structure):
    _fields_ = [('name', ct.c_wchar * 128), ('vendor', wt.UINT), ('device', wt.UINT),
                ('subsystem', wt.UINT), ('revision', wt.UINT), ('video_memory', ct.c_size_t),
                ('system_memory', ct.c_size_t), ('shared_memory', ct.c_size_t),
                ('luid', ct.c_ulonglong), ('flags', wt.UINT)]


def _method(obj, index, result, *arguments):
    vtable = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p)))[0]
    return ct.WINFUNCTYPE(result, ct.c_void_p, *arguments)(vtable[index])


def graphics_adapters():
    """Return (DirectML device index, name) in DXGI enumeration order."""
    try:
        create = ct.windll.dxgi.CreateDXGIFactory1
    except (AttributeError, OSError):
        return []
    iid = (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
    factory = ct.c_void_p()
    if create(ct.byref(iid), ct.byref(factory)) < 0:
        return []
    adapters = []
    try:
        enum = _method(factory, 12, ct.c_long, wt.UINT, ct.POINTER(ct.c_void_p))
        for index in range(32):
            adapter = ct.c_void_p()
            if enum(factory, index, ct.byref(adapter)) != 0:
                break
            try:
                desc = AdapterDescription()
                if _method(adapter, 10, ct.c_long, ct.POINTER(AdapterDescription))(adapter, ct.byref(desc)) == 0 and not desc.flags & 2:
                    adapters.append((index, desc.name))
            finally:
                _method(adapter, 2, wt.ULONG)(adapter)
    finally:
        _method(factory, 2, wt.ULONG)(factory)
    return adapters


def pick_adapter(adapters, selected):
    if selected == 'auto':
        if not adapters:
            raise RuntimeError('利用できるGPUがありません。')
        return next(((i, name) for i, name in adapters if 'RTX 3050' in name), adapters[0])
    for index, name in adapters:
        if name == selected:
            return index, name
    raise RuntimeError(f'{selected} が見つかりません。')


def decode(scores, characters):
    best = np.argmax(scores, axis=1)
    keep = (best != 0) & np.r_[True, best[1:] != best[:-1]]
    return ''.join(characters[i] for i in best[keep]), float(scores[np.flatnonzero(keep), best[keep]].mean()) if keep.any() else 0.0


class PaddleOCR:
    def __init__(self, selected, *, cpu=False):
        import onnxruntime as ort

        model = RESOURCE_DIR / 'ocr' / 'ch_PP-OCRv5_rec_mobile.onnx'
        if not model.is_file():
            raise RuntimeError('PP-OCRv5モデルが見つかりません。')
        options = ort.SessionOptions()
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.intra_op_num_threads = 2
        if cpu:
            self.name = 'CPU'
            providers = ['CPUExecutionProvider']
        else:
            if 'DmlExecutionProvider' not in ort.get_available_providers():
                raise RuntimeError('DirectMLが利用できません。')
            index, self.name = pick_adapter(graphics_adapters(), selected)
            providers = [('DmlExecutionProvider', {'device_id': str(index)}), 'CPUExecutionProvider']
        self.session = ort.InferenceSession(str(model), sess_options=options, providers=providers)
        if not cpu and 'DmlExecutionProvider' not in self.session.get_providers():
            raise RuntimeError(f'{self.name} でOCRを開始できません。')
        self.session.disable_fallback()
        self.input_name = self.session.get_inputs()[0].name
        self.characters = ['', *self.session.get_modelmeta().custom_metadata_map['character'].splitlines(), ' ']

    def read(self, gray):
        # A low threshold on inverted luminance defines line boundaries.
        ink = gray < 135
        active = np.where(ink.sum(axis=1) >= 2)[0]
        if not active.size:
            return ''
        lines = np.split(active, np.where(np.diff(active) >= 6)[0] + 1)
        output = []
        for rows in lines:
            if rows.size < 5:
                continue
            columns = np.where(ink[rows[0]:rows[-1]+1].any(axis=0))[0]
            y0, y1 = max(rows[0]-3, 0), rows[-1]+4
            array = np.ascontiguousarray(gray[y0:y1, max(columns[0]-4, 0):columns[-1]+5])
            h, w = array.shape
            image = QImage(array.data, w, h, w, QImage.Format.Format_Grayscale8)
            width = min(1536, max(1, round(48*w/h)))
            resized = image.scaled(width, 48, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            values = np.frombuffer(resized.constBits(), np.uint8).reshape(48, resized.bytesPerLine())[:, :width]
            tensor = np.zeros((1, 3, 48, max(320, width)), np.float32)
            tensor[0, :, :, :width] = values.astype(np.float32) / 127.5 - 1
            text, confidence = decode(self.session.run(None, {self.input_name: tensor})[0][0], self.characters)
            if text.strip() and confidence >= .50:
                output.append(text.strip())
        return ' '.join(output)
