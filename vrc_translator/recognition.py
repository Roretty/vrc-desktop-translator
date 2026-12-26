"""Resolve ASR language detection before invoking any model-specific translator."""
from dataclasses import dataclass
from .config import LANGUAGES, AUTO_LANGUAGE


@dataclass(frozen=True)
class Recognition:
    text: str
    language: str
    probability: float
    automatic: bool


class UnrecognizedSpeech(ValueError):
    """This audio segment cannot safely be passed to translation."""


def resolve_recognition(text, selected, detected_code, probability):
    automatic = selected == AUTO_LANGUAGE
    if not automatic:
        return Recognition(text, selected, 1.0, False)
    # Whisper reports spoken Chinese as zh; it does not detect a writing system.
    detected_code = detected_code.lower().split('-', 1)[0]
    if detected_code == 'yue':
        detected_code = 'zh'
    language = next((name for name, (code, _) in LANGUAGES.items() if code == detected_code), '')
    if text and not language:
        raise UnrecognizedSpeech(f'自動判定した言語「{detected_code}」は翻訳先リストの対応言語にありません。'
                         '誤判定の場合は聞き取り言語を固定してください。')
    return Recognition(text, language, max(0.0, min(1.0, float(probability))), True)
