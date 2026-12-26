import queue
import threading
import time
import unittest
from dataclasses import asdict
from unittest.mock import Mock, patch
import numpy as np
from vrc_translator.audio import Segmenter, SpeechCapture
from vrc_translator.config import AppConfig
from vrc_translator.engine import worker_main
from vrc_translator.recognition import Recognition
from vrc_translator.sentences import SentenceBuffer, sentence_complete


def recognition(text,language='日本語'):
    return Recognition(text,language,1.0,False)


class SentenceTests(unittest.TestCase):
    def test_end_hints_and_incomplete_clauses_in_japanese_chinese_english(self):
        for language,complete,incomplete in [
            ('日本語',['え、これどうやって行くんだろ','なんかめっちゃ重くない？','いやそれはさすがに無理でしょ',
                    'とりあえずフレンドのところ行ってくる','まあ別にいいんだけどさ','「行ってくる。」','こんにちは。'],
                   ['フレンドの。','あの','次のワールドを','行くけど。','それなので、']),
            ('中国語（簡体字）',['今天是不是特别卡？','我先去朋友那边了','好的。'],['因为。','我想','然后。']),
            ('英語', ["Let's join our friend.",'Really?'],['I want to.','because','Dr.','with my.'])]:
            for text in complete:
                with self.subTest(text=text): self.assertTrue(sentence_complete(text,language))
            for text in incomplete:
                with self.subTest(text=text): self.assertFalse(sentence_complete(text,language))

    def test_incomplete_audio_is_recognized_again_with_continuation_not_text_glued(self):
        buffer=SentenceBuffer(3); source=np.arange(300,dtype=np.float32)
        recognize=Mock(side_effect=[recognition('フレンドの'),recognition('フレンドのところへ行く。'),recognition('待って。')])
        self.assertEqual(buffer.push(source[:100],100,0,False,1,recognize),[])
        result=buffer.push(source[:200],100,0,False,2,recognize)
        self.assertEqual([r.text for r in result],['フレンドのところへ行く。'])
        np.testing.assert_array_equal(recognize.call_args_list[1].args[0],source[:200])
        result=buffer.push(source,100,0,True,3,recognize)
        self.assertEqual([r.text for r in result],['待って。'])
        np.testing.assert_array_equal(recognize.call_args_list[2].args[0],source[200:])
        self.assertEqual(buffer.push(source,100,0,True,4,recognize),[])

    def test_silence_and_cap_flush_even_without_sentence_end_and_no_repeated_asr(self):
        for final_time in (1.4,3):
            buffer=SentenceBuffer(3); recognize=Mock(return_value=recognition('フレンドの'))
            audio=np.ones(100)
            buffer.push(audio,100,0,False,1,recognize)
            result=buffer.push(audio,100,0,True,final_time,recognize)
            self.assertEqual([r.text for r in result],['フレンドの'])
            recognize.assert_called_once()

    def test_silence_after_committed_probe_is_not_recognized_or_translated_again(self):
        buffer=SentenceBuffer(3); recognize=Mock(return_value=recognition('待って。'))
        self.assertEqual(len(buffer.push(np.ones(100),100,0,False,1,recognize,100)),1)
        self.assertEqual(buffer.push(np.r_[np.ones(100),np.zeros(65)],100,0,True,1.65,recognize,100),[])
        recognize.assert_called_once()

    def test_missing_final_packet_flushes_at_original_cap_not_an_extendable_timeout(self):
        buffer=SentenceBuffer(3); recognize=Mock(return_value=recognition('フレンドの'))
        buffer.push(np.ones(100),100,0,False,1,recognize)
        self.assertEqual(buffer.due(3.2),[])
        buffer.push(np.ones(200),100,0,False,2.05,recognize)
        self.assertEqual(buffer.deadline,3.25)
        self.assertEqual([r.text for r in buffer.due(3.25)],['フレンドの'])
        self.assertEqual(buffer.due(10),[])

    def test_new_utterance_does_not_merge_with_old_and_empty_asr_stays_empty(self):
        buffer=SentenceBuffer(3)
        recognize=Mock(side_effect=[recognition('フレンドの'),recognition('')])
        buffer.push(np.ones(100),100,0,False,1,recognize)
        self.assertEqual([r.text for r in buffer.push(np.ones(100),100,1,True,2,recognize)],['フレンドの'])
        self.assertEqual(buffer.due(10),[])

    def test_probes_preserve_audio_and_final_cap_and_silence_metadata(self):
        packets=[]; legacy=[]
        vad=Segmenter(16000,.01,400,3,lambda *a:legacy.append(a),on_candidate=lambda *a:packets.append(a))
        original=np.linspace(.1,.2,48000,dtype=np.float32)
        vad.feed(original)
        self.assertEqual([(len(a),identity,final,end) for a,r,identity,final,end in packets],
                         [(48000,0,True,48000)])
        for audio,rate,identity,final,end in packets:
            np.testing.assert_array_equal(audio,original[:len(audio)])
        vad.feed(np.ones(8000,dtype=np.float32)*.1); vad.feed(np.zeros(6400,dtype=np.float32))
        self.assertEqual(packets[-1][2:],(1,True,8000))
        self.assertEqual(len(packets[-1][0]),14400); self.assertEqual(legacy,[])
        self.assertEqual(packets[-2][2:],(1,False,8000))
        self.assertEqual(len(packets[-2][0]),11200)

    def test_short_speech_emits_once_after_silence_and_noise_never_probes(self):
        packets=[]; vad=Segmenter(16000,.01,400,3,lambda *a:None,on_candidate=lambda *a:packets.append(a))
        vad.feed(np.ones(4800,dtype=np.float32)*.1); vad.feed(np.zeros(6400,dtype=np.float32))
        self.assertEqual(len(packets),2); self.assertFalse(packets[0][3]); self.assertTrue(packets[1][3])
        packets.clear()
        vad.feed(np.ones(800,dtype=np.float32)*.1); vad.feed(np.zeros(48000,dtype=np.float32))
        self.assertEqual(packets,[])

    def test_disabled_mode_keeps_legacy_capture_and_invalid_setting_rejected(self):
        callback=Mock()
        capture=SpeechCapture(None,None,AppConfig(sentence_boundaries=False),Mock(),Mock(),Mock(),on_candidate=callback)
        self.assertIsNone(capture.on_candidate)
        with self.assertRaises(ValueError): AppConfig(sentence_boundaries='yes').validate()

    def test_worker_keeps_directions_and_manual_input_separate_and_preserves_test_only(self):
        stop=threading.Event(); events=queue.Queue(); now=time.monotonic()
        class Jobs(queue.Queue):
            def get(self,*args,**kwargs):
                if self.empty(): stop.set(); raise queue.Empty
                return super().get(*args,**kwargs)
        jobs=Jobs()
        jobs.put(('outgoing',np.ones(16000),16000,'',now,True,(0,False,16000)))
        jobs.put(('incoming',np.ones(16000),16000,'',now,False,(0,True,16000)))
        jobs.put(('outgoing',None,16000,'手入力',now,True))
        jobs.put(('outgoing',np.ones(32000),16000,'',now,True,(0,True,32000)))
        engine=Mock(); engine.transcribe_result.side_effect=[recognition('フレンドの'),
            recognition('Hello.','英語'),recognition('フレンドのところへ行く。')]
        engine.translate.return_value='訳文'
        with patch('vrc_translator.engine.LocalEngine',return_value=engine),patch('vrc_translator.processes.kill_children_on_exit'):
            worker_main(asdict(AppConfig(chat_language='中国語（簡体字）',chat_language_2='英語')),jobs,events,stop)
        translations=[value for kind,value in list(events.queue) if kind=='translation']
        self.assertEqual([(v[0],v[1],v[4]) for v in translations],
            [('incoming','Hello.',False),('outgoing','手入力',True),('outgoing','フレンドのところへ行く。',True)])
        self.assertEqual(len(translations[-1][2]),2)
        np.testing.assert_array_equal(engine.transcribe_result.call_args.args[0],np.ones(32000))
        engine.close.assert_called_once()
