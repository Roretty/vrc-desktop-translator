import unittest
from unittest.mock import patch

from vrc_translator.config import AppConfig, AUTO_LANGUAGE
from vrc_translator.engine import LocalEngine
from vrc_translator.recognition import Recognition, UnrecognizedSpeech, resolve_recognition
from vrc_translator.sentences import SentenceBuffer


class AsrRecoveryTests(unittest.TestCase):
    def test_unknown_language_uses_fallback(self):
        engine = LocalEngine(AppConfig(asr_model='qwen3-asr-0.6b', fallback_asr_model='base'))
        engine.asr_device = object()
        expected = Recognition('Hello', '英語', .95, True)
        with patch('vrc_translator.engine.ready',return_value=True), patch.object(
            engine,'recognize_with',side_effect=[UnrecognizedSpeech('unknown'),expected]
        ) as recognize:
            self.assertEqual(engine.transcribe_result([0.1],16000,AUTO_LANGUAGE),expected)
            self.assertEqual([call.args[0] for call in recognize.call_args_list],['qwen3-asr-0.6b','base'])

    def test_bad_audio_does_not_poison_next_segment(self):
        engine = LocalEngine(AppConfig())
        with patch.object(engine,'recognize_with',side_effect=[
            UnrecognizedSpeech('bad audio'),Recognition('你好','中国語（簡体字）',1,False)
        ]):
            self.assertEqual(engine.transcribe_result([.1],16000,'中国語（簡体字）').text,'')
            self.assertEqual(engine.transcribe_result([.2],16000,'中国語（簡体字）').text,'你好')

    def test_empty_final_read_retains_valid_partial(self):
        buffer = SentenceBuffer(3)
        partial = Recognition('Hello and','英語',1,False)
        self.assertEqual(buffer.push([1],10,'id',False,1,lambda *_:partial),[])
        self.assertEqual(buffer.push([1,2],10,'id',True,2,lambda *_:Recognition('','英語',1,False)),[partial])

    def test_cantonese_routes_to_chinese_translation(self):
        self.assertEqual(resolve_recognition('你好',AUTO_LANGUAGE,'yue',0).language,'中国語（簡体字）')
