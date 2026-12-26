import queue
import threading
import time
import unittest
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np
from vrc_translator.config import AppConfig, AUTO_LANGUAGE
from vrc_translator.engine import LocalEngine, worker_main
from vrc_translator.recognition import Recognition, resolve_recognition


class RecognitionTests(unittest.TestCase):
    def test_auto_only_allowed_as_incoming_source(self):
        AppConfig(incoming_language=AUTO_LANGUAGE).validate()
        for key in ('mic_language','subtitle_language','chat_language','chat_language_2'):
            with self.assertRaises(ValueError): AppConfig(**{key:AUTO_LANGUAGE}).validate()

    def test_auto_whisper_parameter_and_detected_source(self):
        engine=LocalEngine(AppConfig())
        engine.asr=Mock()
        engine.asr.transcribe.return_value=(iter([SimpleNamespace(text='你好',no_speech_prob=.1)]),
                                           SimpleNamespace(language='zh',language_probability=.96))
        result=engine.transcribe_result(np.zeros(16000),16000,AUTO_LANGUAGE)
        self.assertIsNone(engine.asr.transcribe.call_args.kwargs['language'])
        self.assertEqual(result.language,'中国語（簡体字）'); self.assertTrue(result.automatic)
        self.assertEqual(result.probability,.96); self.assertEqual(result.text,'你好')

    def test_fixed_language_preserves_legacy_behavior(self):
        engine=LocalEngine(AppConfig()); engine.asr=Mock()
        engine.asr.transcribe.return_value=(iter([SimpleNamespace(text='你好',no_speech_prob=.1)]),
                                           SimpleNamespace(language='zh',language_probability=1))
        self.assertEqual(engine.transcribe(np.zeros(16000),16000,'中国語（繁体字）'),'你好')
        self.assertEqual(engine.asr.transcribe.call_args.kwargs['language'],'zh')
        self.assertEqual(resolve_recognition('你好','中国語（繁体字）','zh',1).language,'中国語（繁体字）')

    def test_unsupported_language_does_not_guess_chinese(self):
        with self.assertRaisesRegex(ValueError,'ar'):
            resolve_recognition('مرحبا',AUTO_LANGUAGE,'ar',.91)
        self.assertFalse(resolve_recognition('',AUTO_LANGUAGE,'ar',.3).text)

    def test_detection_changes_per_utterance_and_routes_to_translation(self):
        config=AppConfig(incoming_language=AUTO_LANGUAGE)
        jobs=queue.Queue(); events=queue.Queue(); stop=threading.Event()
        for _ in range(2): jobs.put(('incoming',np.zeros(16000),16000,'',time.monotonic(),True))
        engine=Mock(); engine.transcribe_result.side_effect=[
            Recognition('你好','中国語（簡体字）',.9,True),Recognition('Hello','英語',.95,True)]
        calls=[]
        def translate(text,source,target):
            calls.append((text,source,target))
            if len(calls)==2: stop.set()
            return 'こんにちは'
        engine.translate.side_effect=translate
        with patch('vrc_translator.engine.LocalEngine',return_value=engine),patch('vrc_translator.processes.kill_children_on_exit'):
            worker_main(asdict(config),jobs,events,stop)
        self.assertEqual(calls,[('你好','中国語（簡体字）','日本語'),('Hello','英語','日本語')])
        detections=[]
        while not events.empty():
            key,value=events.get()
            if key=='recognition': detections.append(value['language'])
        self.assertEqual(detections,['中国語（簡体字）','英語'])
        engine.close.assert_called_once()
