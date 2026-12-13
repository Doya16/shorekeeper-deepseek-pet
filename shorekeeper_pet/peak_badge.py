"""峰谷时刻: a small mark beside the pet showing whether DeepSeek is billing peak or off-peak prices right now.

Two looks: a glowing dot (green off-peak, red peak) or the character 峰 / 谷. Where it sits is a point relative to
the pet's square (percent of its width and height, default lower left, a little inside), so it follows her size and
position. Clicks pass through it to the pet. The schedule is in peak_hours.py.
"""
import time
from PySide6.QtCore import Qt,QRectF,QPointF,QTimer
from PySide6.QtGui import QPainter,QColor,QRadialGradient,QPainterPath,QPen,QFont
from PySide6.QtWidgets import QWidget
from . import peak_hours

STYLES={'dot':'泛光圆点','text':'文字「峰」「谷」'}
TEXT={True:'峰',False:'谷'}
BASE_PET=230  # sizes are given for the default pet size and scale with it


class PeakBadge(QWidget):
    def __init__(self,pet):
        super().__init__(pet); self.pet=pet; self.info=peak_hours.status(); self.preview_until=0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.timer=QTimer(self); self.timer.setInterval(20_000); self.timer.timeout.connect(self.refresh); self.timer.start()
        self.hide()

    def peak(self):
        """The state shown: the real one, or the other one for a few seconds while the settings preview it."""
        real=self.info['peak']
        return (not real) if time.monotonic()<self.preview_until else real

    def refresh(self):
        before=self.peak(); self.info=peak_hours.status()
        if self.preview_until and time.monotonic()>=self.preview_until: self.preview_until=0.0
        if before!=self.peak() or self.isVisible(): self.update()

    def preview_other(self,seconds=5.0):
        """Show the other state for a moment, so its colour can be checked."""
        self.preview_until=time.monotonic()+seconds; self.update()
        QTimer.singleShot(int(seconds*1000)+50,self.refresh)

    def colour(self):
        o=self.pet.options
        return QColor(o['peak_badge_peak_color'] if self.peak() else o['peak_badge_valley_color'])

    def side(self):
        """Width and height of the widget in pixels (the glow needs room around the mark)."""
        p=self.pet; o=p.options
        size=o['peak_badge_size']*o['pet_size']/BASE_PET*p.scale_factor
        return max(8,round(extent(size,o['peak_badge_style'])))

    def position_on_pet(self):
        p=self.pet; o=p.options
        if not o['peak_badge']: self.hide(); return
        s=p.scale_factor; r=p.pet_rect; side=self.side()
        cx=(r.left()+r.width()*o['peak_badge_x']/100)*s; cy=(r.top()+r.height()*o['peak_badge_y']/100)*s
        x=max(0,min(p.width()-side,round(cx-side/2))); y=max(0,min(p.height()-side,round(cy-side/2)))
        self.setGeometry(x,y,side,side); self.show(); self.raise_(); self.update()

    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        o=self.pet.options
        paint_mark(p,QPointF(self.width()/2,self.height()/2),self.width(),self.colour(),o['peak_badge_style'],self.peak(),o.get('font_family'))
        p.end()


def extent(size,style):
    """Width and height of the area a mark of this size needs, glow included."""
    return size*(2.6 if style=='dot' else 2.4)


def paint_mark(p,centre,side,colour,style,peak,family=None):
    """The mark in a square of `side` pixels around `centre` (also drawn by the settings preview)."""
    colour=QColor(colour)
    if style=='text': paint_text(p,colour,centre,side,peak,family)
    else: paint_dot(p,colour,centre,side)


def paint_dot(p,colour,centre,side):
    core=side/2.6/2
    glow=QRadialGradient(centre,side/2)
    for stop,alpha in ((0,235),(.3,170),(.6,70),(1,0)):
        c=QColor(colour); c.setAlpha(alpha); glow.setColorAt(stop,c)
    p.save(); p.setPen(Qt.PenStyle.NoPen); p.setBrush(glow); p.drawEllipse(centre,side/2,side/2)
    body=QRadialGradient(QPointF(centre.x()-core*.35,centre.y()-core*.35),core*1.3)
    body.setColorAt(0,QColor(colour).lighter(175)); body.setColorAt(.55,colour); body.setColorAt(1,QColor(colour).darker(125))
    p.setBrush(body); p.setPen(QPen(QColor(255,255,255,210),max(1.0,core*.16))); p.drawEllipse(centre,core,core); p.restore()


def paint_text(p,colour,centre,side,peak,family=None):
    # The character is about two thirds of the square; a soft glow in its colour, a white rim, then the colour.
    size=side/2.4*1.6
    f=QFont(family or 'Microsoft YaHei'); f.setPixelSize(max(6,round(size))); f.setBold(True)
    path=QPainterPath(); path.addText(0,0,f,TEXT[peak]); box=path.boundingRect()
    path.translate(centre.x()-box.center().x(),centre.y()-box.center().y())
    p.save()
    for width,alpha in ((size*.5,40),(size*.34,80)):
        c=QColor(colour); c.setAlpha(alpha)
        p.setPen(QPen(c,width,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
    p.setPen(QPen(QColor(255,255,255,245),max(1.5,size*.16),Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin)); p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(colour); p.drawPath(path); p.restore()
