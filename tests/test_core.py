import unittest
import socket
import numpy as np
from vrc_translator.audio import Segmenter, SpeechCapture
from vrc_translator.config import AppConfig
from vrc_translator.osc import split_chat, VRChatOSC
from vrc_translator.glossary import translation_messages
from pythonosc.osc_packet import OscPacket

class CoreTests(unittest.TestCase):
    def test_microphone_and_speaker_gate_noise_using_separate_thresholds(self):
        config=AppConfig(vad_threshold=.01,incoming_vad_threshold=.05)
        mic=SpeechCapture(None,None,config,lambda *args:None,lambda *args:None,lambda *args:None,direction='outgoing')
        speaker=SpeechCapture(None,None,config,lambda *args:None,lambda *args:None,lambda *args:None,direction='incoming')
        mic_segment=Segmenter(16000,mic.threshold,300,3,lambda *args:None)
        speaker_segment=Segmenter(16000,speaker.threshold,300,3,lambda *args:None)
        noise=np.full(8000,.02,dtype=np.float32)
        mic._feed_audio(mic_segment,noise); speaker._feed_audio(speaker_segment,noise)
        self.assertTrue(mic_segment.active); self.assertFalse(speaker_segment.active)
        speaker.set_threshold(.015); speaker._feed_audio(speaker_segment,noise)
        self.assertTrue(speaker_segment.active); self.assertEqual(mic.threshold,.01)

    def test_capture_threshold_can_change_without_restarting_or_touching_audio_buffers(self):
        emitted=[]; config=AppConfig(vad_threshold=.05)
        capture=SpeechCapture(None,None,config,lambda *args:None,lambda *args:None,lambda *args:None)
        segmenter=Segmenter(16000,.05,300,3,lambda audio,rate:emitted.append(audio))
        quiet=np.full(8000,.02,dtype=np.float32)
        capture._feed_audio(segmenter,quiet); self.assertFalse(segmenter.active)
        capture.set_threshold(.01); capture._feed_audio(segmenter,quiet)
        self.assertTrue(segmenter.active)
        capture.set_threshold(.05); capture._feed_audio(segmenter,np.zeros(4800,dtype=np.float32))
        self.assertEqual(len(emitted),1); self.assertEqual(segmenter.threshold,.05)
        for invalid in (0,.301,float('nan')):
            with self.assertRaises(ValueError): capture.set_threshold(invalid)

    def test_silence_does_not_emit(self):
        emitted = []
        vad = Segmenter(16000, .01, 500, 10, lambda a, r: emitted.append(a))
        for _ in range(30): vad.feed(np.zeros(1600, dtype=np.float32))
        self.assertEqual(emitted, [])

    def test_speech_includes_preroll_and_closes(self):
        emitted = []
        vad = Segmenter(16000, .01, 500, 10, lambda a, r: emitted.append((a, r)))
        for _ in range(2): vad.feed(np.zeros(1600, dtype=np.float32))
        for _ in range(5): vad.feed(np.ones(1600, dtype=np.float32) * .1)
        for _ in range(6): vad.feed(np.zeros(1600, dtype=np.float32))
        self.assertEqual(len(emitted), 1)
        self.assertEqual(len(emitted[0][0]), 19200)
        self.assertEqual(emitted[0][1], 16000)

    def test_noise_click_rejected(self):
        emitted = []
        vad = Segmenter(16000, .01, 500, 10, lambda a, r: emitted.append(a))
        vad.feed(np.ones(1600, dtype=np.float32) * .1)
        for _ in range(6): vad.feed(np.zeros(1600, dtype=np.float32))
        self.assertFalse(emitted)

    def test_osc_unicode_and_rate_limit(self):
        text = '你好🙂' * 120
        chunks = split_chat(text)
        self.assertEqual(''.join(chunks), text)
        self.assertTrue(all(len(c.encode('utf-16-le')) // 2 <= 144 for c in chunks))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1', 0)); sock.settimeout(.1)
            sender = VRChatOSC('127.0.0.1', sock.getsockname()[1])
            sender.send_chatbox('你好'); sender.send_chatbox('second'); sender.tick()
            packet = OscPacket(sock.recv(8192)).messages[0].message
            self.assertEqual(packet.address, '/chatbox/input')
            self.assertEqual(packet.params, ['你好', True, False])
            sender.tick()
            with self.assertRaises(socket.timeout): sock.recv(8192)
            sender.clear(); self.assertFalse(sender.pending); sender.close()

    def test_prompt_preserves_source_and_terms(self):
        text = '昨日途中でいなくなったけど、どこ行ったの？'
        prompt = translation_messages(text, '日本語', '中国語（簡体字）')
        self.assertEqual(prompt[1]['content'], text)
        self.assertIn('Simplified Chinese', prompt[0]['content'])
        self.assertIn('do not invent he/she/it', prompt[0]['content'])
        self.assertIn('Friends+', prompt[0]['content'])

    def test_continuous_speech_emits_without_silence(self):
        emitted=[]; times=[]; elapsed=0
        def receive(audio,rate): emitted.append(audio); times.append(elapsed)
        vad=Segmenter(16000,.01,650,3,receive)
        for _ in range(120):
            elapsed+=.1; vad.feed(np.ones(1600,dtype=np.float32)*.1)
        self.assertEqual(len(emitted),4)
        self.assertTrue(all(len(a)==48000 for a in emitted))
        np.testing.assert_allclose(times,[3,6,9,12],atol=1e-8)

    def test_oversized_buffers_are_split_without_loss_or_duplicates(self):
        for rate in (16000,44100,48000):
            with self.subTest(rate=rate):
                original=np.linspace(.1,.2,rate*12,dtype=np.float32)
                emitted=[]; vad=Segmenter(rate,.01,650,3,lambda a,r:emitted.append(a))
                for start in range(0,len(original),13711): vad.feed(original[start:start+13711])
                self.assertEqual(len(emitted),4)
                self.assertTrue(all(len(a)==rate*3 for a in emitted))
                np.testing.assert_array_equal(np.concatenate(emitted),original)

    def test_one_large_buffer_can_emit_multiple_segments(self):
        emitted=[]; vad=Segmenter(16000,.01,650,2,lambda a,r:emitted.append(a))
        vad.feed(np.full(16000*7,.1,dtype=np.float32))
        self.assertEqual([len(a) for a in emitted],[32000]*3)
        self.assertEqual(vad.frames,16000)
        vad.feed(np.zeros(16000,dtype=np.float32))
        self.assertEqual(len(emitted),4)
        self.assertEqual(len(emitted[-1]),26400)

    def test_silence_sends_before_the_time_limit(self):
        emitted=[]; vad=Segmenter(16000,.01,400,3,lambda a,r:emitted.append(a))
        vad.feed(np.full(16000,.1,dtype=np.float32)); vad.feed(np.zeros(6400,dtype=np.float32))
        self.assertEqual(len(emitted),1); self.assertEqual(len(emitted[0]),22400)

    def test_short_noise_still_ignored_across_time_limits(self):
        emitted=[]; vad=Segmenter(16000,.01,650,1,lambda a,r:emitted.append(a))
        for _ in range(4):
            vad.feed(np.full(1600,.1,dtype=np.float32)); vad.feed(np.zeros(16000,dtype=np.float32))
        self.assertEqual(emitted,[])

if __name__ == '__main__': unittest.main()
