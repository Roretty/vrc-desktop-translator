import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QListView, QLabel
from PySide6.QtTest import QTest
from PySide6.QtGui import QPalette
from vrc_translator.app import App, STYLE
from vrc_translator.chat_ui import ConversationLog
from vrc_translator.config import AppConfig, AUTO_LANGUAGE
from vrc_translator.hardware import GPU
from vrc_translator.dictionary_ui import DictionaryDialog
from vrc_translator.interface import Switch
from vrc_translator.slider_ui import SensitivityControl
from vrc_translator.theme import load_fonts


class UiTests(unittest.TestCase):
    def test_api_page_settings_and_profile_editor_save_without_changing_audio_settings(self):
        from vrc_translator.api_ui import ProfileDialog
        from vrc_translator.profiles import ProfileStore,defaults
        from vrc_translator.text_policy import translate_structure
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch('vrc_translator.api_ui.DATA_DIR',root),patch.object(App,'_refresh'):
                AppConfig(silence_ms=646,max_speech_s=7).save(); window=App()
                try:
                    self.assertEqual(window.tabs.tabText(4),'翻訳API')
                    page=window.api_page; self.assertIsNone(page.server)
                    page.fields['api_port'].setValue(9876); page.fields['api_key'].setText('local-test-key')
                    window._save_settings(); saved=AppConfig.load()
                    self.assertEqual((saved.api_port,saved.api_key),(9876,'local-test-key'))
                    self.assertEqual((saved.silence_ms,saved.max_speech_s),(646,7))
                    dialog=ProfileDialog(defaults()['hypixel-skyblock'],window)
                    dialog.prompt.setPlainText('Keep gameplay meaning.'); dialog.tokens.setValue(128)
                    dialog.table.item(0,1).setText('ジョージ'); dialog.save()
                    profile=ProfileStore(root/'profiles.json').load()['hypixel-skyblock']
                    self.assertEqual(profile['max_tokens'],128); self.assertEqual(profile['prompt'],'Keep gameplay meaning.')
                    self.assertEqual(translate_structure('Talk to George','英語','日本語',profile,Mock()),'ジョージに話しかける')
                    dialog.close()
                finally: window.timer.stop(); window.close()

    def test_audio_settings_grouping_and_live_sensitivity_preserve_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(silence_ms=646,max_speech_s=7,osc_port=9010,vad_threshold=.023,incoming_vad_threshold=.06).save()
                window=App()
                try:
                    self.assertEqual(window.tabs.tabText(0),'音声・スピーカーの設定')
                    for widget in (window.fields['vad_threshold'],window.fields['incoming_vad_threshold'],
                                   window.fields['silence_s'],window.fields['max_speech_s'],window.fields['sentence_boundaries'],window.fields['osc_port'],
                                   window.playback_note,window.osc_note):
                        self.assertTrue(window.settings.isAncestorOf(widget))
                        self.assertFalse(window.detail_widget.isAncestorOf(widget))
                    for group in (window.audio_device_settings,window.audio_timing_settings,window.osc_settings):
                        group.setEnabled(False)
                    self.assertFalse(window.fields['silence_s'].isEnabled())
                    self.assertFalse(window.fields['osc_port'].isEnabled())
                    self.assertTrue(window.fields['vad_threshold'].isEnabled())
                    self.assertTrue(window.fields['incoming_vad_threshold'].isEnabled())
                    self.assertTrue(window.fields['subtitle_background_opacity'].isEnabled())
                    window._save_settings(); saved=AppConfig.load()
                    self.assertEqual((saved.silence_ms,saved.max_speech_s,saved.osc_port),(646,7,9010))
                    self.assertEqual((saved.vad_threshold,saved.incoming_vad_threshold),(.023,.06))
                    self.assertTrue(saved.sentence_boundaries)
                    window.fields['sentence_boundaries'].setChecked(False); window._save_settings()
                    self.assertFalse(AppConfig.load().sentence_boundaries)
                finally: window.timer.stop(); window.close()

    def test_performance_maps_translation_and_asr_devices_and_unknown_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                window=App()
                try:
                    self.assertIn('モデルの応答速度：—',window.performance_label.text())
                    window._show_performance(dict(model='hy-mt2-1.8b',quant='Q8_0',compute_backend='cuda',
                        compute_device='GPU A',asr_compute_backend='cuda',asr_device='GPU B',
                        load_seconds=1.73,ttft_seconds=.05,translation_seconds=.16,tokens_per_second=66.7,
                        gpu_percent=42,vram_mb=2858,vram_total_mb=6144,asr_gpu_percent=11,
                        asr_vram_mb=500,asr_vram_total_mb=8192,cpu_percent=1.7,ram_mb=3202))
                    text=window.performance_label.text(); self.assertEqual(len(text.splitlines()),12)
                    for line in ('モデル：Hy-MT2-1.8B / Q8_0','モデルの読込速度：1.73秒',
                                 'モデルの応答速度：0.05秒','翻訳速度：0.16秒（66.7 tokens/s）',
                                 '翻訳で使用中のCPU/GPU：GPU A','翻訳で使用中のGPU使用率：42%',
                                 '翻訳で使用中のVRAM使用量：2858 / 6144 MB',
                                 '音声認識で使用中のCPU/GPU：GPU B','音声認識で使用中のGPU使用率：11%',
                                 '音声認識で使用中のVRAM使用量：500 / 8192 MB',
                                 'CPU使用率：1.7%','メモリ使用量：3202 MB'):
                        self.assertIn(line,text)
                    window._show_performance(dict(compute_backend='vulkan',compute_device='iGPU',
                                                  asr_compute_backend='cpu',asr_device='CPU'))
                    text=window.performance_label.text()
                    self.assertIn('翻訳で使用中のGPU使用率：—',text)
                    self.assertIn('翻訳で使用中のVRAM使用量：—',text)
                    self.assertIn('音声認識で使用中のGPU使用率：—',text)
                    self.assertIn('音声認識で使用中のVRAM使用量：—',text)
                    self.assertNotIn('2858',text); self.assertNotIn('500',text)
                finally: window.timer.stop(); window.close()

    def test_silence_seconds_preserve_legacy_milliseconds_and_roundtrip_without_changing_upper_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(silence_ms=646,max_speech_s=7).save(); window=App()
                try:
                    field=window.fields['silence_s']; self.assertAlmostEqual(field.value(),.646)
                    self.assertEqual(window._read_config().silence_ms,646)
                    for seconds,ms in ((.25,250),(.45,450),(2.0,2000)):
                        field.setValue(seconds); window._save_settings(); saved=AppConfig.load()
                        self.assertEqual(saved.silence_ms,ms); self.assertEqual(saved.max_speech_s,7)
                        self.assertEqual(window._read_config().silence_ms,ms)
                    self.assertNotIn('silence_s',(root/'settings.json').read_text(encoding='utf-8'))
                finally: window.timer.stop(); window.close()

    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication(['ui-tests','-platform','offscreen'])
        cls.qt.setStyle('Fusion'); cls.qt.setStyleSheet(STYLE)

    def test_themed_choice_popup_preserves_keyboard_selection_and_item_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig().save(); window=App(); window.show(); self.qt.processEvents()
                try:
                    field=window.fields['chat_language']
                    self.assertIsInstance(field.view(),QListView)
                    original=field.currentIndex(); selected=field.itemData(original+1)
                    field.showPopup(); QTest.qWait(80)
                    QTest.keyClick(field.view(),Qt.Key_Down); QTest.keyClick(field.view(),Qt.Key_Return)
                    self.assertEqual(field.currentData(),selected)
                    field.showPopup(); QTest.qWait(80); QTest.keyClick(field.view(),Qt.Key_Escape)
                    self.assertEqual(field.currentData(),selected)
                    window._save_settings()
                    self.assertEqual(AppConfig.load().chat_language,selected)
                finally: window.timer.stop(); window.close()

    def test_switch_knob_mouse_and_keyboard_preserve_checkbox_behavior(self):
        switch=Switch('スイッチ確認',show_icon=False); switch.resize(420,46); switch.show()
        try:
            QTest.mouseClick(switch,Qt.LeftButton)
            QTest.qWait(180)
            self.assertTrue(switch.isChecked()); self.assertAlmostEqual(switch.position,1.0)
            switch.setFocus(); QTest.keyClick(switch,Qt.Key_Space); QTest.qWait(180)
            self.assertFalse(switch.isChecked()); self.assertAlmostEqual(switch.position,0.0)
            switch.setEnabled(False); QTest.mouseClick(switch,Qt.LeftButton)
            self.assertFalse(switch.isChecked())
        finally: switch.close()

    def test_live_sensitivities_and_meters_are_independent_for_each_capture_direction(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(osc_enabled=False,vad_threshold=.009).save(); window=App()
                try:
                    window.state='running'
                    for group in (window.audio_device_settings,window.audio_timing_settings,window.osc_settings,window.detail_widget):
                        group.setEnabled(False)
                    field=window.fields['vad_threshold']; self.assertIsInstance(field,SensitivityControl)
                    self.assertTrue(field.isEnabled()); self.assertEqual(field.value(),.009)
                    capture=Mock(direction='outgoing'); speaker_capture=Mock(direction='incoming')
                    window.captures=[capture,speaker_capture]; field.set_monitoring(True)
                    speaker=window.fields['incoming_vad_threshold']; speaker.set_monitoring(True)
                    window.events.put(('capture',(window.generation,'level',('outgoing',.025))))
                    window.events.put(('capture',(window.generation,'level',('incoming',.2))))
                    window.events.put(('capture',(window.generation-1,'level',('outgoing',.3))))
                    window._poll(); self.assertEqual(field.slider.level,.025)
                    self.assertEqual(speaker.slider.level,.2)
                    self.assertGreater(field.slider.level,field.value())
                    self.assertEqual(window.sensitivity_settings.title(),'マイク感度')
                    self.assertFalse(window.sensitivity_settings.findChildren(QLabel))
                    self.assertFalse(window.speaker_sensitivity_settings.findChildren(QLabel))
                    field.setValue(.05); capture.set_threshold.assert_called_once_with(.05)
                    speaker_capture.set_threshold.assert_not_called()
                    speaker.setValue(.03); speaker_capture.set_threshold.assert_called_once_with(.03)
                    capture.set_threshold.assert_called_once_with(.05)
                    self.assertLess(field.slider.level,field.value())
                    window._save_sensitivity(); saved=AppConfig.load()
                    self.assertEqual((saved.vad_threshold,saved.incoming_vad_threshold),(.05,.03))
                    field.set_monitoring(False); self.assertEqual(field.slider.level,0)
                    self.assertEqual(speaker.slider.level,.2)
                    speaker.set_monitoring(False); self.assertEqual(speaker.slider.peak_level,0)
                finally:
                    window.state='idle'; window.captures=[]; window.sensitivity_save_timer.stop(); window.timer.stop(); window.close()

    def test_legacy_common_threshold_migrates_and_new_speaker_value_roundtrips_independently(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'):
                (root/'settings.json').write_text('{"vad_threshold":0.023}',encoding='utf-8')
                config=AppConfig.load()
                self.assertEqual((config.vad_threshold,config.incoming_vad_threshold),(.023,.023))
                config.incoming_vad_threshold=.07; config.save(); loaded=AppConfig.load()
                self.assertEqual((loaded.vad_threshold,loaded.incoming_vad_threshold),(.023,.07))
                for invalid in (0,.301,float('nan')):
                    loaded.incoming_vad_threshold=invalid
                    with self.assertRaises(ValueError): loaded.validate()

    def test_audio_peak_is_held_briefly_then_falls_and_clears_on_stop(self):
        with patch('vrc_translator.slider_ui.time.monotonic',return_value=0) as clock:
            field=SensitivityControl(.009); field.set_monitoring(True)
            field.set_level(.1); clock.return_value=.2; field.set_level(.002)
            self.assertEqual(field.slider.level,.002); self.assertEqual(field.slider.peak_level,.1)
            clock.return_value=1.2; field.set_level(.002)
            self.assertLess(field.slider.peak_level,.1)
            field.set_monitoring(False)
            self.assertEqual((field.slider.level,field.slider.peak_level),(0,0))
            field.close()

    def test_model_summary_fits_sidebar_for_all_models_and_large_asr(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig().save(); window=App(); window.resize(800,640); window.show()
                try:
                    window.asr.setCurrentIndex(window.asr.findData('large-v3-turbo'))
                    for index in range(window.translation.count()):
                        window.translation.setCurrentIndex(index); self.qt.processEvents()
                        label=window.model_summary
                        self.assertIn('音声認識: large-v3-turbo',label.text())
                        self.assertEqual(len(label.text().splitlines()),3)
                        self.assertLessEqual(label.width(),window.sidebar_scroll.viewport().width())
                        self.assertGreaterEqual(label.height(),label.heightForWidth(label.width()))
                finally: window.timer.stop(); window.close()

    def test_advanced_settings_are_hidden_without_changing_saved_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(gpu_layers=27,max_cpu_layers=6,allow_cpu_offload=True).save()
                window=App(); window.show(); window._show_settings(3); self.qt.processEvents()
                try:
                    self.assertFalse(window.advanced_settings.isVisible())
                    self.assertIsInstance(window.fields['allow_cpu_offload'],Switch)
                    self.assertIn('GPUのメモリが足りないとき、CPUも使う',window.fields['allow_cpu_offload'].text())
                    self.assertTrue(window.fields['allow_cpu_offload'].isChecked())
                    window.advanced_toggle.click(); self.qt.processEvents()
                    self.assertTrue(window.advanced_settings.isVisible())
                    self.assertTrue(window.fields['gpu_layers'].isVisible())
                    window.advanced_toggle.click(); window._save_settings()
                    saved=AppConfig.load()
                    self.assertEqual((saved.gpu_layers,saved.max_cpu_layers),(27,6))
                    self.assertTrue(saved.allow_cpu_offload)
                    for key in ('subtitle_show_source','subtitle_show_translation','glossary_enabled','auto_quant'):
                        self.assertIsInstance(window.fields[key],Switch)
                    window._show_performance({'gpu_layers':27,'cpu_layers':6,'total_layers':33,'compute_backend':'cuda','compute_device':'GPU A'})
                    self.assertIn('翻訳で使用中のCPU/GPU：GPU A（GPUとCPU）',window.performance_label.text())
                    self.assertNotIn('ブロック',window.performance_label.text())
                finally: window.timer.stop(); window.close()

    def test_conversation_escapes_untrusted_text_and_bounds_history(self):
        log=ConversationLog()
        log.add_translation('incoming','<img src="https://invalid.example/a.png">',
                            [('日本語','<b>太字ではない</b>')],.5)
        self.assertIn('<img src=',log.toPlainText())
        self.assertIn('<b>太字ではない</b>',log.toPlainText())
        self.assertNotIn('<img ',log.toHtml())
        for i in range(180): log.appendPlainText(f'notice {i}')
        self.assertEqual(len(log.entries),160)
        self.assertNotIn('notice 19\n',log.toPlainText())
        log.clear(); self.assertEqual(len(log.entries),0); log.close()

    def test_conversation_follows_new_entries_even_after_scrolling_up(self):
        log = ConversationLog()
        log.resize(390, 180)
        log.show()
        try:
            for i in range(165):
                log.appendPlainText(f'Previous message {i}')
            self.qt.processEvents()
            bar = log.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            for update in (
                lambda: log.add_translation('incoming', 'New incoming', [('日本語', '受信した訳文')], .2),
                lambda: log.add_translation('outgoing', 'New outgoing', [('英語', 'New translation')], .2),
                lambda: log.appendPlainText('Newest notice'),
            ):
                bar.setValue(0)
                update()
                self.qt.processEvents()
                self.assertEqual(bar.value(), bar.maximum())
        finally:
            log.close()

    def test_conversation_direction_applies_to_source_targets_and_test_input(self):
        log=ConversationLog()
        try:
            log.add_translation('incoming','收到的原文',[('日本語','受信した訳文')],.2)
            log.add_translation('outgoing','送信する原文',
                                [('中国語（簡体字）','发送的译文'),('英語','Outgoing translation')],.3,True)
            log.appendPlainText('状態通知')
            for text in ('相手 ·','收到的原文','受信した訳文','状態通知'):
                self.assertFalse(log.document().find(text).blockFormat().alignment() & Qt.AlignRight)
            for text in ('自分 ·','送信する原文','发送的译文','Outgoing translation'):
                self.assertTrue(log.document().find(text).blockFormat().alignment() & Qt.AlignRight)
        finally: log.close()

    def test_dictionary_light_table_and_editor_use_black_text(self):
        entries=[dict(enabled=True,source='ワールド|World',simplified='地图',traditional='地圖',kind='用語',note='VRChat world.')]
        with patch('vrc_translator.dictionary_ui.load_entries',return_value=entries),patch('vrc_translator.dictionary_ui.save_entries') as save:
            dialog=DictionaryDialog(); dialog.show(); self.qt.processEvents()
            try:
                self.assertEqual(dialog.table.palette().color(QPalette.Text).name(),'#000000')
                self.assertEqual(dialog.table.palette().color(QPalette.Base).name(),'#ffffff')
                self.assertEqual(dialog.table.horizontalHeader().palette().color(QPalette.WindowText).name(),'#000000')
                self.assertEqual(dialog.table.verticalHeader().palette().color(QPalette.WindowText).name(),'#000000')
                self.assertEqual(dialog.table.palette().color(QPalette.HighlightedText).name(),'#000000')
                dialog.table.editItem(dialog.table.item(0,1)); self.qt.processEvents()
                editor=dialog.table.findChild(QLineEdit)
                self.assertIsNotNone(editor)
                self.assertEqual(editor.palette().color(QPalette.Text).name(),'#000000')
                editor.clearFocus(); self.qt.processEvents()
                dialog.save(); save.assert_called_once_with(entries)
            finally: dialog.close()

    def test_compact_layout_and_existing_settings_survive(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(incoming_language=AUTO_LANGUAGE,chat_language_2='英語',max_speech_s=4,subtitle_enabled=False).save()
                window=App(); window.show(); window.resize(800,640); window.test_toggle.click()
                self.qt.processEvents()
                try:
                    self.assertEqual(window.fields['incoming_language'].currentData(),AUTO_LANGUAGE)
                    self.assertEqual(window.fields['chat_language_2'].currentData(),'英語')
                    self.assertFalse(window.subtitle_box.isChecked())
                    self.assertLess(window.log.geometry().bottom(),window.compose_text.geometry().top())
                    self.assertLess(window.test_panel.geometry().bottom(),window.centralWidget().height())
                    self.assertEqual(window.send_button.text(),'翻訳')
                    window.osc_box.setChecked(True)
                    self.assertEqual(window.send_button.text(),'送信')
                    window.osc_box.setChecked(False)
                    window._collapse_sidebar(); self.qt.processEvents()
                    self.assertEqual(window.sidebar_stack.width(),64)
                    self.assertTrue(window.sidebar_rail.isVisible())
                    window._show_settings(2); self.qt.processEvents()
                    self.assertIs(window.pages.currentWidget(),window.settings_dialog)
                    self.assertFalse(window.settings_dialog.isWindow())
                    self.assertEqual(window.sidebar_stack.width(),246)
                    self.assertTrue(window.settings_nav_buttons[2].isChecked())
                    self.assertFalse(window.fields['max_speech_s'].isVisible())
                    window._show_settings(0); self.qt.processEvents()
                    self.assertTrue(window.settings_nav_buttons[0].isChecked())
                    self.assertTrue(window.fields['max_speech_s'].isVisible())
                    window._save_settings()
                    restored=AppConfig.load()
                    self.assertEqual(restored.max_speech_s,4)
                    self.assertEqual(restored.incoming_language,AUTO_LANGUAGE)
                    self.assertEqual(restored.chat_language_2,'英語')
                    self.assertFalse(window.settings_dialog.isVisible())
                    self.assertIs(window.pages.currentWidget(),window.conversation_page)
                    self.assertTrue(restored.sidebar_collapsed)
                    self.assertEqual(window.sidebar_stack.width(),64)
                    window._collapse_sidebar(); window.pin_box.setChecked(True)
                    self.assertTrue(AppConfig.load().main_on_top)
                    window.pin_box.setChecked(False)
                finally: window.timer.stop(); window.close()

    def test_live_overlay_preferences_and_incoming_history_routing(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(osc_enabled=False).save()
                window=App(); window.osc=Mock(); window.state='running'; window.detail_widget.setEnabled(False)
                try:
                    self.assertTrue(window.subtitle_settings.isEnabled())
                    window.fields['subtitle_show_source'].setChecked(True)
                    for i in range(6):
                        window.events.put(('recognition',{'direction':'incoming','language':'英語','automatic':True,'probability':.9}))
                        window.events.put(('translation',('incoming',f'source {i}',[('日本語',f'訳文{i}')],.5,False)))
                    window._poll(); self.qt.processEvents()
                    self.assertEqual(len(window.subtitle.visible_entries),4)
                    self.assertIn('source 5',window.subtitle.visible_text())
                    self.assertEqual(window.subtitle.visible_entries[-1].source_language,'英語')
                    window.fields['subtitle_history_count'].setValue(2)
                    self.assertEqual(len(window.subtitle.visible_entries),2)
                    self.assertEqual(AppConfig.load().subtitle_history_count,2)
                    window.subtitle_box.setChecked(False)
                    window.events.put(('translation',('incoming','hidden source',[('日本語','隠れた訳文')],.5,False)))
                    window._poll(); self.assertFalse(window.subtitle.isVisible())
                    window._show_subtitle_history(); self.assertIn('隠れた訳文',window.subtitle.visible_text())
                    window.osc.send_chatbox.assert_not_called()
                    window._clear_history(); self.assertFalse(window.subtitle.entries)
                finally:
                    window.state='idle'; window.timer.stop(); window.close()

    def test_other_pc_cpu_selection_and_resize_save_without_resetting_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(gpu_uuid='GPU-old',max_speech_s=7,subtitle_history_count=6).save()
                window=App()
                try:
                    window._apply_devices(([],[],[GPU('cpu','Test CPU',0,'cpu','none')],
                        {'cpu':'Test CPU','cores':4,'threads':8,'ram_gb':16,'adapters':[]},''))
                    self.assertEqual(window.gpu.currentData(),'cpu'); self.assertIn('CPU',window.compute_note.text())
                    window._subtitle_resized(10,20,800,500)
                    saved=AppConfig.load()
                    self.assertEqual((saved.subtitle_width,saved.subtitle_height),(800,500))
                    self.assertEqual(saved.gpu_uuid,'cpu'); self.assertEqual(saved.max_speech_s,7)
                    self.assertEqual(saved.subtitle_history_count,6)
                finally: window.timer.stop(); window.close()

    def test_independent_compute_choices_and_simplified_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch('vrc_translator.config.DATA_DIR',root),patch('vrc_translator.config.CONFIG_FILE',root/'settings.json'),patch.object(App,'_refresh'):
                AppConfig(gpu_uuid='GPU-old',subtitle_history_count=9).save()
                window=App(); window.show()
                try:
                    devices=[GPU('GPU-old','3050',6144),GPU('GPU-second','5080',16384),
                             GPU('vulkan:test:0','Integrated',4096,'vulkan','Vulkan0'),GPU('cpu','CPU',0,'cpu','none')]
                    window._apply_devices(([],[],devices,{'cpu':'CPU','cores':8,'threads':16,'ram_gb':96,'adapters':[]},''))
                    self.assertEqual(window.asr_gpu.currentData(),'GPU-old')
                    self.assertEqual(window.asr_gpu.findData('vulkan:test:0'),-1)
                    window.gpu.setCurrentIndex(window.gpu.findData('cpu'))
                    self.assertEqual(window.asr_gpu.currentData(),'GPU-old')
                    window.asr_gpu.setCurrentIndex(window.asr_gpu.findData('GPU-second'))
                    saved=window._read_config(); saved.save()
                    self.assertEqual((saved.gpu_uuid,saved.asr_gpu_uuid),('cpu','GPU-second'))
                    self.assertEqual(AppConfig.load().asr_gpu_uuid,'GPU-second')
                    self.assertEqual(saved.subtitle_history_count,9)
                    self.assertEqual(window.fields['outgoing_enabled'].text(),'マイク')
                    self.assertEqual(window.fields['incoming_enabled'].text(),'スピーカー翻訳')
                    self.assertIn('翻訳先言語を追加',window.extra_button.text())
                    self.assertIn('音声入力待ち',window.detected_label.text())
                    self.assertFalse(window.system_label.isVisible())
                    self.assertFalse(window.compute_note.isVisible())
                    self.assertNotIn('再検証',window.download_button.text())
                    self.assertEqual(window.fields['gpu_layers'].text(),'すべて（推奨）')
                finally: window.timer.stop(); window.close()
