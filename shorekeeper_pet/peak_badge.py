"""峰谷时刻: shows whether DeepSeek is billing peak or off-peak prices right now, and how long until that changes.

Where it shows (peak_badge_place):
- 'pet': a mark beside the pet — a glowing dot (green off-peak, red peak) or the character 峰 / 谷 — at a point
  relative to the pet's square (percent of its width and height; default lower left, a little inside), with the
  countdown to the next switch right under it (or at a place of its own once unbound from the mark).
- 'quota': the same mark at the left end of the balance box; a click on it switches the box between the balance and
  the peak/off-peak state with its countdown.
Clicks on the mark beside the pet pass through to the pet. Hovering any of them shows the tooltip (tooltip_html).
The schedule is in peak_hours.py.
"""
import math,time
from PySide6.QtCore import Qt,QRectF,QPointF,QTimer
from PySide6.QtGui import QPainter,QColor,QRadialGradient,QPainterPath,QPen,QFont,QFontMetricsF
from PySide6.QtWidgets import QWidget,QToolTip
from . import peak_hours

STYLES={'dot':'泛光圆点','text':'文字「峰」「谷」'}
PLACES={'quota':'余额框左侧（点击切换）','pet':'桌宠旁'}
TEXT={True:'峰',False:'谷'}
BASE_PET=230  # sizes are given for the default pet size and scale with it
MIN_MARK=10   # never smaller than this (pixels), however small the pet or its zoom
MIN_COUNTDOWN=12


def remaining(info,now=None):
    """Seconds until the next switch, or None when none is known."""
    if info.get('next') is None: return None
    now=peak_hours.beijing(now)
    return max(0,int((info['next']-now).total_seconds()))


def countdown_text(seconds):
    """2h13m05s style, hours as many as needed (a long holiday has more than 24)."""
    if seconds is None: return '--h--m--s'
    hours,rest=divmod(int(seconds),3600); minutes,secs=divmod(rest,60)
    return f'{hours:02d}h{minutes:02d}m{secs:02d}s'


def tooltip_html(peak,seconds):
    if peak:
        title,line,until='DeepSeek 高峰时段','现在调用 DSH 将按谷时的两倍计费。','距离谷时还有'
    else:
        title,line,until='DeepSeek 谷值时段','现在调用 DSH 收费只有峰时的一半。','距离峰时还有'
    return f'<b>{title}</b><br>{line}<br>{until}：{countdown_text(seconds)}<br>右键桌宠可以关闭这个提示点'


def quota_text(peak,seconds):
    """What the balance box shows when switched to the peak/off-peak view."""
    return f"{'峰' if peak else '谷'} · {countdown_text(seconds)}"


class PeakBadge(QWidget):
    """The mark beside the pet. It also keeps the schedule for the countdown, the balance box and the tooltip."""
    def __init__(self,pet):
        super().__init__(pet); self.pet=pet; self.info=peak_hours.status(); self.preview_until=0.0; self.tip_shown=False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.countdown=PeakCountdown(pet,self)
        # Once a second: the countdown moves on, and an open tooltip follows it.
        self.timer=QTimer(self); self.timer.setInterval(1000); self.timer.timeout.connect(self.refresh); self.timer.start()
        self.hide()

    def peak(self):
        """The state shown: the real one, or the other one for a few seconds while the settings preview it."""
        real=self.info['peak']
        return (not real) if time.monotonic()<self.preview_until else real

    def seconds(self): return remaining(self.info)

    def refresh(self):
        before=self.peak(); self.info=peak_hours.status()
        if self.preview_until and time.monotonic()>=self.preview_until: self.preview_until=0.0
        if before!=self.peak() or self.isVisible(): self.update()
        if self.countdown.isVisible(): self.countdown.update()
        o=self.pet.options
        if o['peak_badge'] and o['peak_badge_place']=='quota' and (o['peak_badge_quota_view']=='peak' or before!=self.peak()):
            self.pet.update()  # the countdown each second; the switch's colour when the state changes
        self.follow_tooltip()

    def preview_other(self,seconds=5.0):
        """Show the other state for a moment, so its colour can be checked."""
        self.preview_until=time.monotonic()+seconds; self.update(); self.countdown.update(); self.pet.update()
        QTimer.singleShot(int(seconds*1000)+50,self.refresh)

    def colour(self,peak=None):
        o=self.pet.options; peak=self.peak() if peak is None else peak
        return QColor(o['peak_badge_peak_color'] if peak else o['peak_badge_valley_color'])

    def countdown_colour(self):
        o=self.pet.options
        return self.colour() if o['peak_countdown_follow'] else QColor(o['peak_countdown_color'])

    def side(self):
        """Width and height of the widget in pixels (the glow needs room around the mark)."""
        p=self.pet; o=p.options
        size=max(MIN_MARK,o['peak_badge_size']*o['pet_size']/BASE_PET*p.scale_factor)
        return round(extent(size,o['peak_badge_style']))

    def position_on_pet(self):
        p=self.pet; o=p.options
        if not o['peak_badge'] or o['peak_badge_place']!='pet': self.hide(); self.countdown.hide(); return
        s=p.scale_factor; r=p.pet_rect; side=self.side()
        cx=(r.left()+r.width()*o['peak_badge_x']/100)*s; cy=(r.top()+r.height()*o['peak_badge_y']/100)*s
        x=max(0,min(p.width()-side,round(cx-side/2))); y=max(0,min(p.height()-side,round(cy-side/2)))
        self.setGeometry(x,y,side,side); self.show(); self.raise_(); self.update()
        self.countdown.place(QPointF(x+side/2,y+side))

    # The tooltip: over the mark, its countdown, or the mark in the balance box.
    def hit(self,local):
        """Whether a point in the pet window's own pixels is over something of 峰谷时刻."""
        o=self.pet.options
        if not o['peak_badge']: return False
        if o['peak_badge_place']=='quota': return self.pet.peak_quota_hit(local)
        return (self.isVisible() and self.geometry().contains(local.toPoint())) or (self.countdown.isVisible() and self.countdown.geometry().contains(local.toPoint()))

    def show_tooltip(self,global_pos):
        QToolTip.showText(global_pos,tooltip_html(self.peak(),self.seconds()),self.pet); self.tip_shown=True

    def follow_tooltip(self):
        if not self.tip_shown: return
        from PySide6.QtGui import QCursor
        pos=QCursor.pos()
        if self.pet.isVisible() and self.hit(QPointF(self.pet.mapFromGlobal(pos))):
            QToolTip.showText(pos,tooltip_html(self.peak(),self.seconds()),self.pet)
        else: QToolTip.hideText(); self.tip_shown=False

    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        o=self.pet.options; p.setOpacity(self.pet.pointer_mode.avatar_opacity)  # fades with her while locked
        paint_mark(p,QPointF(self.width()/2,self.height()/2),self.width(),self.colour(),o['peak_badge_style'],self.peak(),o.get('font_family'))
        p.end()


