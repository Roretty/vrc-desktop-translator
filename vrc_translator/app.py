from __future__ import annotations
import multiprocessing as mp
import os
import queue
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QUrl, QLockFile
from PySide6.QtGui import QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget, QScrollArea,
    QDialog, QGridLayout, QSizePolicy)
from .audio import SpeechCapture, list_devices
from .config import AppConfig, DATA_DIR, RESOURCE_DIR, LANGUAGES, LISTEN_LANGUAGES, AUTO_LANGUAGE
from .engine import worker_main
from .hardware import GPU, list_compute_devices, system_info, preferred_device, vrchat_pid
from .models import ASR_MODELS, TRANSLATION_MODELS, ready, download, Cancelled
from .catalog import VARIANTS, DEFAULTS, variants_for
from .messages import format_translations
from .osc import VRChatOSC
from .subtitle import SubtitleWindow
from .chat_ui import ConversationLog, STYLE
from .interface import Switch, install_shell
from .theme import load_fonts, style_choices
from .slider_ui import OpacityControl, SensitivityControl
from .shared_queue import SharedQueue,ServiceError
from .asr_catalog import active_models, select_model
from .api_ui import ApiPage
from . import __version__

SUBTITLE_FIELDS = ('subtitle_font_size','subtitle_width','subtitle_seconds','subtitle_show_source',
                   'subtitle_show_translation','subtitle_show_languages','subtitle_history_count','subtitle_height',
                   'subtitle_background_opacity')
SENSITIVITY_FIELDS={'outgoing':'vad_threshold','incoming':'incoming_vad_threshold'}

def combo(values, current=None):
    widget = QComboBox()
    for key, label in (values.items() if isinstance(values, dict) else ((v, v) for v in values)):
        widget.addItem(label, key)
    index = widget.findData(current)
    if index >= 0: widget.setCurrentIndex(index)
    return widget

def spin(value, low, high):
    widget = QSpinBox(); widget.setRange(low, high); widget.setValue(value); return widget

