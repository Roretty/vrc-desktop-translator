"""SteamVR overlays and left-eye mirror via public OpenVR APIs."""
import ctypes
import time

import openvr
import psutil
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QOffscreenSurface, QOpenGLContext, QPainter, QSurfaceFormat


def bubble_position(rect, width, height, projection, depth=1.6):
    left, right, top, bottom = projection
    u = rect.center().x() / width
    v = rect.top() / height
    return (left + u * (right-left)) * depth, -(top + v * (bottom-top)) * depth


class SteamVR:
    def __init__(self):
        self.system = None
        self.handles = {}
        self.drawn = {}
        self.context = self.surface = self.texture = None
        self.voice = ''
        self.expires = self.retry = self.capture_retry = 0.
        self.error = ''
        self.scene_pid = None
        self.in_vrchat = False

    def connect(self):
        if self.system is not None:
            return True
        now = time.monotonic()
        if now < self.retry:
            return False
        self.retry = now + 2
        try:
            if not openvr.isRuntimeInstalled() or not openvr.isHmdPresent():
                self.error = 'SteamVRの起動とヘッドセットの接続を確認してください。'
                return False
            self.system = openvr.init(openvr.VRApplication_Overlay)
            self.overlay = openvr.VROverlay()
            self.compositor = openvr.VRCompositor()
            self.error = ''
            return True
        except Exception as exc:
            self.close()
            self.error = f'SteamVRへ接続できません: {exc}'
            return False

    def scene_ready(self):
        if not self.connect():
            return False
        try:
            pid = openvr.VRApplications().getCurrentSceneProcessId()
            if pid != self.scene_pid:
                self.in_vrchat = bool(pid and psutil.Process(pid).name().casefold() == 'vrchat.exe')
                self.scene_pid = pid
            return self.in_vrchat
        except psutil.Error:
            return False
        except Exception:
            self.close()
            return False

    def show(self, key, text, x, y, depth, width):
        if not self.connect():
            return
        try:
            if key not in self.handles:
                self.handles[key] = self.overlay.createOverlay(f'org.vrcdesktoptranslator.{key}',f'VRC Translator {key}')
            handle = self.handles[key]
            if self.drawn.get(key) != text:
                font = QFont('Yu Gothic UI', 28)
                font.setBold(True)
                flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
                bounds = QFontMetrics(font).boundingRect(QRect(0,0,780,400),flags,text)
                image = QImage(max(96,min(bounds.width()+48,816)), min(bounds.height()+30,420),QImage.Format.Format_RGBA8888)
                image.fill(QColor(22,22,22,225))
                painter = QPainter(image)
                painter.setFont(font)
                painter.setPen(QColor('white'))
                painter.drawText(image.rect().adjusted(18,12,-18,-12),flags,text)
                painter.end()
                raw = (ctypes.c_ubyte*image.sizeInBytes()).from_buffer_copy(image.constBits())
                self.overlay.setOverlayRaw(handle,raw,image.width(),image.height(),4)
                self.drawn[key] = text
                self.drawn[(key,'aspect')] = image.height()/image.width()
            if key != 'voice':
                y += .045 + width*self.drawn[(key,'aspect')]/2
            matrix = openvr.HmdMatrix34_t()
            for index,value in enumerate((x,y,-depth)):
                matrix.m[index][index] = 1
                matrix.m[index][3] = value
            self.overlay.setOverlayWidthInMeters(handle,width)
            self.overlay.setOverlayTransformTrackedDeviceRelative(handle,openvr.k_unTrackedDeviceIndex_Hmd,matrix)
            self.overlay.showOverlay(handle)
        except Exception as exc:
            self.error = f'SteamVRの字幕を表示できません: {exc}'
            self.close()

    def hide(self, key):
        if key in self.handles:
            try:
                self.overlay.hideOverlay(self.handles[key])
            except Exception:
                self.close()

    def voice_tick(self, enabled, ready):
        if enabled and ready and self.voice and time.monotonic()<self.expires and self.scene_ready():
            self.show('voice',self.voice,0,-.37,1.15,.8)
        else:
            self.hide('voice')

    def capture(self):
        if not self.scene_ready() or time.monotonic()<self.capture_retry:
            return None
        try:
            if self.context is None:
                form = QSurfaceFormat()
                form.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
                self.surface = QOffscreenSurface()
                self.surface.setFormat(form)
                self.surface.create()
                context = QOpenGLContext()
                context.setFormat(self.surface.format())
                if not context.create():
                    raise RuntimeError('OpenGLを初期化できません。')
                self.context = context
            if not self.context.makeCurrent(self.surface):
                raise RuntimeError('OpenGLコンテキストを使用できません。')
            try:
                if self.texture is None:
                    self.texture = self.compositor.getMirrorTextureGL(openvr.Eye_Left)
                texture, shared = self.texture
                gl = ctypes.windll.opengl32
                target = 0x0DE1
                self.compositor.lockGLSharedTextureForAccess(shared)
                try:
                    gl.glBindTexture(target,texture)
                    width, height = ctypes.c_int(),ctypes.c_int()
                    gl.glGetTexLevelParameteriv(target,0,0x1000,ctypes.byref(width))
                    gl.glGetTexLevelParameteriv(target,0,0x1001,ctypes.byref(height))
                    w,h = width.value,height.value
                    if not (0<w<=8192 and 0<h<=8192):
                        raise RuntimeError('ミラー映像を取得できません。')
                    data = (ctypes.c_ubyte*(w*h*4))()
                    gl.glGetTexImage(target,0,0x1908,0x1401,data)
                    if gl.glGetError():
                        raise RuntimeError('ミラー映像を読み取れません。')
                    return QImage(data,w,h,QImage.Format.Format_RGBA8888).mirrored(False,True)
                finally:
                    self.compositor.unlockGLSharedTextureForAccess(shared)
            finally:
                self.context.doneCurrent()
        except Exception as exc:
            self.error = f'SteamVR映像: {exc}'
            self.release_mirror()
            self.capture_retry = time.monotonic()+3
            return None

    def show_bubble(self, index, text, rect, image):
        try:
            depth = 1.6
            x,y = bubble_position(rect,image.width(),image.height(),self.system.getProjectionRaw(openvr.Eye_Left),depth)
            eye = self.system.getEyeToHeadTransform(openvr.Eye_Left).m
            world = [sum(eye[row][col]*value for col,value in enumerate((x,y,-depth)))+eye[row][3] for row in range(3)]
            self.show(f'chat-{index}',text,world[0],world[1],-world[2],max(.16,min(.54,rect.width()/image.width()*2.2)))
        except Exception:
            self.close()

    def release_mirror(self):
        if self.texture and self.context and self.context.makeCurrent(self.surface):
            try:
                self.compositor.releaseSharedGLTexture(*self.texture)
            except Exception:
                pass
            finally:
                self.context.doneCurrent()
        self.context = self.surface = self.texture = None

    def close(self):
        self.release_mirror()
        for handle in self.handles.values():
            try:
                self.overlay.destroyOverlay(handle)
            except Exception:
                pass
        self.handles.clear()
        self.drawn.clear()
        self.scene_pid = None
        self.in_vrchat = False
        if self.system is not None:
            openvr.shutdown()
            self.system = None
