"""Subtitle opacity and microphone threshold controls, with aligned RMS metering."""
import math
import time
from PySide6.QtCore import Qt, Signal, QRectF, QLineF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QWidget, QSlider, QLabel, QHBoxLayout, QVBoxLayout,
                              QStyle, QStyleOptionSlider, QSizePolicy)


class OpacityControl(QWidget):
    valueChanged = Signal(int)

    def __init__(self, value):
        super().__init__()
        row=QHBoxLayout(self); row.setContentsMargins(0,0,0,0)
        self.slider=QSlider(Qt.Horizontal); self.slider.setRange(0,100); self.slider.setValue(value)
        self.slider.setMinimumHeight(34)
        self.slider.setAccessibleName('字幕背景の濃さ')
        self.slider.setToolTip('0%で背景透明、100%で黒背景。文字の濃さは変わりません。')
        self.readout=QLabel(f'{value}%'); self.readout.setMinimumWidth(44); self.readout.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        row.addWidget(self.slider,1); row.addWidget(self.readout)
        self.slider.valueChanged.connect(self._changed)

    def value(self): return self.slider.value()

    def setValue(self, value): self.slider.setValue(int(value))

    def _changed(self,value):
        self.readout.setText(f'{value}%'); self.valueChanged.emit(value)


class LevelThresholdSlider(QSlider):
    MINIMUM=0.001
    MAXIMUM=0.3

    def __init__(self,name='マイク感度'):
        super().__init__(Qt.Horizontal)
        self.setRange(0,1000); self.setSingleStep(10); self.setPageStep(50)
        self.setMinimumHeight(34); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.level=0.0
        self.peak_level=0.0; self.peak_until=0.0; self.last_level_at=time.monotonic()
        self.setAccessibleName(name)

    @classmethod
    def position_for(cls,value):
        if not math.isfinite(value) or value <= cls.MINIMUM: return 0
        return min(1000,round(1000*math.log(value/cls.MINIMUM)/math.log(cls.MAXIMUM/cls.MINIMUM)))

    @classmethod
    def threshold_for(cls,position):
        return round(cls.MINIMUM*(cls.MAXIMUM/cls.MINIMUM)**(position/1000),3)

    def set_level(self, level):
        now=time.monotonic(); elapsed=max(0,now-self.last_level_at); self.last_level_at=now
        self.level=max(0.0,float(level)) if math.isfinite(level) else 0.0
        if self.level>=self.peak_level:
            self.peak_level=self.level; self.peak_until=now+.7
        elif now>self.peak_until:
            self.peak_level=max(self.level,self.peak_level*math.exp(-elapsed/.25))
            if self.peak_level<self.MINIMUM: self.peak_level=0.0
        self.update()

    def clear_level(self):
        self.level=self.peak_level=self.peak_until=0.0; self.update()

    def paintEvent(self,event):
        option=QStyleOptionSlider(); self.initStyleOption(option)
        groove=self.style().subControlRect(QStyle.CC_Slider,option,QStyle.SC_SliderGroove,self)
        handle=self.style().subControlRect(QStyle.CC_Slider,option,QStyle.SC_SliderHandle,self)
        painter=QPainter(self); painter.setRenderHint(QPainter.Antialiasing)
        track=QRectF(groove.left()+handle.width()/2,self.height()/2-6,max(1,groove.width()-handle.width()),12)
        painter.setPen(Qt.NoPen); painter.setBrush(QColor('#e9e1cc')); painter.drawRoundedRect(track,5,5)
        fraction=self.position_for(self.level)/1000 if self.level>0 else 0
        if fraction:
            active=self.level>=self.threshold_for(self.value())
            painter.setBrush(QColor('#519984' if active else '#bba56d'))
            painter.drawRoundedRect(QRectF(track.left(),track.top(),track.width()*fraction,track.height()),5,5)
        if self.peak_level>self.level*1.05:
            peak_x=track.left()+track.width()*self.position_for(self.peak_level)/1000
            painter.setPen(QPen(QColor('#62543c'),2))
            painter.drawLine(QLineF(peak_x,track.top()-2,peak_x,track.bottom()+2))
        painter.setPen(QPen(QColor('#62543c'),2)); painter.setBrush(QColor('#ffffff'))
        painter.drawEllipse(QRectF(handle.center().x()-9,self.height()/2-9,18,18))
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush); painter.setPen(QPen(QColor('#96804a'),1))
            painter.drawRoundedRect(self.rect().adjusted(1,1,-1,-1),5,5)
        painter.end()


class SensitivityControl(QWidget):
    valueChanged = Signal(float)

    def __init__(self, value, name='マイク感度'):
        super().__init__()
        self._threshold=float(value)
        self.monitoring=False
        column=QVBoxLayout(self); column.setContentsMargins(0,0,0,0); column.setSpacing(2)
        self.slider=LevelThresholdSlider(name); self.slider.setValue(self.slider.position_for(value)); column.addWidget(self.slider)
        self.slider.valueChanged.connect(self._changed)
        self._update_description()

    def value(self): return self._threshold

    def setValue(self,value):
        value=max(.001,min(.3,round(float(value),3)))
        old=self._threshold; self._threshold=value
        self.slider.blockSignals(True); self.slider.setValue(self.slider.position_for(value)); self.slider.blockSignals(False)
        if value!=old: self.valueChanged.emit(value)
        self._update_description()

    def _changed(self,position):
        value=self.slider.threshold_for(position)
        if value!=self._threshold:
            self._threshold=value; self.valueChanged.emit(value)
        self._update_description()

    def set_level(self,level):
        self.slider.set_level(level); self._update_description()

    def set_monitoring(self,active):
        self.monitoring=bool(active)
        if not active: self.slider.clear_level()
        self._update_description()

    def _update_description(self):
        self.slider.setAccessibleDescription(
            f'左ほど小さな音を拾います。音量基準 {self._threshold:.3f}。入力音量 {self.slider.level:.3f}')
