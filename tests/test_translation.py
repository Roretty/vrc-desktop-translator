import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from vrc_translator.config import AppConfig
from vrc_translator.catalog import VARIANTS, FAMILIES, DEFAULTS
from vrc_translator.backends import TranslationBackend, clean_translation, language_code, literal_names
from vrc_translator.dictionary import defaults, matches, protect_gemma, restore_terms, validate, hints, hy_hints
from vrc_translator.translation_server import LlamaTranslator, TranslationError
from vrc_translator.messages import format_translations
from vrc_translator.osc import VRChatOSC
from vrc_translator.hardware import GPU

HY_TEMPLATE='<｜hy_begin▁of▁sentence｜>{% for message in messages %}<｜hy_User｜>{{ message.content }}{% endfor %}<｜hy_Assistant｜>'
GEMMA_TEMPLATE='<bos><start_of_turn>user\n{{ messages[0].content[0].source_lang_code }} -> {{ messages[0].content[0].target_lang_code }}: {{ messages[0].content[0].text }}<end_of_turn>\n<start_of_turn>model\n'
QWEN_TEMPLATE='{% for m in messages %}<|im_start|>{{m.role}}\n{{m.content}}<|im_end|>\n{% endfor %}<|im_start|>assistant\n{% if enable_thinking is false %}<think>\n\n</think>\n\n{% endif %}'

