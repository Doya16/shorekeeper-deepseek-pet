"""DeepSeek API peak and off-peak hours (峰谷时刻).

DeepSeek's pricing page (https://api-docs.deepseek.com/zh-cn/quick_start/pricing, read 2026-12-13): Monday to Friday
9:00-12:00 and 14:00-18:00 Beijing time are peak hours, except Chinese statutory holidays; all other time, including
weekends and statutory holidays all day, is off-peak at half the peak price. A weekend workday moved by the holiday
schedule (调休上班) is still a Saturday or Sunday, so it stays off-peak.

Statutory holidays come from the State Council's yearly notices (gov.cn, via github.com/NateScarlet/holiday-cn).
Add the next year's list when its notice is published; a date in a year not listed here counts as an ordinary
weekday or weekend, and known() says so.
"""
from datetime import date,datetime,time,timedelta,timezone

BEIJING=timezone(timedelta(hours=8))
PEAK_WINDOWS=((time(9),time(12)),(time(14),time(18)))


def _days(*ranges):
    result=set()
    for first,last in ranges:
        day=date.fromisoformat(first); end=date.fromisoformat(last)
        while day<=end: result.add(day); day+=timedelta(days=1)
    return frozenset(result)


# 国务院办公厅关于 2026 年部分节假日安排的通知 (gov.cn/zhengce/zhengceku/202511/content_7047091.htm)
# and the 2027 notice (gov.cn/zhengce/zhengceku/202611/content_7085102.htm).
HOLIDAYS={
    2026:_days(('2026-01-01','2026-01-03'),('2026-02-15','2026-02-23'),('2026-04-04','2026-04-06'),('2026-05-01','2026-05-05'),
               ('2026-06-19','2026-06-21'),('2026-09-25','2026-09-27'),('2026-10-01','2026-10-07')),
    2027:_days(('2027-01-01','2027-01-03'),('2027-02-05','2027-02-13'),('2027-04-03','2027-04-05'),('2027-05-01','2027-05-05'),
               ('2027-06-09','2027-06-09'),('2027-09-15','2027-09-15'),('2027-10-01','2027-10-07')),
}


def beijing(moment=None):
    """A moment as Beijing time: now by default; a naive datetime is taken as local time."""
    if moment is None: return datetime.now(BEIJING)
    if isinstance(moment,(int,float)): return datetime.fromtimestamp(moment,BEIJING)
    return moment.astimezone(BEIJING)


def known(day):
    """Whether the holiday schedule of this date's year is listed."""
    return day.year in HOLIDAYS


def workday(day):
    """A day that can have peak hours: Monday to Friday and not a statutory holiday."""
    return day.weekday()<5 and day not in HOLIDAYS.get(day.year,())


def is_peak(moment=None):
    t=beijing(moment)
    return workday(t.date()) and any(start<=t.time()<end for start,end in PEAK_WINDOWS)


def next_change(moment=None):
    """When the price next switches between peak and off-peak, in Beijing time (within the next 40 days)."""
    t=beijing(moment); now_peak=is_peak(t); day=t.date()
    for offset in range(40):
        current=day+timedelta(days=offset)
        if not workday(current): continue
        for start,end in PEAK_WINDOWS:
            for edge in ((end,) if now_peak else (start,)):
                at=datetime.combine(current,edge,BEIJING)
                if at>t: return at
    return None


def status(moment=None):
    """What the indicator shows: peak or not, the next switch, and whether today's holiday schedule is known."""
    t=beijing(moment); change=next_change(t)
    return dict(peak=is_peak(t),next=change,known=known(t.date()),now=t)


def describe(info):
    """A short line such as '高峰时段 · 12:00 后转为空闲' for tooltips and the settings page."""
    name='高峰时段' if info['peak'] else '空闲时段'
    change=info['next']
    if change is None: return name
    after='转为空闲' if info['peak'] else '转为高峰'
    when=change.strftime('%H:%M') if change.date()==info['now'].date() else f"{change.month}月{change.day}日 {change.strftime('%H:%M')}"
    text=f'{name} · {when} {after}'
    if not info['known']: text+='（今年的法定节假日未收录，按普通日期计算）'
    return text
