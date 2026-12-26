"""Release smoke test; synthetic inputs only, no microphone capture or OSC output."""
import json
import time
import sys
import numpy as np
from scipy.io import wavfile
from PySide6.QtCore import QTimer
from .config import DATA_DIR

def run_gui_test(window):
    window.selftest_results = []
    window._capture = lambda: None
    window.fields['incoming_enabled'].setChecked(False)
    window.fields['outgoing_enabled'].setChecked(True)
    window.osc_box.setChecked(False)
    state = {'phase': 'init', 'round': 0, 'deadline': time.monotonic() + 150}
    original = window.config.incoming_enabled
    original_outgoing = window.config.outgoing_enabled
    timer = QTimer(window)
    def tick():
        phase = state['phase']
        if time.monotonic() > state['deadline']:
            finish(False); return
        if phase == 'init' and window.gpu.count():
            window._start(); window._stop(); state['phase'] = 'cancel'
        elif phase == 'cancel' and window.state == 'idle':
            window._start(); state['phase'] = 'load'
        elif phase == 'load' and window.state == 'running':
            if state['round'] == 1 and '--self-test-audio' in sys.argv:
                filename = sys.argv[sys.argv.index('--self-test-audio') + 1]
                rate, samples = wavfile.read(filename)
                if samples.ndim > 1: samples = samples.mean(axis=1)
                window._submit('outgoing', samples.astype(np.float32) / 32768, rate, '', True)
            else:
                window._submit('outgoing', None, 16000, '今日は重いね。別のインスタンスに行こう。', True)
            state['phase'] = 'result'
        elif phase == 'result' and len(window.selftest_results) > state['round']:
            window.grab().save(str(DATA_DIR / 'release-gui.png'))
            window._stop(); state['phase'] = 'stop'
        elif phase == 'stop' and window.state == 'idle':
            state['round'] += 1
            if state['round'] < 2:
                window._start(); state['phase'] = 'load'
            else: finish(True)
    def finish(success):
        timer.stop()
        report = {'success': success, 'cancelled_during_load': True, 'restart_rounds': state['round'],
                  'results': window.selftest_results, 'log': window.log.toPlainText()}
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / 'release-test.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        window.fields['incoming_enabled'].setChecked(original)
        window.fields['outgoing_enabled'].setChecked(original_outgoing)
        window.close()
    timer.timeout.connect(tick); timer.start(100)