class TranslationTests(unittest.TestCase):
    def test_four_families_and_legacy(self):
        self.assertTrue({'hy-mt2-1.8b','hy-mt2-7b','translategemma-4b','qwen3.5-9b'} <= FAMILIES.keys())
        for family,key in DEFAULTS.items(): self.assertEqual(VARIANTS[key].family,family)
        for variant in VARIANTS.values():
            self.assertEqual(len(variant.revision),40); self.assertTrue(variant.filename.endswith('.gguf'))

    def test_legacy_configuration_migrates_without_changes(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'settings.json'
            path.write_text(json.dumps({'chat_language':'英語','osc_enabled':True,'asr_model':'base'}),encoding='utf-8')
            with patch('vrc_translator.config.CONFIG_FILE',path): config=AppConfig.load()
            self.assertEqual(config.chat_targets(),['英語']); self.assertTrue(config.osc_enabled)
            self.assertEqual(config.asr_model,'base'); self.assertFalse(config.allow_cpu_offload)

    def test_targets_are_unique_and_ordered(self):
        c=AppConfig(chat_language='英語',chat_language_2='中国語（簡体字）',chat_language_3='英語')
        c.validate(); self.assertEqual(c.chat_targets(),['英語','中国語（簡体字）'])

    def test_resource_bounds(self):
        for key,value in [('context_size',50000),('max_output_tokens',9000),('max_cpu_layers',90),('gpu_layers',-2),('vram_margin_mb',0),('max_speech_s',0),('max_speech_s',21)]:
            with self.assertRaises(ValueError): AppConfig(**{key:value}).validate()

    def test_segment_and_subtitle_preferences_roundtrip(self):
        with tempfile.TemporaryDirectory() as root:
            with patch('vrc_translator.config.DATA_DIR',Path(root)),patch('vrc_translator.config.CONFIG_FILE',Path(root)/'settings.json'):
                c=AppConfig(max_speech_s=2,silence_ms=400,subtitle_enabled=False)
                c.save(); restored=AppConfig.load()
                self.assertEqual(restored.max_speech_s,2); self.assertEqual(restored.silence_ms,400)
                self.assertFalse(restored.subtitle_enabled)

    def test_hy_uses_user_only_reference_syntax(self):
        b=TranslationBackend('hy-mt2-1.8b',{'tokenizer.chat_template':HY_TEMPLATE})
        out=b.prepare('なんか重くない？','日本語','中国語（簡体字）')
        self.assertIn('重く 翻译成 卡',out['prompt'])
        self.assertTrue(out['prompt'].endswith('なんか重くない？<｜hy_Assistant｜>'))
        self.assertNotIn('<|im_start|>system',out['prompt'])

    def test_gemma_typed_languages_and_no_system_injection(self):
        b=TranslationBackend('translategemma-4b',{'tokenizer.chat_template':GEMMA_TEMPLATE})
        out=b.prepare('こんにちは','日本語','中国語（簡体字）',False)
        self.assertIn('ja -> zh-Hans: こんにちは',out['prompt'])
        self.assertNotIn('Reference',out['prompt']); self.assertEqual(out['temperature'],0)
        self.assertEqual(language_code('中国語（繁体字）'),'zh-TW')
        with self.assertRaises(ValueError): TranslationBackend('translategemma-4b',{'tokenizer.chat_template':HY_TEMPLATE})

    def test_qwen35_disables_thinking_through_template(self):
        b=TranslationBackend('qwen3.5-9b',{'tokenizer.chat_template':QWEN_TEMPLATE})
        out=b.prepare('え、行こうよ','日本語','英語')
        self.assertIn('<|im_start|>system',out['prompt'])
        self.assertTrue(out['prompt'].endswith('<think>\n\n</think>\n\n'))
        self.assertNotIn('/no_think',out['prompt'])

    def test_clean_output(self):
        self.assertEqual(clean_translation('<think>discard</think>翻訳結果：你好'),'你好')
        self.assertEqual(clean_translation('```text\n你好\n```'),'你好')
        for text in ('<think>unfinished','<|im_start|>assistant','〖翻译任务〗 hi',''):
            with self.assertRaises(ValueError): clean_translation(text)

    def test_dictionary_context_not_blind_replacement(self):
        with patch('vrc_translator.dictionary.load_entries',return_value=defaults()):
            self.assertEqual(matches('草原を歩く','日本語','中国語（簡体字）'),[])
            self.assertEqual(matches('WorldOfWarcraft','日本語','中国語（簡体字）'),[])
            self.assertEqual(matches('ワールド','日本語','英語'),[])
            text,mapping=protect_gemma('重いけどワールド巡りしよう','日本語','中国語（簡体字）')
            self.assertIn('重い',text); self.assertEqual(len(mapping),1)
            self.assertIn('逛世界',restore_terms(text,mapping))
            with self.assertRaises(ValueError): restore_terms('term dropped',mapping)
        validate(defaults())

    def test_three_language_message_and_atomic_queue(self):
        text=format_translations([('中国語（簡体字）','你好'),('中国語（繁体字）','你好'),('英語','Hi')])
        self.assertEqual(text,'ZH-CN: 你好 / ZH-TW: 你好 / EN: Hi')
        sender=VRChatOSC('127.0.0.1',19999)
        try:
            self.assertTrue(sender.send_chatbox('x'*144*11))
            before=list(sender.pending)
            self.assertFalse(sender.send_chatbox('y'*145)); self.assertEqual(list(sender.pending),before)
        finally: sender.close()  # Never tick: no packets sent.

    def test_incoming_dictionary_reverses_direction(self):
        with patch('vrc_translator.dictionary.load_entries',return_value=defaults()):
            incoming=hy_hints('今天很卡，换个房间吧。','中国語（簡体字）','日本語')
            self.assertIn('卡 translates to 重い',incoming)
            self.assertIn('房间 translates to インスタンス',incoming)
            self.assertNotIn('重い translates to 卡',incoming)
            self.assertIn('下线 translates to 落ちる',hy_hints('已经下线了','中国語（簡体字）','日本語'))
            self.assertIn('Chinese 卡 means Japanese 重い',hints('特别卡','中国語（簡体字）','日本語'))
            self.assertEqual(hy_hints('特别卡','中国語（簡体字）','英語'),'')

    def test_names_in_mixed_script_are_explicit(self):
        self.assertEqual(literal_names('MikaとJust H Partyに行ってくる。','日本語'),['Mika','Just H Party'])
        self.assertEqual(literal_names('I will visit my friend','英語'),[])
        b=TranslationBackend('hy-mt2-7b',{'tokenizer.chat_template':HY_TEMPLATE})
        self.assertIn('Mika 翻译成 Mika',b.prepare('Mikaに会おう','日本語','中国語（簡体字）')['prompt'])

    def test_auto_quant_never_switches_family_or_uses_cpu_by_default(self):
        c=AppConfig(translation_model='translategemma-4b-q8_0')
        t=LlamaTranslator(c,lambda s:None,threading.Event(),lambda m:None,device=GPU('GPU-test','test',6144))
        attempts=[]
        def start(key,context,cpu_fit=False):
            attempts.append((key,context,cpu_fit))
            if key!='translategemma-4b-q4_k_m': raise TranslationError('OOM simulated')
        with patch('vrc_translator.translation_server.ready',return_value=True),patch.object(t,'_start',side_effect=start): t.load()
        self.assertTrue(all(VARIANTS[key].family=='translategemma-4b' and not cpu for key,_,cpu in attempts))
        self.assertEqual(attempts[0][0],'translategemma-4b-q8_0')
        self.assertEqual(attempts[-1][0],'translategemma-4b-q4_k_m')

    def test_memory_failures_remain_recoverable(self):
        c=AppConfig(translation_model='hy-mt2-7b-q4_k_m',auto_quant=False)
        t=LlamaTranslator(c,lambda s:None,threading.Event(),lambda m:None,device=GPU('GPU-test','test',6144))
        with patch('vrc_translator.translation_server.ready',return_value=True),patch.object(t,'_start',side_effect=TranslationError('OOM')) as start:
            with self.assertRaisesRegex(TranslationError,'音声認識用CPU/GPU'): t.load()
            self.assertEqual(start.call_count,2)

    def test_stop_interrupts_load(self):
        event=threading.Event(); event.set()
        t=LlamaTranslator(AppConfig(),lambda s:None,event,lambda m:None)
        with self.assertRaises(TranslationError): t.cancel_check()

    def test_downloaded_real_templates_all_gui_languages(self):
        from vrc_translator.config import LANGUAGES
        from vrc_translator.models import ready,model_path
        from vrc_translator.gguf_meta import read_metadata
        checked=0
        for key in DEFAULTS.values():
            if not ready(key): continue
            backend=TranslationBackend(VARIANTS[key].family,read_metadata(model_path(key)))
            for name in LANGUAGES:
                with self.subTest(model=key,language=name):
                    payload=backend.prepare('こんにちは','日本語',name,False)
                    self.assertIn('こんにちは',payload['prompt'])
                    self.assertGreater(len(payload['prompt']),30)
            checked+=1
        if not checked: self.skipTest('Real model files not installed')

if __name__=='__main__': unittest.main()
