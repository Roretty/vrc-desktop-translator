"""Speech.cpp model choices and deterministic per-input language routing."""
from .config import AUTO_LANGUAGE, LANGUAGES

QWEN = frozenset("de en es fr id it ja ko pt ru th vi zh".split())
COHERE = frozenset("de en es fr it ja ko pt vi zh".split())
PARAKEET = frozenset("de en es fr it pt ru".split())
JAPANESE = frozenset(("ja",))

# Label, upstream repository, upstream filename, supported application languages,
# and whether the worker returns a detected language when no language is forced.
SPEECH_MODELS = {
    "qwen3-asr-0.6b": ("Qwen3-ASR 0.6B", "Qwen3-ASR-0.6B-GGUF", "Qwen3-ASR-0.6B-Q8_0.gguf", QWEN, True),
    "qwen3-asr-1.7b": ("Qwen3-ASR 1.7B", "Qwen3-ASR-1.7B-GGUF", "Qwen3-ASR-1.7B-Q8_0.gguf", QWEN, True),
    "cohere-transcribe-2.0-q4_k": ("Cohere Transcribe 2.0 · Q4_K", "cohere-transcribe-2.0-GGUF", "cohere-transcribe-2.1B-v2.0-Q4_K.gguf", COHERE, False),
    "cohere-transcribe-2.0": ("Cohere Transcribe 2.0 · Q8_0", "cohere-transcribe-2.0-GGUF", "cohere-transcribe-2.1B-v2.0-Q8_0.gguf", COHERE, False),
    "cohere-transcribe-2.0-nano": ("Cohere Transcribe 2.0 Nano", "cohere-transcribe-2.0-nano-GGUF", "cohere-transcribe-456M-v2.0-Q8_0.gguf", COHERE, False),
    "parakeet-tdt-0.6b-v3": ("Parakeet v3", "parakeet-tdt-0.6b-v3-GGUF", "parakeet-tdt-0.6B-v3-Q8_0.gguf", PARAKEET, False),
    "parakeet-tdt_ctc-0.6b-ja-dialogue": ("Parakeet ja dialogue", "parakeet-tdt_ctc-0.6b-ja-dialogue-GGUF", "parakeet-tdt_ctc-0.6B-ja-dialogue-Q8_0.gguf", JAPANESE, False),
    "kanaria-v1.0": ("Kanaria", "kanaria-GGUF", "Kanaria-262M-v1.0-Q8_0.gguf", JAPANESE, False),
    "klab-asr-v1.0": ("KLab-ASR（非商用）", "KLab-ASR-v1.0-GGUF", "KLab-ASR-613M-v1.0-Q8_0.gguf", JAPANESE, False),
}


def supports(model, language):
    if model not in SPEECH_MODELS:
        return True
    _, _, _, codes, automatic = SPEECH_MODELS[model]
    return automatic if language == AUTO_LANGUAGE else LANGUAGES[language][0] in codes


def select_model(config, direction, language):
    model = config.speaker_asr_model if direction == 'incoming' and config.speaker_asr_separate else config.asr_model
    if supports(model, language):
        return model, False
    if not supports(config.fallback_asr_model, language):
        raise ValueError(f'選択モデルと予備モデルは「{language}」に対応していません。')
    return config.fallback_asr_model, True


def active_models(config):
    result = set()
    for enabled, direction, language in (
        (config.outgoing_enabled,'outgoing',config.mic_language),
        (config.incoming_enabled,'incoming',config.incoming_language),
    ):
        if enabled:
            result.add(select_model(config,direction,language)[0])
    return sorted(result)
