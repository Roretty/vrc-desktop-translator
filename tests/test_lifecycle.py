import os
import subprocess
import sys
import time
import unittest
import psutil


@unittest.skipUnless(os.name=='nt', 'Windows Job Object integration')
class LifecycleTests(unittest.TestCase):
    def test_parent_termination_kills_descendant(self):
        script = '''
import subprocess,sys,time
from vrc_translator.processes import kill_children_on_exit
job = kill_children_on_exit()
child = subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],creationflags=0x08000000)
print(child.pid,flush=True)
time.sleep(30)
'''
        parent=subprocess.Popen([sys.executable,'-c',script],stdout=subprocess.PIPE,
                                text=True,creationflags=0x08000000)
        child=None
        try:
            child=psutil.Process(int(parent.stdout.readline().strip()))
            parent.terminate(); parent.wait(timeout=5)
            child.wait(timeout=5)
            self.assertFalse(child.is_running())
        finally:
            if parent.poll() is None: parent.kill(); parent.wait()
            parent.stdout.close()
            if child and child.is_running(): child.kill()
