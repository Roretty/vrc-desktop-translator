"""Fetch the pinned RapidOCR export used by the offline chat OCR runtime."""
import hashlib
from pathlib import Path

import requests


MODEL = 'ch_PP-OCRv5_rec_mobile.onnx'
URL = f'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/{MODEL}'
SHA256 = '5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5'


def main():
    dest = Path(__file__).resolve().parents[1] / 'work/runtime/ocr' / MODEL
    if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == SHA256:
        return
    response = requests.get(URL, timeout=(10, 60))
    response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest() != SHA256:
        raise ValueError('The downloaded PP-OCRv5 model did not pass integrity verification')
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_suffix('.download')
    temporary.write_bytes(response.content)
    temporary.replace(dest)


if __name__ == '__main__':
    main()
