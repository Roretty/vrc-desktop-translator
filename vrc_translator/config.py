from __future__ import annotations
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("VRC_TRANSLATOR_DATA", str(ROOT / ("data" if FROZEN else "work/data"))))
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", ROOT / "work/runtime"))
CONFIG_FILE = DATA_DIR / "settings.json"
LANGUAGES = {
    "日本語": ("ja", "Japanese"), "中国語（簡体字）": ("zh", "Simplified Chinese"),
    "中国語（繁体字）": ("zh", "Traditional Chinese"), "英語": ("en", "English"),
    "韓国語": ("ko", "Korean"), "フランス語": ("fr", "French"),
    "ドイツ語": ("de", "German"), "スペイン語": ("es", "Spanish"),
    "ポルトガル語": ("pt", "Portuguese"), "ロシア語": ("ru", "Russian"),
    "イタリア語": ("it", "Italian"), "タイ語": ("th", "Thai"),
    "ベトナム語": ("vi", "Vietnamese"), "インドネシア語": ("id", "Indonesian"),
}
AUTO_LANGUAGE = '自動判定'
LISTEN_LANGUAGES = [AUTO_LANGUAGE, *LANGUAGES]

@dataclass
class AppConfig:
    mic_device: str = ""
    loopback_device: str = ""
    gpu_uuid: str = ""
    asr_gpu_uuid: str = ""  # Empty preserves the pre-1.5 choice until first save.
    asr_model: str = "base"
    speaker_asr_separate: bool = False
    speaker_asr_model: str = "base"
    fallback_asr_model: str = "base"
    translation_model: str = "hy-mt3-1.8b-q4_k_m"
    cpu_threads: int = 0
    capture_mode: str = "process"
    incoming_enabled: bool = True
    outgoing_enabled: bool = True
    incoming_language: str = "中国語（簡体字）"
    subtitle_language: str = "日本語"
    mic_language: str = "日本語"
    chat_language: str = "中国語（簡体字）"
    chat_language_2: str = ""
    chat_language_3: str = ""
    context_size: int = 1536
    max_output_tokens: int = 192
    gpu_layers: int = -1
    allow_cpu_offload: bool = False
    max_cpu_layers: int = 4
    vram_margin_mb: int = 320
    auto_quant: bool = True
    vad_threshold: float = 0.009
    incoming_vad_threshold: float = 0.009
    silence_ms: int = 650
    max_speech_s: int = 3
    sentence_boundaries: bool = True
    osc_enabled: bool = False
    osc_port: int = 9000
    subtitle_enabled: bool = True
    chatbox_ocr_enabled: bool = False
    chatbox_ocr_device: str = "auto"
    chatbox_ocr_fallback: bool = True
    steamvr_voice_subtitles: bool = False
    steamvr_chat_subtitles: bool = False
    chatbox_ocr_source: str = "英語"
    chatbox_ocr_target: str = "日本語"
    subtitle_show_source: bool = False
    subtitle_show_translation: bool = True
    subtitle_show_languages: bool = False
    subtitle_history_count: int = 4
    subtitle_font_size: int = 28
    subtitle_width: int = 1000
    subtitle_height: int = 0  # 0 = automatic; edge dragging saves a fixed height.
    subtitle_seconds: int = 15
    subtitle_background_opacity: int = 92
    subtitle_x: int = -1
    subtitle_y: int = -1
    glossary_enabled: bool = True
    sidebar_collapsed: bool = False
    main_on_top: bool = False
    api_enabled: bool = False
    api_autostart: bool = False
    api_host: str = '127.0.0.1'
    api_port: int = 8765
    api_allow_lan: bool = False
    api_key: str = ''
    api_model: str = 'current'
    api_profile: str = 'general'
    api_concurrency: int = 4
    api_queue_size: int = 64
    api_timeout: int = 30
    api_max_chars: int = 6000
    api_max_bytes: int = 65536
    api_cache_enabled: bool = True
    api_cache_mb: int = 64
    api_cache_ttl: int = 2592000
    api_log_text: bool = False

    @classmethod
    def load(cls):
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            # Older releases used one threshold for both capture directions.
            raw.setdefault('incoming_vad_threshold',raw.get('vad_threshold',.009))
            obj = cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__})
            obj.validate()
            return obj
        except (OSError, ValueError, TypeError):
            return cls()

    def validate(self):
        from .models import ASR_MODELS
        if (not isinstance(self.speaker_asr_separate,bool) or any(
            key not in ASR_MODELS for key in (self.asr_model,self.speaker_asr_model,self.fallback_asr_model)
        )):
            raise ValueError('音声認識モデルの設定を確認してください。')
        self.validate_api()
        if not isinstance(self.sentence_boundaries,bool):
            raise ValueError('文末に合わせて翻訳の設定を確認してください。')
        if not isinstance(self.subtitle_background_opacity,int) or not 0 <= self.subtitle_background_opacity <= 100:
            raise ValueError('字幕の背景の濃さは0〜100%にしてください。')
        if not isinstance(self.asr_gpu_uuid,str) or (self.asr_gpu_uuid and self.asr_gpu_uuid!='cpu' and not self.asr_gpu_uuid.startswith('GPU-')):
            raise ValueError('音声認識に使うCPU/GPUを選択してください。')
        if not isinstance(self.cpu_threads,int) or not 0 <= self.cpu_threads <= 64:
            raise ValueError('CPUスレッド数は0（自動）〜64にしてください。')
        if not isinstance(self.subtitle_height,int) or not 0 <= self.subtitle_height <= 4320:
            raise ValueError('字幕の高さは0（自動）〜4320にしてください。')
        if self.incoming_language not in LISTEN_LANGUAGES:
            raise ValueError('聞き取り言語の選択を確認してください。')
        for field in ("subtitle_language", "mic_language", "chat_language", "chatbox_ocr_source", "chatbox_ocr_target"):
            if getattr(self, field) not in LANGUAGES:
                raise ValueError("言語の選択を確認してください。")
        for field in ('chat_language_2', 'chat_language_3'):
            if getattr(self, field) and getattr(self, field) not in LANGUAGES:
                raise ValueError('追加の翻訳先を確認してください。')
        if not 768 <= self.context_size <= 4096 or not 64 <= self.max_output_tokens <= 512:
            raise ValueError('コンテキスト・出力上限が範囲外です。')
        if not -1 <= self.gpu_layers <= 999 or not 0 <= self.max_cpu_layers <= 8:
            raise ValueError('GPU/CPUレイヤー設定が範囲外です。')
        if not 256 <= self.vram_margin_mb <= 2048:
            raise ValueError('VRAMの余裕は256〜2048MBにしてください。')
        if not 0.001 <= self.vad_threshold <= 0.3 or not 250 <= self.silence_ms <= 2000:
            raise ValueError("音声区切りの設定が範囲外です。")
        if not .001 <= self.incoming_vad_threshold <= .3:
            raise ValueError('スピーカー感度の設定が範囲外です。')
        if not 1 <= self.max_speech_s <= 20:
            raise ValueError('連続音声を区切る秒数は1〜20秒にしてください。')
        if not 1024 <= self.osc_port <= 65535:
            raise ValueError("OSCポートは1024〜65535で設定してください。")
        if not isinstance(self.subtitle_history_count, int) or not 1 <= self.subtitle_history_count <= 10:
            raise ValueError('字幕に残す会話数は1〜10件にしてください。')

    def validate_api(self):
        import ipaddress
        from .catalog import VARIANTS,FAMILIES
        for key in ('api_enabled','api_autostart','api_allow_lan','api_cache_enabled','api_log_text'):
            if not isinstance(getattr(self,key),bool): raise ValueError('翻訳APIのスイッチ設定を確認してください。')
        try: address=ipaddress.ip_address(self.api_host)
        except ValueError: raise ValueError('バインドアドレスはIPv4アドレスで指定してください。')
        if address.version!=4: raise ValueError('この版のAPIはIPv4に対応しています。')
        if not address.is_loopback and not self.api_allow_lan: raise ValueError('LANで公開するには「LAN公開を許可」をオンにしてください。')
        if not isinstance(self.api_key,str) or len(self.api_key)>256 or any(ord(c)<33 or ord(c)>126 for c in self.api_key):
            raise ValueError('APIキーは空、または256文字以内の半角英数記号です。')
        if not address.is_loopback and not self.api_key: raise ValueError('LAN公開にはAPIキーが必要です。')
        for key,low,high in [('api_port',1024,65535),('api_concurrency',1,16),('api_queue_size',8,256),
                ('api_timeout',2,180),('api_max_chars',64,32000),('api_max_bytes',1024,1048576),
                ('api_cache_mb',1,2048),('api_cache_ttl',60,31536000)]:
            value=getattr(self,key)
            if not isinstance(value,int) or isinstance(value,bool) or not low<=value<=high: raise ValueError('翻訳APIの数値設定が範囲外です: '+key)
        if self.api_model not in ('current',*VARIANTS,*FAMILIES): raise ValueError('API用モデルの選択を確認してください。')
        if not isinstance(self.api_profile,str) or not self.api_profile or len(self.api_profile)>48: raise ValueError('APIプロファイルを選択してください。')

    def chat_targets(self):
        return list(dict.fromkeys(x for x in (self.chat_language, self.chat_language_2, self.chat_language_3) if x))

    def save(self):
        self.validate()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        temporary = CONFIG_FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(CONFIG_FILE)
