"""Synthetic overlay UI regression. Does not load AI, capture audio, or send OSC."""
import json
import os
from PySide6.QtCore import QTimer
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from .config import DATA_DIR, AppConfig


def run(window):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-subtitles' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-subtitles data directory required')
    report={'checks':[]}

    def check(name):
        QApplication.processEvents()
        s=window.subtitle
        report['checks'].append({'name':name,'shown':s.isVisible(),'entries':len(s.visible_entries),
            'text':s.visible_text(),'width':s.width(),'height':s.height(),
            'instructions_visible':not s.hint.isHidden(),
            'scroll_max':s.scroll.verticalScrollBar().maximum()})
        assert (not s.hint.isHidden())==(s.preview_entries is not None)
        if s.isVisible():
            assert any(screen.availableGeometry().contains(s.geometry()) for screen in QApplication.screens())
            s.grab().save(str(DATA_DIR/f'{name}.png'))

    def test():
        try:
            window.osc_box.setChecked(False); window.subtitle_box.setChecked(True)
            for key,value in [('subtitle_font_size',26),('subtitle_width',900),('subtitle_history_count',4)]:
                window.fields[key].setValue(value)
            window.fields['subtitle_show_source'].setChecked(True)
            window.fields['subtitle_show_languages'].setChecked(True)
            # Use the real event routing while keeping capture/AI/OSC entirely inactive.
            window.state='running'; window.detail_widget.setEnabled(False)
            assert window.subtitle_settings.isEnabled()
            samples=[('今天有点卡。','今日は少し重いね。'),('要不要换个房间？','別のインスタンスに移る？'),
                     ('我先去朋友那边。','先にフレンドのところへ行くね。'),('好的，等我一下。','うん、ちょっと待って。')]
            for source,target in samples:
                window.events.put(('recognition',{'direction':'incoming','language':'中国語（簡体字）','automatic':True,'probability':.95}))
                window.events.put(('translation',('incoming',source,[('日本語',target)],.5,True)))
            window._poll(); check('bilingual-four')
            assert len(window.subtitle.visible_entries)==4
            assert len(window.subtitle.text_labels)==8
            window._show_settings(2); QApplication.processEvents()
            window.grab().save(str(DATA_DIR/'settings.png')); window._show_conversation()
            window.fields['subtitle_show_translation'].setChecked(False); check('source-only')
            assert '原文' in window.subtitle.visible_text() and '訳文' not in window.subtitle.visible_text()
            window.fields['subtitle_show_translation'].setChecked(True)
            window.fields['subtitle_show_source'].setChecked(False)
            window.fields['subtitle_show_languages'].setChecked(False); check('translation-only')
            assert window.subtitle.visible_text()=='\n'.join(t for _,t in samples)
            window.fields['subtitle_history_count'].setValue(1); check('one-entry')
            assert window.subtitle.visible_text()==samples[-1][1]
            window.fields['subtitle_history_count'].setValue(4)
            window.subtitle.timer.timeout.emit(); assert not window.subtitle.isVisible()
            window._show_subtitle_history(); check('recalled')
            assert window.subtitle.isVisible() and len(window.subtitle.visible_entries)==4
            window.fields['subtitle_show_translation'].setChecked(False)
            assert not window.subtitle.isVisible()
            window.fields['subtitle_show_source'].setChecked(True); window._show_subtitle_history()
            window.fields['subtitle_history_count'].setValue(10); window.fields['subtitle_font_size'].setValue(64)
            for _ in range(10): window.subtitle.add_translation('长文测试。'*80,'長文のテストです。'*80)
            check('long-history'); assert window.subtitle.scroll.verticalScrollBar().maximum()>0
            # Restore a readable preview of the actual new layout.
            window.fields['subtitle_font_size'].setValue(26); window.fields['subtitle_history_count'].setValue(4)
            window.fields['subtitle_show_translation'].setChecked(True); window.fields['subtitle_show_languages'].setChecked(True)
            window.subtitle.clear_history()
            for source,target in samples: window.subtitle.add_translation(source,target,'中国語','日本語')
            window._preview(); assert len(window.subtitle.entries)==4
            check('sample-overlay')
            window._show_subtitle_history(); check('final-overlay')
            assert AppConfig.load().subtitle_history_count==4 and AppConfig.load().subtitle_show_source
            window.subtitle_box.setChecked(False); assert not window.subtitle.isVisible()
            window.subtitle.add_translation('新しい原文','新しい訳文',show=False)
            window._show_subtitle_history(); assert window.subtitle.visible_entries[-1].translation=='新しい訳文'
            s=window.subtitle; bounds=s._screen_geometry()
            s.move(bounds.x()+30,bounds.y()+30); s.config.subtitle_x,s.config.subtitle_y=s.x(),s.y()
            before=s.size(); corner=QPoint(s.width()-3,s.height()-3); end=corner+QPoint(100,60)
            QTest.mousePress(s,Qt.LeftButton,pos=corner); QTest.mouseMove(s,end); QTest.mouseRelease(s,Qt.LeftButton,pos=end)
            QApplication.processEvents(); fixed=s.size(); check('resized-overlay')
            assert fixed.width()>before.width() and fixed.height()>before.height()
            saved=AppConfig.load(); assert (saved.subtitle_width,saved.subtitle_height)==(fixed.width(),fixed.height())
            s.add_translation('下一个字幕','次の字幕','中国語','日本語'); QApplication.processEvents()
            assert s.size()==fixed
            window.fields['subtitle_height'].setValue(0); assert AppConfig.load().subtitle_height==0
            window._clear_history(); assert not window.subtitle.entries
            report['success']=True
        except Exception:
            import traceback
            report.update(success=False,error=traceback.format_exc())
        finally:
            window.state='idle'
            (DATA_DIR/'subtitles.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            window.close()
    QTimer.singleShot(1300,test)
