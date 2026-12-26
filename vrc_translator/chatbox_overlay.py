"""Read a visible VRChat desktop chat bubble and display its translation locally."""
import base64
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import json
import re
import subprocess
import threading
import time

import numpy as np
from scipy import ndimage
from PySide6.QtCore import QBuffer, QIODevice, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QImage, QTransform
from PySide6.QtWidgets import QLabel

from .config import LANGUAGES, RESOURCE_DIR, ROOT
from .hardware import NO_WINDOW
from .chatbox_gpu_ocr import PaddleOCR

CHATBOX_GRACE_SECONDS = .55
CHATBOX_REREAD_SECONDS = 1.


class MonitorInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT), ('work', wintypes.RECT),
                ('flags', wintypes.DWORD), ('device', wintypes.WCHAR * 32)]


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGBX8888)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).copy()


def panel_mask(rgb):
    r, g, b = (rgb[:, :, index].astype(np.int16) for index in range(3))
    blue = (r >= 16) & (r <= 102) & (g-r >= 5) & (g-r <= 38) & (b-g >= 6) & (b-g <= 44)
    gray = (r >= 25) & (r <= 74) & (g-r >= 5) & (g-r <= 18) & (abs(b-g) <= 5)
    return blue | gray


def panel_components(rgb):
    mask = panel_mask(rgb)
    joined = ndimage.binary_closing(np.pad(mask,2), iterations=2)[2:-2,2:-2]
    return ndimage.label(joined)[0]


def panel_angle(panel):
    y, x = np.nonzero(panel)
    x, y = x - x.mean(), y - y.mean()
    return .5 * np.arctan2(2 * np.dot(x, y), np.dot(x, x) - np.dot(y, y))


def find_bubbles(image):
    """Find chatbox panels at two scales so distant panels remain candidates."""
    choices = bubble_candidates(image, 1200)
    if image.width() > 1500:
        choices.extend(bubble_candidates(image, 1920))
    results = []
    for _, _, rect in sorted(choices,key=lambda item:item[:-1],reverse=True):
        if any(rect.intersected(other).width()*rect.intersected(other).height() >
               .55 * min(rect.width()*rect.height(),other.width()*other.height())
               for other in results):
            continue
        results.append(rect)
        if len(results) == 12:
            break
    return results


def bubble_candidates(image, search_width):
    scale = min(1., search_width / image.width())
    small = image.scaled(QSize(max(1,round(image.width() * scale)), max(1,round(image.height() * scale))))
    rgb = pixels(small)
    labels = panel_components(rgb)
    choices = []
    for label, region in enumerate(ndimage.find_objects(labels), 1):
        if region is None:
            continue
        y, x = region
        width, height = x.stop-x.start, y.stop-y.start
        if not (max(12, height*.8) <= width <= small.width()*.65 and 8 <= height <= small.height()*.40):
            continue
        # Rounded panels are mostly background and have a bright interior
        # foreground. Keep the test independent of position on screen.
        panel = labels[y,x] == label
        if panel.mean() < .18:
            continue
        if panel.mean() < .52:
            angle = panel_angle(panel)
            if not 5 <= abs(np.degrees(angle)) <= 55:
                continue
            py, px = np.nonzero(panel)
            cx, sy = np.cos(angle), np.sin(angle)
            rotated_area = (np.ptp(cx*px+sy*py)+1) * (np.ptp(-sy*px+cx*py)+1)
            if panel.sum() < .52 * rotated_area:
                continue
        inside = ndimage.binary_fill_holes(panel)
        white = (rgb[y,x,:3].min(axis=2) > 180) & inside
        density = white.sum() / inside.sum()
        if not .012 <= density <= .35:
            continue
        rect = QRect(round(x.start / scale), round(y.start / scale),
                     round(width / scale), round(height / scale))
        choices.append((min(density, .16), rect.width()*rect.height(), rect))
    return choices


