"""Isolated conversation layout check; no AI, audio capture, or OSC."""
import json
import os
import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontInfo, QTextLayout
from .config import DATA_DIR


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-conversation' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-conversation data directory required')

    deadline=time.monotonic()+45
    def check():
        report={}
        try:
            if window.detecting or not window.gpu.count():
                if time.monotonic()>deadline: raise RuntimeError('Device detection timed out')
                QTimer.singleShot(150,check); return
            window.log.clear()
            window.log.add_translation('incoming','今天有点卡，要不要换个房间？',
                [('日本語','今日はちょっと重いね。別のインスタンスに移る？')],.2,False,'自動: 中国語')
            window.log.add_translation('outgoing','うん、とりあえずフレンドのところへ行こう。',
                [('中国語（簡体字）','嗯，先去朋友那边吧。'),('英語',"Yeah, let's join our friend for now.")],.3)
            window.log.add_translation('incoming','好的，等我一下。',[('日本語','うん、ちょっと待って。')],.2)
            window.log.add_translation('outgoing','ゆっくりで大丈夫。着いたら教えてね。',
                [('中国語（簡体字）','慢慢来就好。到了告诉我哦。')],.3,True)
            for word in ('今日は','うん、ちょっと'):
                assert not window.log.document().find(word).blockFormat().alignment() & Qt.AlignRight
            for word in ('とりあえず','Yeah,','慢慢来'):
                assert window.log.document().find(word).blockFormat().alignment() & Qt.AlignRight
            for width,height,name in [(1100,780,'conversation'),(800,640,'compact')]:
                window.resize(width,height); QApplication.processEvents()
                assert window.log.geometry().bottom()<window.compose_text.geometry().top()
                window.grab().save(str(DATA_DIR/f'{name}.png'))
            for i in range(window.tabs.count()):
                window._show_settings(i); QApplication.processEvents()
                window.grab().save(str(DATA_DIR/f'settings-{i}.png'))
            window._show_performance(dict(model='hy-mt2-1.8b',quant='Q8_0',compute_backend='cuda',
                compute_device='NVIDIA GeForce RTX 3050',asr_compute_backend='cpu',asr_device='CPU',
                load_seconds=1.73,ttft_seconds=.05,translation_seconds=.16,tokens_per_second=66.7,
                gpu_percent=42,vram_mb=2858,vram_total_mb=6144,cpu_percent=1.7,ram_mb=3202))
            QApplication.processEvents(); window.grab().save(str(DATA_DIR/'performance-example.png'))
            report['performance_example']='synthetic values; no model loaded'
            window._show_settings(3); QApplication.processEvents()
            assert not window.advanced_settings.isVisible()
            window.advanced_toggle.click(); QApplication.processEvents()
            assert window.advanced_settings.isVisible()
            window.grab().save(str(DATA_DIR/'settings-advanced.png'))
            window.advanced_toggle.click()
            assert not window.compute_note.isVisible() and not window.system_label.isVisible()
            window._show_conversation()
            font=QFontInfo(window.compose_text.font())
            glyph_fonts={}
            for name,widget in [('compose',window.compose_text),('label',window.settings_title),
                                ('switch',window.fields['allow_cpu_offload']),('number',window.fields['context_size'])]:
                layout=QTextLayout('日本語 ABC 012',widget.font())
                layout.beginLayout(); layout.createLine(); layout.endLayout()
                glyph_fonts[name]=sorted({run.rawFont().familyName() for run in layout.glyphRuns()})
            report.update(success=True,incoming='left',outgoing='right',font=font.family(),
                          font_weight=font.weight(),asr_choice=window.asr_gpu.currentData(),glyph_fonts=glyph_fonts)
        except Exception:
            import traceback
            report.update(success=False,error=traceback.format_exc())
        finally:
            if report:
                (DATA_DIR/'conversation-ui.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                window.close()

    QTimer.singleShot(1500,check)