class PeakCountdown(QWidget):
    """The countdown to the next switch. Bound to the mark it sits right under it; unbound, at its own point
    relative to the pet's square. Its colour follows the mark's unless one is chosen for it."""
    def __init__(self,pet,badge):
        super().__init__(pet); self.pet=pet; self.badge=badge
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus); self.hide()

    def font(self):
        p=self.pet; o=p.options
        f=QFont(o.get('font_family') or 'Microsoft YaHei'); f.setPixelSize(max(MIN_COUNTDOWN,round(o['peak_countdown_size']*o['pet_size']/BASE_PET*p.scale_factor))); f.setBold(True)
        return f

    def place(self,under):
        """under: the bottom centre of the mark, in the pet window's pixels."""
        p=self.pet; o=p.options
        if not o['peak_countdown']: self.hide(); return
        metrics=QFontMetricsF(self.font()); w=round(metrics.horizontalAdvance('000h00m00s')+8); h=round(metrics.height()+4)
        if o['peak_countdown_bound']: cx,top=under.x(),under.y()-h*.15
        else:
            s=p.scale_factor; r=p.pet_rect
            cx=(r.left()+r.width()*o['peak_countdown_x']/100)*s; top=(r.top()+r.height()*o['peak_countdown_y']/100)*s-h/2
        x=max(0,min(p.width()-w,round(cx-w/2))); y=max(0,min(p.height()-h,round(top)))
        self.setGeometry(x,y,w,h); self.show(); self.raise_(); self.update()

    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(self.badge.pet.pointer_mode.avatar_opacity)  # fades with her while locked
        paint_countdown(p,QRectF(self.rect()),self.font(),countdown_text(self.badge.seconds()),self.badge.countdown_colour())
        p.end()


def paint_countdown(p,rect,font,text,colour):
    """Countdown text with a white rim, centred in rect (also drawn by the settings preview)."""
    path=QPainterPath(); path.addText(0,0,font,text); box=path.boundingRect()
    path.translate(rect.center().x()-box.center().x(),rect.center().y()-box.center().y())
    p.save(); size=font.pixelSize()
    p.setPen(QPen(QColor(255,255,255,235),max(1.5,size*.22),Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(colour)); p.drawPath(path); p.restore()


def extent(size,style):
    """Width and height of the area a mark of this size needs, glow included."""
    return size*(2.6 if style=='dot' else 2.4)


def fit_font(base,text,width,smallest=8):
    """A copy of `base`, made smaller until `text` fits in `width` pixels (never below `smallest`)."""
    f=QFont(base); pixel=f.pixelSize()>0; size=f.pixelSize() if pixel else f.pointSizeF()
    while size>smallest and QFontMetricsF(f).horizontalAdvance(text)>width:
        size-=.5
        if pixel: f.setPixelSize(max(1,round(size)))
        else: f.setPointSizeF(size)
    return f


def paint_swap(p,centre,side,colour):
    """The switch at the left of the balance box: two arrows chasing each other round a circle, in the state's
    colour, on a faint disc so it reads as a button (also drawn by the settings preview)."""
    colour=QColor(colour); r=side*.3; width=max(1.6,side*.1); head=side*.17
    p.save(); p.setPen(Qt.PenStyle.NoPen); disc=QColor(colour); disc.setAlpha(34); p.setBrush(disc)
    p.drawEllipse(centre,side*.48,side*.48)
    p.setPen(QPen(colour,width,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin)); p.setBrush(Qt.BrushStyle.NoBrush)
    rect=QRectF(centre.x()-r,centre.y()-r,2*r,2*r)
    for start in (40,220):
        arc=QPainterPath(); arc.arcMoveTo(rect,start); arc.arcTo(rect,start,115); p.drawPath(arc)
        a=math.radians(start+125); tip=QPointF(centre.x()+r*math.cos(a),centre.y()-r*math.sin(a))
        along=QPointF(-math.sin(a),-math.cos(a)); out=QPointF(math.cos(a),-math.sin(a))
        arrow=QPainterPath(); arrow.moveTo(tip+along*head*.55); arrow.lineTo(tip-along*head*.45+out*head*.6)
        arrow.lineTo(tip-along*head*.45-out*head*.6); arrow.closeSubpath()
        p.save(); p.setPen(Qt.PenStyle.NoPen); p.setBrush(colour); p.drawPath(arrow); p.restore()
    p.restore()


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