def text_signature(image):
    if image.width() > 256:
        image = image.scaledToWidth(256, Qt.TransformationMode.SmoothTransformation)
    frame = prepare_ocr(image)
    ink = frame[:, :, :3].min(axis=2) > 155
    y, x = np.nonzero(ink)
    if x.size < 8:
        return None
    ink = np.ascontiguousarray(ink[y.min():y.max()+1, x.min():x.max()+1], dtype=np.uint8) * 255
    h, w = ink.shape
    sample = QImage(ink.data, w, h, w, QImage.Format.Format_Grayscale8)
    sample = sample.scaled(64, 20, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return pixels(sample)[:, :, 0] > 100


def signature_distance(left, right):
    if left is None or right is None:
        return 1.
    # Allow a one-pixel shift after rescaling, but compare ink rather than
    # letting the much larger empty background dominate the match.
    total = left.sum() + right.sum()
    if not total:
        return 1.
    structure = np.ones((3, 3), dtype=bool)
    missed = (left & ~ndimage.binary_dilation(right, structure)).sum()
    missed += (right & ~ndimage.binary_dilation(left, structure)).sum()
    return float(missed / total)


def match_bubbles(tracks, candidates, signatures):
    pairs = []
    for index, track in enumerate(tracks):
        if track.rect is None:
            continue
        for candidate, rect in enumerate(candidates):
            overlap = rect.intersected(track.rect)
            area = rect.width()*rect.height()
            old_area = track.rect.width()*track.rect.height()
            iou = overlap.width()*overlap.height() / (area + old_area - overlap.width()*overlap.height())
            if min(area, old_area) / max(area, old_area) < .20:
                continue
            distance = signature_distance(track.signature, signatures[candidate])
            if iou >= .18 and distance <= .20:
                score = 1 + iou - distance
            elif distance <= .085:
                # Text can identify a rapidly moving bubble even when its old
                # and new rectangles do not overlap. Prefer nearby matches.
                displacement = (rect.center()-track.rect.center()).manhattanLength()
                score = .8 - 2*distance - min(.2, displacement/6000)
            else:
                continue
            pairs.append((score, index, candidate))
    matches, used = {}, set()
    for score, index, candidate in sorted(pairs, reverse=True):
        if index in matches or candidate in used:
            continue
        if score < 1 and any(
            other != candidate and owner == index and other not in used and score-alt < .035
            for alt, owner, other in pairs
        ):
            continue
        matches[index] = candidate
        used.add(candidate)
    return matches, used


def screen_for_monitor(screens, monitor):
    # Qt on Windows uses native monitor origins, but exposes logical sizes.
    # QScreen.name() may be the monitor model, not the Win32 DISPLAY device.
    return next((screen for screen in screens
                 if (screen.geometry().x(),screen.geometry().y()) == (monitor.left,monitor.top)), None)


def prepare_ocr(image):
    rgb = pixels(image)
    labels = panel_components(rgb)
    counts = np.bincount(labels.ravel())
    if len(counts) > 1:
        component = 1 + counts[1:].argmax()
        if counts[component] >= .18 * labels.size:
            panel = labels == component
            angle = np.degrees(panel_angle(panel))
            rgb[~ndimage.binary_fill_holes(panel), :3] = 0
            if 5 <= abs(angle) <= 55:
                upright = QImage(rgb.data, image.width(), image.height(), QImage.Format.Format_RGBX8888)
                rgb = pixels(upright.transformed(QTransform().rotate(-angle), Qt.TransformationMode.SmoothTransformation))
    return rgb


class WindowsOCR:
    def __init__(self):
        self.process = None
        self.closed = threading.Event()

    def read(self, image, language):
        if self.closed.is_set():
            return ''
        if self.process is None or self.process.poll() is not None:
            script = RESOURCE_DIR / 'chatbox_ocr.ps1'
            if not script.is_file():
                script = ROOT / 'vrc_translator/chatbox_ocr.ps1'
            self.process = subprocess.Popen(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-File', str(script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW, text=True, encoding='utf-8')
            if self.closed.is_set():
                self.process.terminate()
                return ''
        rgb = prepare_ocr(image)
        # High contrast text makes the OCR independent of the scenery behind it.
        rgb[:, :, :3] = np.where(rgb[:, :, :3].min(axis=2)[:, :, None] > 165, 0, 255)
        mono = QImage(rgb.data, rgb.shape[1], rgb.shape[0], QImage.Format.Format_RGBX8888)
        mono = mono.scaledToHeight(max(128, mono.height()), Qt.TransformationMode.SmoothTransformation)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        mono.save(buffer, 'PNG')
        payload = json.dumps({'lang': language, 'image': base64.b64encode(bytes(buffer.data())).decode('ascii')})
        self.process.stdin.write(payload + '\n')
        self.process.stdin.flush()
        process = self.process
        timeout = threading.Timer(6, lambda: process.terminate() if process.poll() is None else None)
        timeout.daemon = True
        timeout.start()
        try:
            line = process.stdout.readline()
        finally:
            timeout.cancel()
        if not line:
            raise RuntimeError('Windows OCR を起動できません。')
        result = json.loads(line)
        if 'error' in result:
            if result['error'].startswith('Windows OCR:'):
                raise RuntimeError(f'Windowsに原文のOCR言語（{language}）を追加してください。')
            raise RuntimeError(result['error'])
        text = result['text'].strip()
        if language == 'ja' or language.startswith('zh-'):
            text = re.sub(r'(?<=[\u3040-\u30ff\u3400-\u9fff]) +(?=[\u3040-\u30ff\u3400-\u9fff])','',text)
        return text

    def stop(self):
        self.closed.set()
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()


class ChatboxOCR:
    def __init__(self):
        self.win = WindowsOCR()
        self.paddle = None
        self.choice = None

    def read(self, image, language, device, fallback):
        if device == 'windows' or language not in ('en', 'ja', 'zh-CN', 'zh-TW'):
            return self.win.read(image, language), 'Windows OCR'
        try:
            if device != self.choice or self.paddle is None:
                self.paddle = None
                self.paddle = PaddleOCR(device, cpu=device == 'cpu')
                self.choice = device
            rgb = prepare_ocr(image)
            gray = (255 - rgb[:, :, :3].min(axis=2)).astype(np.uint8)
            return self.paddle.read(gray), f'PP-OCRv5 / {self.paddle.name}'
        except Exception as error:
            if not fallback:
                raise RuntimeError(f'PP-OCRv5を実行できません: {error}') from error
            return self.win.read(image, language), 'Windows OCR（GPUを利用できないため）'

    def stop(self):
        self.win.stop()


class ChatboxTrack:
    def __init__(self, app):
        self.app = app
        self.label = QLabel(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                           Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput |
                           Qt.WindowType.WindowDoesNotAcceptFocus)
        self.label.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet('QLabel { color:white; background:#202020; border-radius:8px; padding:6px 12px; font-size:17px; }')
        self.label.setMaximumWidth(440)
        self.scanning = None
        self.translation = None
        self.signature = self.rect = self.languages = None
        self.retry_at = 0.
        self.last_seen = 0.
        self.epoch = 0
        self.text = self.engine = ''
        self.original = ''
        self.reread_at = 0.

    def reset(self):
        self.epoch += 1
        self.signature = self.rect = None
        self.retry_at = 0.
        self.last_seen = 0.
        self.text = self.engine = ''
        self.original = ''
        self.reread_at = 0.
        self.label.hide()
        if self.scanning:
            self.scanning[1].cancel()
            self.scanning = None
        if self.translation:
            self.translation[1].cancel()
            self.translation = None

    def update(self, rect, image, area, ratio, recognizer, source, target, desktop=True, *, signature=None, now=None):
        now = time.monotonic() if now is None else now
        if rect is None:
            if self.rect is not None and now - self.last_seen >= CHATBOX_GRACE_SECONDS:
                self.reset()
            return
        crop = image.copy(rect)
        if signature is not None:
            self.signature = signature
        self.rect = rect
        self.last_seen = now
        if self.scanning and self.scanning[1].done():
            generation, pending = self.scanning
            self.scanning = None
            if generation == self.epoch:
                try:
                    original, self.engine = pending.result()
                    if original and source != target:
                        original = ' '.join(original.split())
                        self.reread_at = now + CHATBOX_REREAD_SECONDS
                        if original != self.original or (not self.text and self.translation is None):
                            if self.translation:
                                self.translation[1].cancel()
                                self.translation = None
                            self.original = original
                            self.text = ''
                            self.label.hide()
                            model = self.app.broker.snapshot()['model']
                            job = {'kind':'api','text':original,'source':source,'target':target,
                                   'model':model,'profile':None}
                            self.translation = (self.epoch, self.app.broker.submit(job,2,now+12))
                    else:
                        self.retry_at = now + 2
                        if not self.text:
                            self.app.chatbox_ocr_status.setText('翻訳元と翻訳先の言語が同じです。' if source == target else f'文字を読み取れませんでした。 · {self.engine}')
                except (RuntimeError, OSError, ValueError) as error:
                    self.retry_at = now+3
                    self.app.chatbox_ocr_status.setText(str(error))
        if self.translation and self.translation[1].done():
            generation, pending = self.translation
            self.translation = None
            if generation == self.epoch:
                try:
                    self.text = pending.result()
                    self.app.chatbox_ocr_status.setText(f'翻訳を表示中 · {self.engine}')
                except (RuntimeError, OSError, ValueError) as error:
                    self.retry_at = now+2
                    self.app.chatbox_ocr_status.setText(str(error))
        if self.translation is None and self.scanning is None and now >= max(self.retry_at, self.reread_at):
            code = {'中国語（簡体字）':'zh-CN','中国語（繁体字）':'zh-TW'}.get(source,LANGUAGES[source][0])
            self.scanning = (self.epoch, recognizer(crop,code))
        if self.text and desktop:
            self.label.setText(self.text)
            self.label.adjustSize()
            middle = area.x() + round(rect.center().x()/ratio)
            x = min(max(middle-self.label.width()//2,area.left()), max(area.left(),area.right()-self.label.width()))
            y = max(area.top(),area.y()+round(rect.top()/ratio)-self.label.height()-5)
            self.label.move(x,y)
            if not self.label.isVisible():
                ctypes.windll.user32.SetWindowDisplayAffinity(wintypes.HWND(int(self.label.winId())), 0x11)
                self.label.show()


class ChatboxOverlay:
    def __init__(self, app):
        self.app = app
        self.tracks = [ChatboxTrack(app) for _ in range(3)]
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='chatbox-ocr')
        self.ocr = ChatboxOCR()
        self.languages = None
        self.hwnd = None
        self.vr_mode = False
        self.timer = QTimer(app)
        self.timer.setInterval(160)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def reset(self):
        for track in self.tracks:
            if track.rect is not None:
                track.reset()

    def capture(self):
        import psutil

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        if hwnd != self.hwnd:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            try:
                is_vrchat = psutil.Process(pid.value).name().casefold() == 'vrchat.exe'
            except (psutil.Error, ValueError):
                is_vrchat = False
            if not is_vrchat:
                self.hwnd = None
                return None
            self.hwnd = hwnd
            self.reset()
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        monitor = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        if not user32.GetMonitorInfoW(wintypes.HANDLE(monitor), ctypes.byref(info)):
            return None
        window = screen_for_monitor(QGuiApplication.screens(),info.monitor)
        if window is None:
            return None
        rect = wintypes.RECT()
        origin = wintypes.POINT()
        if not user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
            return None
        if not user32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(origin)):
            return None
        bounds = window.geometry()
        ratio = window.devicePixelRatio()
        left = bounds.x() + round((origin.x-info.monitor.left) / ratio)
        top = bounds.y() + round((origin.y-info.monitor.top) / ratio)
        area = QRect(left, top, round(rect.right/ratio), round(rect.bottom/ratio)).intersected(bounds)
        if area.isEmpty():
            return None
        pixmap = window.grabWindow(0, area.x()-bounds.x(), area.y()-bounds.y(), area.width(), area.height())
        if pixmap.isNull():
            return None
        return pixmap.toImage(), area, pixmap.devicePixelRatio()

    def tick(self):
        vr = getattr(self.app,'vr_subtitles',None)
        ready = self.app.broker.snapshot()['ready']
        use_vr = bool(vr and self.app.fields['steamvr_chat_subtitles'].isChecked())
        use_voice = bool(vr and self.app.fields['steamvr_voice_subtitles'].isChecked())
        if vr:
            vr.voice_tick(use_voice,ready)
            if not ready:
                vr.voice = ''
            if not (use_vr and ready):
                for index in range(len(self.tracks)):
                    vr.hide(f'chat-{index}')
            if not (use_vr or use_voice) and vr.system is not None:
                vr.close()
        if use_vr != self.vr_mode:
            self.reset()
            self.vr_mode = use_vr
        if not use_vr and not self.app.fields['chatbox_ocr_enabled'].isChecked():
            self.reset()
            return
        status = self.app.chatbox_ocr_status
        if not ready:
            self.reset()
            status.setText('翻訳エンジンを開始してください。')
            return
        source = self.app.fields['chatbox_ocr_source'].currentData()
        target = self.app.fields['chatbox_ocr_target'].currentData()
        device = self.app.fields['chatbox_ocr_device'].currentData()
        fallback = self.app.fields['chatbox_ocr_fallback'].isChecked()
        if (source, target, device, fallback) != self.languages:
            self.reset()
            self.languages = (source, target, device, fallback)
        if use_vr:
            mirror = vr.capture()
            frame = (mirror,mirror.rect(),1.) if mirror is not None else None
        else:
            frame = self.capture()
        if not frame:
            self.reset()
            if use_vr:
                for index in range(len(self.tracks)):
                    vr.hide(f'chat-{index}')
                status.setText(vr.error or 'SteamVR内でVRChatを表示してください。')
            else:
                status.setText('VRChatを手前に表示してください。')
            return
        image, area, ratio = frame
        candidates = find_bubbles(image)
        if not candidates:
            status.setText('画面内のチャットボックスを検索中…')
        now = time.monotonic()
        for track in self.tracks:
            if track.rect is not None and now - track.last_seen >= CHATBOX_GRACE_SECONDS:
                track.reset()
        signatures = [text_signature(image.copy(rect)) for rect in candidates]
        assignments, used = match_bubbles(self.tracks, candidates, signatures)
        # When a strongly overlapping candidate really has different text,
        # replace the stale translation instead of showing two at one place.
        for index, track in enumerate(self.tracks):
            if index not in assignments and track.rect is not None and any(
                signatures[i] is not None and
                rect.intersected(track.rect).width()*rect.intersected(track.rect).height() >=
                .78 * max(rect.width()*rect.height(),track.rect.width()*track.rect.height()) and
                signature_distance(track.signature, signatures[i]) >= .34
                for i, rect in enumerate(candidates) if i not in used
            ):
                track.reset()
        remaining = iter(i for i in range(len(candidates)) if i not in used and signatures[i] is not None)
        for index, track in enumerate(self.tracks):
            candidate = assignments.get(index)
            if candidate is None and track.rect is None:
                candidate = next(remaining,None)
            rect = candidates[candidate] if candidate is not None else None
            track.update(rect,image,area,ratio,lambda crop,code:self.pool.submit(self.ocr.read,crop,code,device,fallback),source,target,not use_vr,
                         signature=signatures[candidate] if candidate is not None else None, now=now)
            if use_vr:
                if track.rect is not None and track.text and vr.system is not None:
                    vr.show_bubble(index,track.text,track.rect,image)
                else:
                    vr.hide(f'chat-{index}')

    def close(self):
        self.timer.stop()
        self.reset()
        self.ocr.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        for track in self.tracks:
            track.label.close()
