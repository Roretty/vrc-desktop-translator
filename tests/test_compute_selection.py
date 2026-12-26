import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from vrc_translator.config import AppConfig
from vrc_translator.engine import LocalEngine
from vrc_translator.hardware import GPU, resolve_asr_device, runtime_environment
from vrc_translator.translation_server import LlamaTranslator


class ComputeSelectionTests(unittest.TestCase):
    def setUp(self):
        self.devices={
            'GPU-trans':GPU('GPU-trans','Translation GPU',6144),
            'GPU-asr':GPU('GPU-asr','Recognition GPU',8192),
            'cpu':GPU('cpu','CPU',0,'cpu','none'),
            'vulkan:test:0':GPU('vulkan:test:0','Integrated GPU',4096,'vulkan','Vulkan0'),
        }

    def test_legacy_asr_follows_old_cuda_or_cpu_choice(self):
        for identity in self.devices:
            device=self.devices[identity]
            with patch('vrc_translator.hardware.resolve_device',side_effect=self.devices.__getitem__):
                chosen=resolve_asr_device('',device)
            self.assertEqual(chosen.uuid,identity if device.backend=='cuda' else 'cpu')
        with self.assertRaises(ValueError): resolve_asr_device('vulkan:test:0',self.devices['cpu'])
        with self.assertRaises(ValueError): AppConfig(asr_gpu_uuid='vulkan:test:0').validate()

    def test_translation_environment_never_inherits_asr_gpu(self):
        with patch.dict(os.environ,{'CUDA_VISIBLE_DEVICES':'GPU-asr'}):
            env=runtime_environment(Path('llama/llama-server.exe'),'GPU-trans')
            self.assertEqual(env['CUDA_VISIBLE_DEVICES'],'GPU-trans')
            self.assertEqual(env['CUDA_DEVICE_ORDER'],'PCI_BUS_ID')
            self.assertEqual(runtime_environment(Path('llama-cpu/llama-server.exe'),'-1')['CUDA_VISIBLE_DEVICES'],'-1')
            self.assertEqual(os.environ['CUDA_VISIBLE_DEVICES'],'GPU-asr')

    def test_offline_local_client_does_not_initialize_https(self):
        with patch('ssl.create_default_context',side_effect=FileNotFoundError('No system certificate store')):
            client=LlamaTranslator(AppConfig(),lambda s:None,threading.Event(),lambda m:None)
        self.assertFalse(any(type(handler).__name__=='HTTPSHandler' for handler in client.opener.handlers))

    def test_independent_engine_placement_and_monitoring(self):
        cases=[('GPU-trans','cpu'),('cpu','GPU-asr'),('GPU-trans','GPU-asr'),
               ('GPU-trans','GPU-trans'),('vulkan:test:0','GPU-asr'),('cpu','cpu')]
        for translation,recognition in cases:
            with self.subTest(translation=translation,recognition=recognition),tempfile.TemporaryDirectory() as directory:
                config=AppConfig(gpu_uuid=translation,asr_gpu_uuid=recognition)
                metrics=Mock(); engine=LocalEngine(config,metrics=metrics)
                whisper=Mock(); whisper.transcribe.return_value=(iter(()),None)
                def configure(identity): os.environ['CUDA_VISIBLE_DEVICES']=identity
                with patch.dict(os.environ),patch('vrc_translator.engine.DATA_DIR',Path(directory)),\
                     patch('vrc_translator.engine.ready',return_value=True),\
                     patch('vrc_translator.engine.resolve_device',side_effect=self.devices.__getitem__),\
                     patch('vrc_translator.hardware.resolve_device',side_effect=self.devices.__getitem__),\
                     patch('vrc_translator.engine.configure_gpu',side_effect=configure) as gpu,\
                     patch('vrc_translator.engine.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='CUDA0: test')) as probe,\
                     patch('vrc_translator.engine.ResourceMonitor') as monitor,\
                     patch('vrc_translator.engine.LlamaTranslator') as translator,\
                     patch('faster_whisper.WhisperModel',return_value=whisper) as model:
                    engine.load()
                    expected_cuda=recognition.startswith('GPU-')
                    self.assertEqual(model.call_args.kwargs['device'],'cuda' if expected_cuda else 'cpu')
                    self.assertEqual(model.call_args.kwargs['device_index'],0)
                    self.assertEqual(os.environ['CUDA_VISIBLE_DEVICES'],recognition if expected_cuda else '-1')
                    self.assertEqual(translator.call_args.kwargs['device'].uuid,translation)
                    self.assertEqual(monitor.call_args.args[2],recognition if expected_cuda else '')
                    if expected_cuda: gpu.assert_called_once_with(recognition)
                    else: gpu.assert_not_called()
                    if translation.startswith('GPU-'):
                        self.assertEqual(probe.call_args.kwargs['env']['CUDA_VISIBLE_DEVICES'],translation)
                    else: probe.assert_not_called()
                    self.assertEqual(metrics.call_args.args[0]['asr_device_uuid'],recognition)
                    engine.close()

    def test_text_only_does_not_resolve_or_load_asr(self):
        config=AppConfig(gpu_uuid='cpu',asr_gpu_uuid='GPU-missing',incoming_enabled=False,outgoing_enabled=False)
        engine=LocalEngine(config)
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ),\
             patch('vrc_translator.engine.DATA_DIR',Path(directory)),patch('vrc_translator.engine.ready',return_value=True),\
             patch('vrc_translator.engine.resolve_device',return_value=self.devices['cpu']),\
             patch('vrc_translator.engine.resolve_asr_device') as resolve,\
             patch('vrc_translator.engine.ResourceMonitor'),patch('vrc_translator.engine.LlamaTranslator'):
            engine.load(); self.assertIsNone(engine.asr); resolve.assert_not_called(); engine.close()
