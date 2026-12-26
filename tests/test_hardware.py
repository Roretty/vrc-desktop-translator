import threading
import unittest
from unittest.mock import patch
from vrc_translator.config import AppConfig
from vrc_translator.hardware import GPU, parse_vulkan_devices, preferred_device, list_compute_devices, resolve_device, cpu_threads
from vrc_translator.translation_server import LlamaTranslator
from vrc_translator.telemetry import gpu_snapshot


class HardwareTests(unittest.TestCase):
    def test_vulkan_stable_identity_survives_adapter_reorder(self):
        first=parse_vulkan_devices('  Vulkan0: AMD Radeon(TM) Graphics (16000 MiB, 8000 MiB free)\nVulkan1: Intel(R) Graphics (9000 MiB, 6000 MiB free)')
        second=parse_vulkan_devices('Vulkan0: Intel(R) Graphics (9000 MiB, 5000 MiB free)\nVulkan1: AMD Radeon(TM) Graphics (16000 MiB, 7000 MiB free)')
        self.assertEqual(first[0].uuid,second[1].uuid)
        self.assertNotEqual(first[0].device_id,second[1].device_id)
        self.assertEqual(first[0].free_mb,8000)
        self.assertFalse(parse_vulkan_devices('Available devices:\n  (none)'))

    def test_cpu_always_available_without_gpu(self):
        with patch('vrc_translator.hardware.list_gpus',return_value=[]),patch('vrc_translator.hardware.list_vulkan_devices',return_value=[]):
            devices=list_compute_devices('test CPU')
        self.assertEqual([d.uuid for d in devices],['cpu'])
        self.assertEqual(preferred_device(devices,'GPU-old').backend,'cpu')
        self.assertEqual(resolve_device('cpu').device_id,'none')

    def test_keeps_selection_then_picks_cuda_by_vram_and_never_resolves_missing_to_cpu(self):
        devices=[GPU('GPU-a','5080',16000),GPU('GPU-b','3050',6144),GPU('cpu','CPU',0,'cpu','none')]
        self.assertEqual(preferred_device(list(reversed(devices)),'').uuid,'GPU-a')
        self.assertEqual(preferred_device(devices,'GPU-b').uuid,'GPU-b')
        self.assertEqual(preferred_device(devices,'cpu').uuid,'cpu')
        with patch('vrc_translator.hardware.list_gpus',return_value=devices[:2]):
            with self.assertRaisesRegex(RuntimeError,'自動的なCPU退避は行いません'): resolve_device('GPU-missing')

    def test_runtime_flags_are_isolated_per_backend(self):
        for backend,identity,runtime_id in [('cuda','GPU-test','CUDA0'),('vulkan','vulkan:test:0','Vulkan1'),('cpu','cpu','none')]:
            device=GPU(identity,'test',6144,backend,runtime_id)
            t=LlamaTranslator(AppConfig(cpu_threads=3),lambda s:None,threading.Event(),lambda m:None,device=device); t.port=10000
            args=t._arguments('hy-mt2-1.8b-q8_0',1024)
            self.assertEqual(args[args.index('--device')+1],runtime_id)
            self.assertIn('llama' if backend=='cuda' else 'llama-'+backend,args[0])
            self.assertEqual(args[args.index('-ngl')+1],'0' if backend=='cpu' else 'all')
            self.assertEqual(args[args.index('-t')+1],'2' if backend=='cuda' else '3')
            self.assertEqual('--no-kv-offload' in args,backend=='cpu')
            self.assertEqual(args[args.index('-ctv')+1],'q8_0' if backend=='cuda' else 'f16')

    def test_cpu_metrics_do_not_query_nvidia_and_thread_count_is_bounded(self):
        with patch('vrc_translator.telemetry.subprocess.run') as run:
            self.assertEqual(gpu_snapshot('cpu'),{}); self.assertEqual(gpu_snapshot('vulkan:test:0'),{})
            run.assert_not_called()
        with patch('psutil.cpu_count',return_value=16): self.assertEqual(cpu_threads(),8)
        with patch('psutil.cpu_count',return_value=2): self.assertEqual(cpu_threads(),1)
        self.assertEqual(cpu_threads(3),3)
        with self.assertRaises(ValueError): AppConfig(cpu_threads=100).validate()