class App(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VRC Desktop Translator")
        self.resize(1100, 780); self.setMinimumSize(800, 640)
        icon = RESOURCE_DIR / "app.ico"
        if icon.exists(): self.setWindowIcon(QIcon(str(icon)))
        self.config = AppConfig.load()
        self.events = queue.Queue(); self.ctx = mp.get_context("spawn")
        self.worker = None; self.captures = []; self.state = "idle"
        self.download_thread = None; self.download_cancel = threading.Event()
        self.closing = False; self.capture_stopping = False; self.generation = 0
        self.measurements = {}; self.detected = {}
        self.subtitle = SubtitleWindow(); self.subtitle.moved.connect(self._subtitle_moved)
        self.subtitle.resized.connect(self._subtitle_resized)
        self.detecting=False; self.gpus=[]
        self.broker=SharedQueue(self.config.api_queue_size); self.api_only=False; self.worker_model=self.config.translation_model
        self.api_status_tick=0
        self._build()
        from .steamvr import SteamVR
        self.vr_subtitles = SteamVR()
        from .chatbox_overlay import ChatboxOverlay
        self.chatbox_overlay = ChatboxOverlay(self)
        style_choices(self)
        self._show_performance({})
        self.timer = QTimer(self); self.timer.timeout.connect(self._poll); self.timer.start(60)
        QTimer.singleShot(100, self._refresh)

    def _build(self):
        base = QWidget(); base.setObjectName('root'); self.setCentralWidget(base); layout = QVBoxLayout(base)
        layout.setContentsMargins(18, 14, 18, 14); layout.setSpacing(10)
        header = QHBoxLayout(); layout.addLayout(header)
        title = QLabel('VRC Desktop Translator'); title.setObjectName('title'); header.addWidget(title)
        badge = QLabel('LOCAL'); badge.setObjectName('badge'); header.addWidget(badge); header.addStretch()
        version = QLabel(__version__); version.setObjectName('muted'); header.addWidget(version)
        self.settings_button = QPushButton('設定'); self.settings_button.clicked.connect(lambda: self._show_settings())
        header.addWidget(self.settings_button)
        self.fields = {}
        bar = QHBoxLayout(); bar.setSpacing(16); layout.addLayout(bar)
        self.start_button = QPushButton('翻訳を開始'); self.start_button.setObjectName('primary')
        self.start_button.setMinimumWidth(128); self.start_button.clicked.connect(self._toggle); bar.addWidget(self.start_button)
        self.voice_controls = QWidget(); voice = QHBoxLayout(self.voice_controls); voice.setContentsMargins(0,0,0,0); voice.setSpacing(16)
        for key,label,kind in [('incoming_enabled','スピーカー翻訳','listen'),('outgoing_enabled','マイク','mic')]:
            field=Switch(label,kind); field.setChecked(getattr(self.config,key)); self.fields[key]=field
            field.setToolTip('停止中に変更できます。スピーカー翻訳は再生音、マイクは自分の音声を翻訳します。'); voice.addWidget(field)
        bar.addWidget(self.voice_controls)
        self.osc_box = Switch('Chatboxへ送信','send'); self.osc_box.setChecked(self.config.osc_enabled)
        self.osc_box.toggled.connect(self._osc_toggle); bar.addWidget(self.osc_box)
        self.subtitle_box = Switch('字幕を表示','subtitle'); self.subtitle_box.setChecked(self.config.subtitle_enabled)
        self.subtitle_box.toggled.connect(self._subtitle_toggle); bar.addWidget(self.subtitle_box); bar.addStretch()
        self.subtitle_history_button=QPushButton('字幕再表示'); self.subtitle_history_button.setObjectName('quiet')
        self.subtitle_history_button.clicked.connect(self._show_subtitle_history); bar.addWidget(self.subtitle_history_button)
        self.language_panel=QWidget(); self.language_panel.setObjectName('languagePanel')
        languages=QGridLayout(self.language_panel); languages.setContentsMargins(14,10,14,10); languages.setSpacing(8)
        layout.addWidget(self.language_panel)
        for row,label,source,target in [(0,'聞き取り','incoming_language','subtitle_language'),(1,'自分','mic_language','chat_language')]:
            languages.addWidget(QLabel(label),row,0)
            source_field=combo(LISTEN_LANGUAGES if row==0 else list(LANGUAGES),getattr(self.config,source))
            target_field=combo(list(LANGUAGES),getattr(self.config,target))
            for key,field,col in [(source,source_field,1),(target,target_field,3)]:
                field.setMinimumWidth(135); field.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
                self.fields[key]=field; languages.addWidget(field,row,col)
            languages.addWidget(QLabel('→'),row,2)
        self.detected_label=QLabel('相手の音声 → 字幕の言語'); self.detected_label.setObjectName('muted')
        self.detected_label.setWordWrap(True); languages.addWidget(self.detected_label,0,4)
        self.extra_button=QPushButton('翻訳先言語を追加'); self.extra_button.setObjectName('quiet'); self.extra_button.setCheckable(True)
        languages.addWidget(self.extra_button,1,4)
        self.extra_languages=QWidget(); extras=QHBoxLayout(self.extra_languages); extras.setContentsMargins(0,0,0,0)
        extras.addWidget(QLabel('追加の翻訳先言語'))
        for key in ('chat_language_2','chat_language_3'):
            field=combo({'':'使わない',**{n:n for n in LANGUAGES}},getattr(self.config,key))
            self.fields[key]=field; extras.addWidget(field,1)
        languages.addWidget(self.extra_languages,2,0,1,5)
        self.extra_button.toggled.connect(self.extra_languages.setVisible)
        show_extra=bool(self.config.chat_language_2 or self.config.chat_language_3)
        self.extra_button.setChecked(show_extra); self.extra_languages.setVisible(show_extra)
        self.extra_button.toggled.connect(self._extra_targets_changed)
        for key in ('chat_language','chat_language_2','chat_language_3'):
            self.fields[key].currentIndexChanged.connect(self._extra_targets_changed)
        self._extra_targets_changed()
        languages.setColumnStretch(1,2); languages.setColumnStretch(3,2); languages.setColumnStretch(4,2)
        self.fields['incoming_language'].currentIndexChanged.connect(self._language_changed)
        self._language_changed()
        model_row=QHBoxLayout(); layout.addLayout(model_row)
        self.model_summary=QLabel(); self.model_summary.setObjectName('muted'); self.model_summary.setWordWrap(True)
        self.model_summary.setTextFormat(Qt.PlainText); self.model_summary.setMinimumWidth(0)
        self.model_summary.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.model_summary.setContentsMargins(6,2,6,4)
        model_row.addWidget(self.model_summary,1)
        performance_button=QPushButton('速度・VRAM'); performance_button.setObjectName('quiet')
        performance_button.clicked.connect(lambda:self._show_settings(3)); model_row.addWidget(performance_button)
        # Keep the established controls; the shell embeds these pages in-window.
        self.settings_dialog=QWidget()
        settings_layout=QVBoxLayout(self.settings_dialog)
        setting_note=QLabel('音声・言語・モデルの変更は、停止してから設定 → 開始で反映します。')
        setting_note.setObjectName('muted'); setting_note.setWordWrap(True); settings_layout.addWidget(setting_note)
        self.tabs = QTabWidget(); settings_layout.addWidget(self.tabs)
        self.settings = QWidget(); self.settings.setObjectName('page'); self.tabs.addTab(self.settings,'音声・スピーカーの設定')
        main = QVBoxLayout(self.settings); main.setSpacing(12)
        audio = QGroupBox("音声の取り込み"); form = QFormLayout(audio); main.addWidget(audio)
        self.audio_device_settings=audio
        self.mode = combo({"process": "VRChat.exe の音声だけ（未起動でも他の機能は使用可）", "device": "PCの再生音（動画・通話など / VRChat不要）"}, self.config.capture_mode)
        form.addRow("相手の音声", self.mode)
        self.mic = QComboBox(); self.loop = QComboBox()
        form.addRow("自分のマイク", self.mic); form.addRow("再生デバイス", self.loop)
        self.mode.currentIndexChanged.connect(lambda: self.loop.setEnabled(self.mode.currentData() == "device"))
        self.loop.setEnabled(self.mode.currentData() == "device")
        refresh = QPushButton("デバイス・GPUを再検出"); refresh.clicked.connect(self._refresh); form.addRow(refresh)
        standalone = QLabel('VRChatなしでもマイク・手入力翻訳を使えます。\n動画や通話の音声は「PCの再生音」を選んでください。')
        standalone.setWordWrap(True); form.addRow(standalone)
        self.playback_note=QLabel('PCの再生音は他アプリの音も含みます。')
        self.playback_note.setWordWrap(True); form.addRow(self.playback_note)
        self.model_widget = QWidget(); self.model_widget.setObjectName("page")
        self.tabs.addTab(self.model_widget, "モデル・GPU")
        model_layout = QVBoxLayout(self.model_widget)
        model = QGroupBox("ローカルAI"); form = QFormLayout(model); model_layout.addWidget(model)
        self.gpu = QComboBox(); self.gpu.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.gpu.setMinimumContentsLength(20); form.addRow("翻訳に使うCPU/GPU", self.gpu)
        self.asr_gpu=QComboBox(); self.asr_gpu.setMinimumContentsLength(20)
        self.asr_gpu.setToolTip('音声認識に使うCPUまたはNVIDIA GPUを選択します。内蔵GPUを使う翻訳とも組み合わせられます。')
        form.addRow('音声認識に使うCPU/GPU',self.asr_gpu)
        # Keep diagnostics available to existing QA, without cluttering the UI.
        self.compute_note=QLabel(self.model_widget); self.compute_note.hide()
        self.system_label=QLabel(self.model_widget); self.system_label.hide()
        self.gpu.currentIndexChanged.connect(self._compute_changed)
        self.asr_gpu.currentIndexChanged.connect(self._compute_changed)
        refresh_compute=QPushButton('PCの構成を検出'); refresh_compute.clicked.connect(self._refresh); form.addRow(refresh_compute)
        self.fields['cpu_threads']=spin(self.config.cpu_threads,0,64)
        self.fields['cpu_threads'].setSpecialValueText('自動'); form.addRow('CPUの並列処理数',self.fields['cpu_threads'])
        self.fields['cpu_threads'].setToolTip('CPUで計算するときのスレッド数です。CPUの物理コア数やAIモデルの分割数とは別です。0は自動です。')
        self.asr = combo(ASR_MODELS, self.config.asr_model)
        variant=VARIANTS.get(self.config.translation_model,VARIANTS['qwen3-4b'])
        self.translation = combo(TRANSLATION_MODELS, variant.family)
        self.quant = combo(variants_for(variant.family),variant.key)
        form.addRow("AI音声認識（ローカル）・マイク", self.asr)
        separate = Switch('スピーカーは別のエンジンにする',show_icon=False)
        separate.setChecked(self.config.speaker_asr_separate)
        self.fields['speaker_asr_separate'] = separate
        form.addRow(separate)
        for key,label in (('speaker_asr_model','スピーカー用'),('fallback_asr_model','予備のエンジン')):
            field = combo(ASR_MODELS,getattr(self.config,key))
            self.fields[key] = field
            form.addRow(label,field)
        self.asr_route_status = QLabel('停止中')
        self.asr_route_status.setWordWrap(True)
        form.addRow('今の認識',self.asr_route_status)
        self.fields['speaker_asr_model'].setEnabled(separate.isChecked())
        separate.toggled.connect(self.fields['speaker_asr_model'].setEnabled)
        form.addRow("翻訳モデル", self.translation)
        form.addRow('量子化',self.quant)
        light=QPushButton('軽量設定'); light.clicked.connect(self._light_models); form.addRow(light)
        self.model_label = QLabel(); self.model_label.setWordWrap(True); form.addRow(self.model_label)
        self.asr.currentIndexChanged.connect(self._model_status); self.translation.currentIndexChanged.connect(self._family_changed)
        self.quant.currentIndexChanged.connect(self._model_status)
        self.download_button = QPushButton("選択したモデルを取得 / 検証")
        self.download_button.setToolTip('取得済みのモデルは内容を検証し、正常なファイルはダウンロードし直しません。')
        self.download_button.clicked.connect(self._download); form.addRow(self.download_button)
        self.progress = QProgressBar(); self.progress.setValue(0); form.addRow(self.progress)
        self.download_status = QLabel("モデル取得後は、ネット接続・APIキーなしで使用できます。")
        self.download_status.setWordWrap(True); form.addRow(self.download_status)
        model_layout.addStretch()
        details = QWidget(); details.setObjectName('page'); details_layout=QVBoxLayout(details)
        self.tabs.addTab(details, "字幕・詳細")
        self.subtitle_settings=QGroupBox('字幕オーバーレイ（動作中に変更できます）')
        overlay=QFormLayout(self.subtitle_settings); details_layout.addWidget(self.subtitle_settings)
        for key,label in (
            ('steamvr_voice_subtitles','SteamVR：音声の訳文を視界の下に固定'),
        ):
            field = Switch(label,show_icon=False)
            field.setChecked(getattr(self.config,key))
            self.fields[key] = field
            overlay.addRow(field)
        for key,label in [('subtitle_show_source','原文を表示'),('subtitle_show_translation','訳文を表示'),
                          ('subtitle_show_languages','言語名の表示')]:
            field=Switch(label,show_icon=False); field.setChecked(getattr(self.config,key)); self.fields[key]=field; overlay.addRow(field)
        opacity=OpacityControl(self.config.subtitle_background_opacity)
        self.fields['subtitle_background_opacity']=opacity; overlay.addRow('字幕背景の濃さ',opacity)
        for label, key, low, high in [("字幕の文字サイズ", "subtitle_font_size", 16, 64),
            ("字幕の幅", "subtitle_width", 400, 7680), ('字幕の高さ（0＝自動）','subtitle_height',0,4320), ("字幕の表示秒数", "subtitle_seconds", 3, 60),
            ('表示する字幕数','subtitle_history_count',1,10)]:
            field=spin(getattr(self.config,key),low,high); self.fields[key]=field; overlay.addRow(label,field)
        preview=QPushButton('字幕サンプルを表示して位置を調整'); preview.clicked.connect(self._preview); overlay.addRow(preview)
        auto_height=QPushButton('字幕の高さを内容に合わせる'); auto_height.clicked.connect(lambda:self.fields['subtitle_height'].setValue(0)); overlay.addRow(auto_height)
        recall=QPushButton('字幕を再表示'); recall.clicked.connect(self._show_subtitle_history); overlay.addRow(recall)
        clear_subtitles=QPushButton('字幕履歴の消去'); clear_subtitles.clicked.connect(self.subtitle.clear_history); overlay.addRow(clear_subtitles)
        reset=QPushButton('字幕位置をリセット'); reset.clicked.connect(self._reset_subtitle); overlay.addRow(reset)
        self.audio_timing_settings=QGroupBox('音声の区切り'); timing_form=QFormLayout(self.audio_timing_settings)
        sentence=Switch('文末に合わせて翻訳',show_icon=False)
        sentence.setChecked(self.config.sentence_boundaries); self.fields['sentence_boundaries']=sentence
        sentence.setToolTip('短い間ができたとき、認識結果の句読点・語尾から文末を推定します。途中の語は次の音声とまとめて認識し直します。\n無音待ち・上限では文末でなくても翻訳します。オンにすると音声認識の回数が増えます。')
        timing_form.addRow(sentence)
        silence=QDoubleSpinBox(); silence.setRange(.25,2); silence.setDecimals(3)
        silence.setSingleStep(.05); silence.setValue(self.config.silence_ms/1000)
        self.fields['silence_s']=silence; timing_form.addRow('無音で区切る長さ（秒）',silence)
        self.fields['max_speech_s']=spin(self.config.max_speech_s,1,20)
        timing_form.addRow('音声を区切る上限（秒）',self.fields['max_speech_s'])
        segment_tip = QLabel('無音待ち、または上限に達すると翻訳します。')
        segment_tip.setWordWrap(True); timing_form.addRow(segment_tip)
        self.sensitivity_settings=QGroupBox('マイク感度')
        sensitivity_layout=QVBoxLayout(self.sensitivity_settings); main.addWidget(self.sensitivity_settings)
        threshold=SensitivityControl(self.config.vad_threshold); self.fields['vad_threshold']=threshold
        sensitivity_layout.addWidget(threshold)
        self.sensitivity_save_timer=QTimer(self); self.sensitivity_save_timer.setSingleShot(True)
        self.sensitivity_save_timer.timeout.connect(self._save_sensitivity)
        threshold.valueChanged.connect(self._sensitivity_changed)
        self.speaker_sensitivity_settings=QGroupBox('スピーカー翻訳の感度')
        speaker_layout=QVBoxLayout(self.speaker_sensitivity_settings)
        main.addWidget(self.speaker_sensitivity_settings)
        speaker_threshold=SensitivityControl(self.config.incoming_vad_threshold,'スピーカー翻訳の感度')
        self.fields['incoming_vad_threshold']=speaker_threshold; speaker_layout.addWidget(speaker_threshold)
        speaker_threshold.valueChanged.connect(lambda value:self._sensitivity_changed(value,'incoming'))
        main.addWidget(self.audio_timing_settings)
        self.osc_settings=QGroupBox('VRChat OSC'); osc_form=QFormLayout(self.osc_settings)
        self.fields['osc_port']=spin(self.config.osc_port,1024,65535)
        osc_form.addRow('OSCポート（通常9000）',self.fields['osc_port'])
        self.osc_note=QLabel('VRChat: Action Menu → Options → OSC → Enabled')
        self.osc_note.setWordWrap(True); osc_form.addRow(self.osc_note)
        main.addWidget(self.osc_settings); main.addStretch()
        detail_widget=QWidget(); detail=QFormLayout(detail_widget); details_layout.addWidget(detail_widget)
        glossary = Switch("中国語辞書を使用",show_icon=False)
        glossary.setChecked(self.config.glossary_enabled); self.fields["glossary_enabled"] = glossary; detail.addRow(glossary)
        dictionary_button=QPushButton('中国語辞書を編集（用語・名前・ネットスラング）')
        dictionary_button.clicked.connect(self._edit_dictionary); detail.addRow(dictionary_button)
        folder = QPushButton("設定・辞書・ログのフォルダを開く"); folder.clicked.connect(self._open_data); detail.addRow(folder)
        tips = QLabel("字幕の端・角でサイズ変更、内側のドラッグで移動できます。\n"
                      "複数人の同時発話やBGMで精度が落ちることがあります。")
        tips.setWordWrap(True); detail.addRow(tips)
        self.detail_widget = detail_widget
        self.performance_widget=QWidget(); self.performance_widget.setObjectName('page')
        self.tabs.addTab(self.performance_widget,'速度・VRAM')
        performance=QFormLayout(self.performance_widget)
        self.performance_settings=QWidget(); tuning=QVBoxLayout(self.performance_settings)
        tuning.setContentsMargins(0,0,0,0); tuning.setSpacing(10)
        for key,label in [('auto_quant','メモリ不足時、モデルを軽くする（自動）'),
                          ('allow_cpu_offload','GPUのメモリが足りないとき、CPUも使う')]:
            field=Switch(label,show_icon=False); field.setChecked(getattr(self.config,key)); self.fields[key]=field
            tuning.addWidget(field)
        explanation=QLabel('GPUを選んだ場合の設定です。CPUも使うと、翻訳が遅くなる場合があります。')
        explanation.setWordWrap(True); explanation.setObjectName('muted'); tuning.addWidget(explanation)
        self.advanced_toggle=QPushButton('上級者向け設定 ▸'); self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setObjectName('quiet'); tuning.addWidget(self.advanced_toggle)
        self.advanced_settings=QWidget(); tune=QFormLayout(self.advanced_settings)
        tuning.addWidget(self.advanced_settings); self.advanced_settings.hide()
        self.advanced_toggle.toggled.connect(self.advanced_settings.setVisible)
        self.advanced_toggle.toggled.connect(lambda checked:self.advanced_toggle.setText('上級者向け設定 ▾' if checked else '上級者向け設定 ▸'))
        for label,key,low,high in [('一度に扱う文章量','context_size',768,4096),('翻訳文の長さ上限','max_output_tokens',64,512),
                ('VRAMに残す空き容量（MB）','vram_margin_mb',256,2048),('GPUへ読み込む層数','gpu_layers',-1,999),
                ('CPUで実行してよい層数','max_cpu_layers',0,8)]:
            field=spin(getattr(self.config,key),low,high); self.fields[key]=field; tune.addRow(label,field)
        self.fields['gpu_layers'].setSpecialValueText('すべて（推奨）')
        self.fields['gpu_layers'].setToolTip('AIモデル内の計算ブロックを、いくつGPUへ載せるかを指定します。CPUのコア数・スレッド数とは別です。通常は「すべて」のまま使います。')
        self.fields['max_cpu_layers'].setToolTip('VRAM不足時にCPUで計算してよいAIブロックの上限です。コア数・スレッド数ではありません。')
        self.fields['vram_margin_mb'].setToolTip('モデルを読み込んだ後も空けておくVRAM容量です。値を増やすと翻訳モデルが使える容量は減ります。')
        self.fields['context_size'].setToolTip('入力と出力を合わせたトークン数です。会話の履歴を保存する件数ではありません。')
        self.fields['max_output_tokens'].setToolTip('1回の翻訳で生成する最大トークン数です。')
        performance.addRow(self.performance_settings)
        self.performance_label=QLabel()
        self.performance_label.setTextFormat(Qt.PlainText)
        self.performance_label.setToolTip('読込速度・応答速度は所要時間です。応答は最初の生成トークンまで。翻訳速度は生成完了までの時間とtokens/sです。\nVRAM・GPU使用率は各GPU全体の値です。同じGPUを両方に選んだ場合は同じ値になります。\nCPU・メモリはAI処理と翻訳エンジンの合計です。未取得の測定値は「—」です。')
        self.performance_label.setWordWrap(True); self.performance_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        performance.addRow(self.performance_label)
        self.fields['auto_quant'].setToolTip('取得済みの同じ翻訳モデルの中から、容量の小さい形式を選びます。別のモデルへは切り替えません。')
        self.fields['allow_cpu_offload'].setToolTip('指定した上限までAIの一部をCPUで計算します。翻訳が遅くなる場合があります。')
        self.api_page=ApiPage(self); self.api_page.setObjectName('page'); self.tabs.addTab(self.api_page,'翻訳API')
        from .chatbox_gpu_ocr import graphics_adapters
        self.ocr_page = QWidget(); self.ocr_page.setObjectName('page')
        self.tabs.addTab(self.ocr_page, 'チャットOCR')
        ocr_form = QFormLayout(self.ocr_page)
        choices = {'auto':'GPU自動（Windowsの既定アダプター）'}
        choices.update((name, name) for _, name in graphics_adapters())
        selected = self.config.chatbox_ocr_device
        if selected not in choices and selected not in ('cpu', 'windows'):
            choices[selected] = f'{selected}（未接続）'
        choices.update(cpu='CPU（PP-OCRv5）', windows='Windows OCR')
        for key, label, options in (
            ('chatbox_ocr_device','OCRの処理先',choices),
            ('chatbox_ocr_source','吹き出しの言語',LANGUAGES.keys()),
            ('chatbox_ocr_target','吹き出しの翻訳先',LANGUAGES.keys()),
        ):
            field = combo(options, getattr(self.config,key))
            self.fields[key] = field
            ocr_form.addRow(label,field)
        for key, label in (
            ('chatbox_ocr_enabled','デスクトップ：吹き出しの上に訳文を表示'),
            ('steamvr_chat_subtitles','SteamVR：吹き出しの上に訳文を表示'),
            ('chatbox_ocr_fallback','PP-OCRv5を実行できないときはWindows OCRを使う'),
        ):
            field = Switch(label,show_icon=False)
            field.setChecked(getattr(self.config,key))
            self.fields[key] = field
            ocr_form.addRow(field)
        note = QLabel('PP-OCRv5は日本語・中国語（簡体字／繁体字）・英語に対応します。他の言語はWindows OCRを使用します。')
        note.setWordWrap(True); ocr_form.addRow(note)
        self.chatbox_ocr_status = QLabel('翻訳開始後、VRChatのチャットボックスを読み取ります。')
        self.chatbox_ocr_status.setWordWrap(True); ocr_form.addRow(self.chatbox_ocr_status)
        # Keep controls at their natural height even on small / scaled screens.
        pages=[(self.tabs.widget(i),self.tabs.tabText(i)) for i in range(self.tabs.count())]
        while self.tabs.count(): self.tabs.removeTab(0)
        for page,label in pages:
            scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(page)
            self.tabs.addTab(scroll,label)
        settings_footer=QHBoxLayout(); settings_layout.addLayout(settings_footer)
        settings_footer.addStretch(); done=QPushButton('戻る'); done.clicked.connect(self._save_settings)
        settings_footer.addWidget(done)
        self.status = QLabel('準備中…'); self.status.setObjectName('muted'); self.status.setWordWrap(True); layout.addWidget(self.status)
        levels = QHBoxLayout(); layout.addLayout(levels)
        self.meters = {}; self.capture_labels = {}
        for key, label in (("incoming", "相手"), ("outgoing", "マイク")):
            self.capture_labels[key] = QLabel(label); self.capture_labels[key].setMinimumWidth(110); self.capture_labels[key].setObjectName('muted')
            levels.addWidget(self.capture_labels[key]); meter = QProgressBar(); meter.setRange(0, 100); meter.setTextVisible(False)
            meter.setFixedHeight(6); levels.addWidget(meter); self.meters[key] = meter
        self.activity = QLabel('')
        self.activity.setObjectName('muted'); self.activity.setWordWrap(True); layout.addWidget(self.activity)
        self.log = ConversationLog()
        layout.addWidget(self.log, 1)
        compose=QHBoxLayout(); layout.addLayout(compose)
        self.compose_text=QLineEdit(); self.compose_text.setMaxLength(1200); self.compose_text.setObjectName('compose')
        self.compose_text.setPlaceholderText('メッセージを入力して Enter …')
        compose.addWidget(self.compose_text)
        self.send_button=QPushButton('翻訳 / 送信'); self.send_button.setObjectName('primary'); self.send_button.setEnabled(False)
        self.send_button.clicked.connect(self._send_text); self.compose_text.returnPressed.connect(self._send_text)
        compose.addWidget(self.send_button)
        foot=QHBoxLayout(); layout.addLayout(foot)
        hint=QLabel('Chatbox送信オフなら、訳文はこの画面だけに表示します。'); hint.setObjectName('muted'); foot.addWidget(hint,1)
        self.test_toggle=QPushButton('翻訳テスト'); self.test_toggle.setObjectName('quiet'); self.test_toggle.setCheckable(True)
        foot.addWidget(self.test_toggle)
        clear=QPushButton('履歴をクリア'); clear.setObjectName('quiet'); clear.clicked.connect(self._clear_history); foot.addWidget(clear)
        self.test_panel=QWidget(); test=QHBoxLayout(self.test_panel); test.setContentsMargins(0,0,0,0)
        layout.addWidget(self.test_panel); self.test_panel.hide(); self.test_toggle.toggled.connect(self.test_panel.setVisible)
        self.test_text = QLineEdit(); self.test_text.setPlaceholderText("テキストで翻訳を確認（Chatboxには送りません）")
        test.addWidget(self.test_text)
        self.test_button = QPushButton("翻訳テスト"); self.test_button.setEnabled(False)
        self.test_button.clicked.connect(self._test_translation); test.addWidget(self.test_button)
        self.test_text.setMaxLength(1200); self.test_text.returnPressed.connect(self._test_translation)
        self._model_status()
        self.subtitle.configure(self.config)
        for key in SUBTITLE_FIELDS:
            field=self.fields[key]
            (field.toggled if isinstance(field,QCheckBox) else field.valueChanged).connect(self._subtitle_settings_changed)
        for box in self.settings_dialog.findChildren(QComboBox):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(16)
        for form in self.settings_dialog.findChildren(QFormLayout):
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        install_shell(self,base,performance_button,clear)

    def _show_settings(self, tab=None):
        if tab is not None: self.tabs.setCurrentIndex(tab)
        self.pages.setCurrentWidget(self.settings_dialog)
        self.sidebar_stack.setCurrentWidget(self.settings_navigation)
        self.sidebar_stack.setFixedWidth(246)
        self._settings_navigation_changed(self.tabs.currentIndex())

    def _show_conversation(self):
        self.pages.setCurrentWidget(self.conversation_page)
        self.sidebar_stack.setCurrentWidget(self.sidebar)
        self._set_sidebar_collapsed(self.config.sidebar_collapsed)

    def _settings_navigation_changed(self,index):
        for i,button in enumerate(self.settings_nav_buttons): button.setChecked(i==index)
        self.settings_title.setText('設定 · '+self.tabs.tabText(index))

    def _set_sidebar_collapsed(self,collapsed):
        self.config.sidebar_collapsed=bool(collapsed)
        self.brand.setVisible(not collapsed); self.sidebar_scroll.setVisible(not collapsed)
        self.sidebar_rail.setVisible(collapsed)
        self.collapse_button.setText('›' if collapsed else '‹')
        self.collapse_button.setToolTip('左の操作欄を開く' if collapsed else '左の操作欄を折りたたむ')
        self.settings_button.setText('' if collapsed else '設定')
        self.settings_button.setToolTip('設定')
        if self.pages.currentWidget()==self.conversation_page:
            self.sidebar_stack.setFixedWidth(64 if collapsed else 246)

    def _collapse_sidebar(self):
        self._set_sidebar_collapsed(not self.config.sidebar_collapsed)
        try: self._read_config().save()
        except (OSError,ValueError) as error: self.log.appendPlainText(f'表示設定を保存できません: {error}')

    def _pin_window(self,enabled):
        self.config.main_on_top=bool(enabled)
        visible=self.isVisible(); geometry=self.geometry()
        self.setWindowFlag(Qt.WindowStaysOnTopHint,bool(enabled))
        if visible:
            self.setGeometry(geometry); self.show()
            try: self._read_config().save()
            except (OSError,ValueError) as error: self.log.appendPlainText(f'最前面設定を保存できません: {error}')

    def _update_send_label(self,*args):
        self.send_button.setText('送信' if self.osc_box.isChecked() else '翻訳')
        self.send_button.setToolTip('翻訳してVRChatのChatboxへ送ります' if self.osc_box.isChecked() else '訳文をこの画面だけに表示します（送信オフ）')

    def _save_settings(self):
        try: self._read_config().save(); self._show_conversation()
        except Exception as error: QMessageBox.warning(self.settings_dialog,'設定を保存できません',str(error))

    def _language_changed(self):
        auto=self.fields['incoming_language'].currentData()==AUTO_LANGUAGE
        self.detected_label.setText('自動判定 · 音声入力待ち' if auto else '音声入力待ち')
        self.detected_label.setToolTip('区間ごとに音声の言語を判定。短い相づち・BGM・混在発話では誤る場合があります。'
                                      '安定しない場合は言語を固定するか、区切りを長めにしてください。')

    def _extra_targets_changed(self):
        targets={self.fields[key].currentData() for key in ('chat_language','chat_language_2','chat_language_3')}
        targets.discard(''); targets.discard(None)
        arrow='▴' if self.extra_button.isChecked() else '▾'
        self.extra_button.setText(f'翻訳先言語を追加 {arrow}')
        self.extra_button.setToolTip(f'現在の翻訳先は{len(targets)}言語です。欄を閉じても選択は有効です。減らすには「使わない」を選んでください。')

    def _refresh(self):
        if self.state != "idle" or self.detecting: return
        self.detecting=True; self.start_button.setEnabled(False); self.status.setText('このPCのCPU・RAM・GPU・音声デバイスを検出中…')
        def detect():
            error=''
            try: microphones,loopbacks=list_devices()
            except Exception as exc: microphones,loopbacks=[],[]; error=str(exc)
            try: info=system_info(); devices=list_compute_devices(info['cpu'])
            except Exception as exc:
                info={'cpu':'CPU','cores':1,'threads':os.cpu_count() or 1,'ram_gb':'不明','adapters':[]}
                devices=[GPU('cpu','CPU',0,'cpu','none')]; error+=' / 構成の検出: '+str(exc)
            self.events.put(('devices',(microphones,loopbacks,devices,info,error)))
        threading.Thread(target=detect,daemon=True).start()

    def _apply_devices(self,result):
        microphones,loopbacks,compute_devices,info,error=result
        self.detecting=False; self.start_button.setEnabled(True)
        selected_compute = self.gpu.currentData() or self.config.gpu_uuid
        selected_asr = self.asr_gpu.currentData() or self.config.asr_gpu_uuid
        try:
            selected_mic = self.mic.currentData() or self.config.mic_device
            selected_loop = self.loop.currentData() or self.config.loopback_device
            self.mic_devices, self.loop_devices = microphones,loopbacks
            for box, devices, selected in ((self.mic, self.mic_devices, selected_mic), (self.loop, self.loop_devices, selected_loop)):
                box.clear()
                for device in devices: box.addItem(device.label, device.name)
                index = box.findData(selected)
                if index < 0: index = next((i for i, d in enumerate(devices) if d.default), 0)
                if devices: box.setCurrentIndex(index)
            self.gpus = compute_devices; self.gpu.clear()
            for device in self.gpus: self.gpu.addItem(device.label, device.uuid)
            chosen=preferred_device(compute_devices,selected_compute); self.gpu.setCurrentIndex(self.gpu.findData(chosen.uuid))
            asr_devices=[d for d in compute_devices if d.backend in ('cuda','cpu')]
            desired_asr=selected_asr or (chosen.uuid if chosen.backend=='cuda' else 'cpu')
            self.asr_gpu.clear()
            for device in asr_devices: self.asr_gpu.addItem(device.label,device.uuid)
            chosen_asr=preferred_device(asr_devices,desired_asr)
            self.asr_gpu.setCurrentIndex(self.asr_gpu.findData(chosen_asr.uuid))
            if desired_asr!=chosen_asr.uuid:
                self.log.appendPlainText(f'以前の音声認識用CPU/GPUが見つかりません。「{chosen_asr.name}」を選択しています。開始前に確認してください。')
            if selected_compute and selected_compute!=chosen.uuid:
                self.log.appendPlainText(f'以前の処理先はこのPCにありません。現在は「{chosen.label}」を選択しています。開始前に設定を確認してください。')
            self.system_label.setText(f"CPU: {info['cpu']} · {info['cores']}コア / {info['threads']}スレッド\nRAM: {info['ram_gb']} GB\nWindowsの画面デバイス: "+' / '.join(info['adapters']))
            self._compute_changed()
            self.status.setText("待機中  ·  モデルと音声設定を確認して開始してください。")
            if error: self.log.appendPlainText('音声デバイスの確認に失敗しました。音声をオフにすると手入力を利用できます: '+error)
            if self.config.api_enabled and self.config.api_autostart and not self.api_page.autostart_attempted:
                self.api_page.autostart_attempted=True; QTimer.singleShot(0,self.api_page.start_server)
        except Exception as error:
            self.log.appendPlainText(f'構成を表示できません: {error}')

    def _compute_changed(self):
        device=next((d for d in self.gpus if d.uuid==self.gpu.currentData()),None)
        if not device: return
        asr=next((d for d in self.gpus if d.uuid==self.asr_gpu.currentData()),None)
        text=f'翻訳: {device.name} / 音声認識: {asr.name if asr else "選択してください"}'
        self.compute_note.setText(text)
        self.gpu.setToolTip('翻訳モデルに使うCPU/GPUを選択します。\n'+text)

    def _light_models(self):
        self.asr.setCurrentIndex(self.asr.findData('base'))
        preset = AppConfig().translation_model
        self.translation.setCurrentIndex(self.translation.findData(VARIANTS[preset].family))
        self.quant.setCurrentIndex(self.quant.findData(preset))

    def _read_config(self):
        c = AppConfig(**asdict(self.config))
        for key, field in self.fields.items():
            value = field.isChecked() if isinstance(field, QCheckBox) else field.currentData() if isinstance(field, QComboBox) else field.value()
            if key=='silence_s': c.silence_ms=round(value*1000)
            else: setattr(c, key, value)
        c.mic_device = self.mic.currentData() or c.mic_device; c.loopback_device = self.loop.currentData() or c.loopback_device
        c.gpu_uuid = self.gpu.currentData() or c.gpu_uuid; c.capture_mode = self.mode.currentData()
        c.asr_gpu_uuid = self.asr_gpu.currentData() or c.asr_gpu_uuid
        c.asr_model = self.asr.currentData(); c.translation_model = self.quant.currentData()
        c.osc_enabled = self.osc_box.isChecked(); c.subtitle_enabled = self.subtitle_box.isChecked()
        self.api_page.read_into(c); c.validate()
        return c

    def _model_status(self):
        self.model_label.setText(" / ".join(f"{key}: {'準備済み' if ready(key) else '未取得'}" for key in (self.asr.currentData(), self.quant.currentData()) if key))
        variant=VARIANTS.get(self.quant.currentData())
        if variant:
            name=self.translation.currentText().split('（',1)[0].strip()
            self.model_summary.setText(f'翻訳: {name}\n形式: {variant.quant}\n音声認識: {self.asr.currentData()}')
            self.model_summary.setToolTip(f'{self.translation.currentText()} / {variant.quant}\n音声認識: {self.asr.currentData()}')

    def _family_changed(self):
        family=self.translation.currentData(); self.quant.clear()
        for key,label in variants_for(family).items(): self.quant.addItem(label,key)
        self.quant.setCurrentIndex(self.quant.findData(DEFAULTS[family])); self._model_status()

    def _edit_dictionary(self):
        from .dictionary_ui import DictionaryDialog
        DictionaryDialog(self).exec()

    def _show_performance(self,values):
        previous_cpu=self.measurements.get('cpu_layers',0)
        self.measurements.update(values); m=self.measurements
        if m.get('compute_backend')!='cpu' and m.get('cpu_layers',0)>0 and m.get('cpu_layers')!=previous_cpu:
            self.log.appendPlainText('翻訳モデルの一部をCPUで処理しています。')
        def value(key,suffix='',digits=2):
            v=m.get(key)
            return f'{v:.{digits}f}{suffix}' if isinstance(v,(int,float)) else '—'
        gpu_count,cpu_count=m.get('gpu_layers',0),m.get('cpu_layers',0)
        model=TRANSLATION_MODELS.get(m.get('model'),m.get('model','—')).split('（',1)[0].strip()
        quant=m.get('quant'); model+=f' / {quant}' if quant else ''
        device=m.get('compute_device','—')
        if gpu_count and cpu_count: device+='（GPUとCPU）'
        def gpu_value(prefix=''):
            backend=m.get('asr_compute_backend' if prefix else 'compute_backend')
            if backend!='cuda': return '—','—'
            return (value(prefix+'gpu_percent','%',0),
                    value(prefix+'vram_mb','',0)+' / '+value(prefix+'vram_total_mb',' MB',0))
        gpu_percent,vram=gpu_value(); asr_percent,asr_vram=gpu_value('asr_')
        speed=value('translation_seconds','秒')
        if isinstance(m.get('tokens_per_second'),(int,float)):
            speed+='（'+value('tokens_per_second',' tokens/s',1)+'）'
        self.performance_label.setText('\n'.join([
            f'モデル：{model}',
            f"モデルの読込速度：{value('load_seconds','秒')}",
            f"モデルの応答速度：{value('ttft_seconds','秒')}",
            f'翻訳速度：{speed}',
            f'翻訳で使用中のCPU/GPU：{device}',
            f'翻訳で使用中のGPU使用率：{gpu_percent}',
            f'翻訳で使用中のVRAM使用量：{vram}',
            f"音声認識で使用中のCPU/GPU：{m.get('asr_device','—')}",
            f'音声認識で使用中のGPU使用率：{asr_percent}',
            f'音声認識で使用中のVRAM使用量：{asr_vram}',
            f"CPU使用率：{value('cpu_percent','%',1)}",
            f"メモリ使用量：{value('ram_mb',' MB',0)}",
        ]))

    def _download(self):
        if self.download_thread and self.download_thread.is_alive():
            self.download_cancel.set(); self.download_status.setText("取得を中断中… 次回続きから再開します。"); return
        api_model = self.api_page.fields['api_model'].currentData()
        keys = tuple(dict.fromkeys(key for key in (
            self.asr.currentData(),
            self.fields['speaker_asr_model'].currentData() if self.fields['speaker_asr_separate'].isChecked() else None,
            self.fields['fallback_asr_model'].currentData(),
            self.quant.currentData(), DEFAULTS.get(api_model,api_model)
        ) if key and key!='current'))
        self.download_cancel.clear(); self.download_button.setText("取得を中断")
        self.start_button.setEnabled(False); self.asr.setEnabled(False); self.translation.setEnabled(False); self.quant.setEnabled(False)
        def work():
            try:
                failures=[]
                for key in keys:
                    try: download(key, lambda p, s: self.events.put(("download", (p, s))), self.download_cancel)
                    except Cancelled: raise
                    except Exception as error: failures.append(f"{key}: {error}")
                if failures: raise RuntimeError("\n".join(failures))
                self.events.put(("download_done", "モデルの準備ができました。"))
            except Cancelled: self.events.put(("download_done", "中断しました。再試行すると続きから取得します。"))
            except Exception as error: self.events.put(("download_done", f"取得に失敗しました。再試行できます: {error}"))
        self.download_thread = threading.Thread(target=work, daemon=True); self.download_thread.start()

    def _toggle(self):
        if self.state == "idle": self._start()
        else: self._stop()

    def _start(self,api_only=False):
        try:
            c = self._read_config()
            if self.detecting or not c.gpu_uuid: raise ValueError("PC構成の検出後、翻訳に使うCPU/GPUを選択してください。")
            self.api_only=api_only
            self.pid = vrchat_pid() if not api_only and c.incoming_enabled and c.capture_mode == "process" else None
            self.run_incoming = not api_only and c.incoming_enabled and (c.capture_mode == 'device' or bool(self.pid))
            self.standalone = not api_only and c.incoming_enabled and c.capture_mode == 'process' and not self.pid
            effective = asdict(c); effective['incoming_enabled'] = self.run_incoming
            if api_only:
                effective['outgoing_enabled']=False
                if c.api_model!='current': effective['translation_model']=DEFAULTS.get(c.api_model,c.api_model)
            self.worker_model=effective['translation_model']
            active = AppConfig(**effective)
            required=active_models(active)+[self.worker_model]
            if not all(ready(k) for k in required):
                raise ValueError("先に「選択したモデルを取得」で準備してください: "+', '.join(k for k in required if not ready(k)))
            route = []
            for enabled,direction,language,label in (
                (active.outgoing_enabled,'outgoing',active.mic_language,'マイク'),
                (active.incoming_enabled,'incoming',active.incoming_language,'スピーカー'),
            ):
                if enabled:
                    key,fallback = select_model(active,direction,language)
                    route.append(f"{label}: {ASR_MODELS[key]}{'（言語により予備へ切替）' if fallback else ''}")
                else:
                    route.append(f'{label}: 休止')
            self.asr_route_status.setText('\n'.join(route))
            if effective['outgoing_enabled'] and self.mic.currentIndex() < 0: raise ValueError("マイクが見つかりません。")
            if self.run_incoming and c.capture_mode == "device" and self.loop.currentIndex() < 0:
                raise ValueError("再生デバイスが見つかりません。")
            c.save(); self.config = c; self.subtitle.configure(c)
            self.osc = VRChatOSC("127.0.0.1", c.osc_port)
            self.jobs = self.ctx.Queue(maxsize=1); self.worker_events = self.ctx.Queue(); self.worker_control=self.ctx.Queue(maxsize=64)
            self.worker_stop = self.ctx.Event()
            self.worker = self.ctx.Process(target=worker_main, args=(effective, self.jobs, self.worker_events, self.worker_stop,self.worker_control), daemon=True)
            self.broker.attach(self.jobs,self.worker_control)
            self.worker.start(); self.state = "loading"; self.generation += 1
            for widget in (self.audio_device_settings,self.audio_timing_settings,self.osc_settings,self.detail_widget,self.model_widget):
                widget.setEnabled(False)
            self.language_panel.setEnabled(False); self.voice_controls.setEnabled(False)
            self.detected.clear(); self._language_changed()
            self.performance_settings.setEnabled(False); self.measurements={}; self._show_performance({})
            self.activity.setText('音声入力待ち')
            self.start_button.setText("停止"); self.status.setText("ローカルAIを起動中…")
        except Exception as error: QMessageBox.warning(self, "開始できません", str(error))

    def _capture(self):
        if self.api_only: return
        c, generation = self.config, self.generation
        def put(kind, value): self.events.put(("capture", (generation, kind, value)))
        for direction, enabled in (("incoming", self.run_incoming), ("outgoing", c.outgoing_enabled)):
            if not enabled: continue
            pid = self.pid if direction == "incoming" else None
            device = None if pid else (self.loop_devices[self.loop.currentIndex()] if direction == "incoming" else self.mic_devices[self.mic.currentIndex()])
            capture = SpeechCapture(device, pid, c,
                lambda a, r, d=direction: self._submit(d, a, r, "", False),
                lambda error, d=direction: put("error", f"{'相手' if d == 'incoming' else 'マイク'}の音声: {error}"),
                lambda level, d=direction: put("level", (d, level)),
                lambda seconds, d=direction: put('progress', (d, seconds)),direction=direction,
                on_candidate=lambda a,r,segment_id,final,voice_end,d=direction:self._submit(d,a,r,'',False,(segment_id,final,voice_end)))
            self.captures.append(capture); capture.start()
            self.fields[SENSITIVITY_FIELDS[direction]].set_monitoring(True)

    def _submit(self, direction, audio, rate, text, test_only, sentence=None):
        if self.state != "running": return False
        try:
            item=(direction, audio, rate, text, time.monotonic(), test_only)
            payload=item+(sentence,) if sentence is not None else item
            self.broker.submit({'kind':'vrc','item':payload},0 if audio is not None else 1,time.monotonic()+20)
            return True
        except (queue.Full,ServiceError):
            if sentence is not None and not sentence[1]: return False
            self.events.put(("warning", "翻訳が混み合っています。音声はスキップ、手入力は再送してください。")); return False

    def _test_translation(self):
        text = self.test_text.text().strip()
        if text:
            if self._submit("outgoing", None, 16000, text, True): self.test_text.clear()

    def _send_text(self):
        if self.state!='running': return
        text=self.compose_text.text().strip()
        if not text: return
        if self._submit('outgoing',None,16000,text,False):
            label = '翻訳・送信待ち' if self.osc_box.isChecked() else '翻訳のみ・送信オフ'
            self.compose_text.clear(); self.log.appendPlainText(f'手入力（{label}）: {text}')

    def _stop(self):
        if self.state in ("idle", "stopping"): return
        self.state = "stopping"; self.generation += 1; self.worker_stop.set()
        self.broker.detach()
        self.asr_route_status.setText('停止中')
        for key in SENSITIVITY_FIELDS.values(): self.fields[key].set_monitoring(False)
        self.osc.close(); self.subtitle.hide(); self.test_button.setEnabled(False)
        self.send_button.setEnabled(False)
        self.start_button.setEnabled(False); self.status.setText("停止中… GPUメモリを解放しています。")
        self.stop_deadline = time.monotonic() + 5
        captures, self.captures = self.captures, []; self.capture_stopping = True
        def finish():
            for capture in captures: capture.stop()
            self.events.put(("capture_stopped", None))
        threading.Thread(target=finish, daemon=True).start()

    def _osc_toggle(self, enabled):
        if hasattr(self, "osc") and not enabled: self.osc.clear()
        self.config.osc_enabled = enabled

    def _subtitle_toggle(self, enabled):
        self.config.subtitle_enabled = enabled
        if not enabled: self.subtitle.hide()
        try: self._read_config().save()
        except (OSError,ValueError) as error: self.log.appendPlainText(f'字幕設定を保存できません: {error}')

    def _subtitle_settings_changed(self):
        for key in SUBTITLE_FIELDS:
            field=self.fields[key]
            setattr(self.config,key,field.isChecked() if isinstance(field,QCheckBox) else field.value())
        self.subtitle.configure(self.config)
        try: self._read_config().save()
        except (OSError,ValueError) as error: self.log.appendPlainText(f'字幕設定を保存できません: {error}')

    def _sensitivity_changed(self,value,direction='outgoing'):
        setattr(self.config,SENSITIVITY_FIELDS[direction],value)
        for capture in self.captures:
            if capture.direction==direction: capture.set_threshold(value)
        self.sensitivity_save_timer.start(250)

    def _save_sensitivity(self):
        try: self._read_config().save()
        except (OSError,ValueError) as error: self.log.appendPlainText(f'音声感度を保存できません: {error}')

    def _show_subtitle_history(self):
        self.subtitle_box.setChecked(True)
        self.subtitle.configure(self._read_config())
        if not self.subtitle.show_history():
            self.log.appendPlainText('字幕はまだありません。')

    def _clear_history(self):
        self.log.clear(); self.subtitle.clear_history()

    def _poll(self):
        for source in (self.events, getattr(self, "worker_events", None)):
            if source is None: continue
            for _ in range(100):
                try: kind, value = source.get_nowait()
                except (queue.Empty, ValueError, OSError): break
                if kind == 'devices': self._apply_devices(value)
                elif kind=='job_done': self.broker.complete(value['id'],value.get('result'),value.get('error'))
                elif kind=='api_stopped': self.api_page.stopping=False; self.api_page.refresh()
                elif kind=='api_test': self.api_page.result.setPlainText(value)
                elif kind == "download":
                    self.progress.setValue(int(value[0])); self.download_status.setText(value[1])
                elif kind == "download_done":
                    self.download_status.setText(value); self.download_button.setText("選択したモデルを取得 / 検証")
                    self.start_button.setEnabled(True); self.asr.setEnabled(True); self.translation.setEnabled(True); self.quant.setEnabled(True); self._model_status()
                elif kind == "capture_stopped": self.capture_stopping = False
                elif kind == "capture":
                    generation, item, data = value
                    if generation != self.generation or self.state != "running": continue
                    if item == "level":
                        self.meters[data[0]].setValue(min(100, int(data[1] * 800)))
                        self.fields[SENSITIVITY_FIELDS[data[0]]].set_level(data[1])
                    elif item == 'progress':
                        name = '相手' if data[0]=='incoming' else 'マイク'
                        self.capture_labels[data[0]].setText(f'{name} {data[1]:.1f} / {self.config.max_speech_s}秒')
                    elif item == "error":
                        for direction,prefix in (('outgoing','マイクの音声:'),('incoming','相手の音声:')):
                            if data.startswith(prefix):
                                self.fields[SENSITIVITY_FIELDS[direction]].set_monitoring(False)
                                self.meters[direction].setValue(0)
                        self.log.appendPlainText(data + '\nこの音声入力は休止しました。他の入力・手入力は引き続き利用できます。')
                elif kind == "ready" and self.state == "loading":
                    self.state = "running"; self.test_button.setEnabled(True)
                    self.broker.set_ready(self.measurements.get('model_key',self.worker_model))
                    self.send_button.setEnabled(True)
                    self.status.setText("翻訳中  ·  設定した処理デバイスを使用しています。")
                    if self.api_only: self.status.setText('API用の翻訳エンジンを共有中 · 音声入力は休止しています。')
                    if self.standalone:
                        self.status.setText('VRChatなしで翻訳中 · マイク・手入力を利用できます。')
                        self.log.appendPlainText('VRChat未起動のため相手の専用音声取得だけ休止しています。VRChat起動後は停止→開始してください。')
                    self._capture()
                elif kind == "translation" and self.state == "running":
                    direction, text, translations, elapsed, test_only = value
                    translated=format_translations(translations)
                    if direction == 'incoming' and not test_only and self.fields['steamvr_voice_subtitles'].isChecked():
                        self.vr_subtitles.voice = translated
                        self.vr_subtitles.expires = time.monotonic() + self.fields['subtitle_seconds'].value()
                    label = "テスト" if test_only else "自分" if direction == "outgoing" else "相手"
                    if hasattr(self, "selftest_results"):
                        self.selftest_results.append({"source": text, "translation": translated, "seconds": elapsed})
                    detection=self.detected.get(direction,{})
                    detection_note=(f"自動: {detection['language']}" if detection.get('automatic') else '')
                    self.log.add_translation(direction,text,translations,elapsed,test_only,detection_note)
                    if direction == "incoming":
                        source_language=detection.get('language',self.config.incoming_language)
                        self.subtitle.add_translation(text,translated,source_language,translations[0][0],show=self.subtitle_box.isChecked())
                    elif not test_only and self.osc_box.isChecked():
                        if not self.osc.send_chatbox(translated): self.log.appendPlainText('Chatbox送信待ちが一杯です。この翻訳は送っていません。')
                elif kind=='recognition' and self.state=='running':
                    self.detected[value['direction']]=value
                    if value['direction']=='incoming' and value['automatic']:
                        name='中国語' if value['language'].startswith('中国語') else value['language']
                        confidence=value['probability']
                        self.detected_label.setText(f"自動: {name} · {confidence:.0%}" + ('（低信頼）' if confidence<.6 else ''))
                elif kind=='metrics' and self.state in ('loading','running'): self._show_performance(value)
                elif kind=='activity' and self.state=='running': self.activity.setText(value)
                elif kind == "status" and self.state in ("loading", "running"): self.status.setText(value)
                elif kind == "warning": self.log.appendPlainText(value)
                elif kind == "error" and self.state not in ("idle", "stopping"):
                    self.log.appendPlainText(value); self._stop()
        if self.worker and not self.worker.is_alive() and self.state in ("loading", "running"):
            self.log.appendPlainText(f"AI処理が終了しました（終了コード {self.worker.exitcode}）。再開できます。")
            self._stop()
        if self.state == "stopping":
            if self.worker and self.worker.is_alive() and time.monotonic() > self.stop_deadline: self.worker.terminate()
            if (not self.worker or not self.worker.is_alive()) and not self.capture_stopping:
                if self.worker: self.worker.join(0); self.worker.close(); self.worker = None
                for name in ("jobs", "worker_events", "worker_control"):
                    value = getattr(self, name, None)
                    if value: value.cancel_join_thread(); value.close(); setattr(self, name, None)
                self.state = "idle"
                for widget in (self.audio_device_settings,self.audio_timing_settings,self.osc_settings,self.detail_widget,self.model_widget):
                    widget.setEnabled(True)
                self.language_panel.setEnabled(True); self.voice_controls.setEnabled(True)
                self.performance_settings.setEnabled(True)
                self.start_button.setEnabled(True); self.start_button.setText("翻訳を開始"); self.status.setText("停止しました。")
                for meter in self.meters.values(): meter.setValue(0)
                for key in SENSITIVITY_FIELDS.values(): self.fields[key].set_monitoring(False)
                self.capture_labels['incoming'].setText('相手'); self.capture_labels['outgoing'].setText('マイク')
                self.activity.setText('')
        if self.state == "running" and self.osc_box.isChecked():
            try: self.osc.tick()
            except OSError as error: self.log.appendPlainText(f"OSC送信エラー: {error}"); self.osc_box.setChecked(False)
        if self.closing and self.state == "idle" and not (self.download_thread and self.download_thread.is_alive()):
            self.subtitle.close(); self.close()
        self.rail_start.setEnabled(self.start_button.isEnabled())
        self.rail_start.setToolTip(self.start_button.text())
        self.api_status_tick+=1
        if self.api_status_tick%8==0: self.api_page.refresh()

    def _preview(self):
        self.subtitle_box.setChecked(True)
        self.subtitle.configure(self._read_config()); self.subtitle.preview()

    def _reset_subtitle(self):
        self.config.subtitle_x = self.config.subtitle_y = -1; self._preview()

    def _subtitle_moved(self, x, y):
        self.config.subtitle_x, self.config.subtitle_y = x, y

    def _subtitle_resized(self, x, y, width, height):
        self.config.subtitle_x,self.config.subtitle_y=x,y
        for key,value in [('subtitle_width',width),('subtitle_height',height)]:
            field=self.fields[key]; field.blockSignals(True); field.setValue(value); field.blockSignals(False)
            setattr(self.config,key,value)
        try: self._read_config().save()
        except (OSError,ValueError) as error: self.log.appendPlainText(f'字幕サイズを保存できません: {error}')

    def _open_data(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA_DIR)))

    def closeEvent(self, event):
        if self.api_page.server: self.api_page.stop_server()
        if self.state != "idle" or self.api_page.stopping or (self.download_thread and self.download_thread.is_alive()):
            self.closing = True; self.download_cancel.set(); self._stop(); event.ignore(); return
        try: self._read_config().save()
        except Exception: pass
        self.chatbox_overlay.close()
        self.vr_subtitles.close()
        self.broker.close()
        self.settings_dialog.close(); self.subtitle.close(); event.accept()

def main():
    # The GUI must own a kill-on-close job, not only the AI worker. Otherwise a
    # native GUI crash leaves its worker (and all GPU models) alive indefinitely.
    from .processes import kill_children_on_exit
    gui_job_handle = kill_children_on_exit()
    app = QApplication(sys.argv)
    app_icon=RESOURCE_DIR/'app.ico'
    if app_icon.exists(): app.setWindowIcon(QIcon(str(app_icon)))
    load_fonts(app)
    app.setStyle("Fusion"); app.setStyleSheet(STYLE)
    from .window_theme import install_title_theme
    install_title_theme(app)
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(DATA_DIR / "application.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(100):
            QMessageBox.information(None, "VRC Desktop Translator", "アプリはすでに起動しています。開いているウィンドウを確認してください。")
            return 0
    except OSError:
        QMessageBox.warning(None, "保存先", "アプリのフォルダに書き込めません。Documentsなどにフォルダごと移して起動してください。")
        return 1
    if '--qa-dictionary' in sys.argv:
        from .qa_dictionary import run
        return run(app)
    window = App(); window.show()
    if '--qa-api' in sys.argv:
        from .qa_api import run
        run(window)
    if '--qa-controls' in sys.argv:
        from .qa_controls import run
        run(window)
    if '--qa-sliders' in sys.argv:
        from .qa_sliders import run
        run(window)
    if '--qa-compute-split' in sys.argv:
        from .qa_compute_split import run
        run(window)
    if '--qa-conversation' in sys.argv:
        from .qa_conversation import run
        run(window)
    if '--qa-hardware' in sys.argv:
        from .qa_hardware import run
        run(window)
    if '--qa-subtitles' in sys.argv:
        from .qa_subtitles import run
        run(window)
    if '--qa-interface' in sys.argv:
        from .qa_interface import run
        run(window)
    if '--qa-streaming' in sys.argv:
        from .qa_streaming import run
        run(window)
    if '--qa-stability' in sys.argv:
        from .qa_stability import run
        run(window)
    if '--qa-v2' in sys.argv:
        from .qa_v2 import run
        run(window)
    if "--self-test" in sys.argv:
        from .selftest import run_gui_test
        run_gui_test(window)
    if "--smoke-test" in sys.argv:
        def check():
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(DATA_DIR / "gui-smoke.png"))
            (DATA_DIR / "gui-smoke.json").write_text(
                __import__("json").dumps({"title": window.windowTitle(), "gpus": window.gpu.count(),
                    "microphones": window.mic.count(), "loopbacks": window.loop.count(),
                    "selected_gpu": window.gpu.currentText(), "languages": len(LANGUAGES)}), encoding="utf-8")
            window.close()
        QTimer.singleShot(1800, check)
    return app.exec()
