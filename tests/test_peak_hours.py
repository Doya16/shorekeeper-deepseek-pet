import unittest
from datetime import datetime
from shorekeeper_pet import peak_hours
from shorekeeper_pet.peak_hours import BEIJING,is_peak,next_change,status,describe,workday
from shorekeeper_pet.pricing import peak


def at(*parts): return datetime(*parts,tzinfo=BEIJING)


class PeakHoursTests(unittest.TestCase):
    def test_weekday_windows(self):
        # Wednesday 2026-12-16
        self.assertFalse(is_peak(at(2026,12,16,8,59)))
        self.assertTrue(is_peak(at(2026,12,16,9,0)))
        self.assertTrue(is_peak(at(2026,12,16,11,59)))
        self.assertFalse(is_peak(at(2026,12,16,12,0)))
        self.assertFalse(is_peak(at(2026,12,16,13,30)))
        self.assertTrue(is_peak(at(2026,12,16,14,0)))
        self.assertTrue(is_peak(at(2026,12,16,17,59)))
        self.assertFalse(is_peak(at(2026,12,16,18,0)))

    def test_weekends_and_holidays_are_off_peak(self):
        self.assertFalse(is_peak(at(2026,12,19,10)))      # Saturday
        self.assertFalse(is_peak(at(2026,10,5,10)))       # National Day holiday, a Monday
        self.assertFalse(is_peak(at(2027,2,8,10)))        # Spring Festival 2027, a Monday
        self.assertFalse(is_peak(at(2026,10,10,10)))      # a Saturday made a workday by the schedule: still a Saturday
        self.assertTrue(is_peak(at(2026,10,9,10)))        # the Friday after the holiday

    def test_other_time_zones_are_converted(self):
        from datetime import timezone,timedelta
        utc=datetime(2026,12,16,2,30,tzinfo=timezone.utc)  # 10:30 in Beijing
        self.assertTrue(is_peak(utc))

    def test_next_change(self):
        self.assertEqual(next_change(at(2026,12,16,10)),at(2026,12,16,12))
        self.assertEqual(next_change(at(2026,12,16,12,30)),at(2026,12,16,14))
        self.assertEqual(next_change(at(2026,12,18,18,30)),at(2026,12,21,9))   # Friday evening -> Monday
        self.assertEqual(next_change(at(2026,9,30,18,1)),at(2026,10,8,9))      # across National Day

    def test_unknown_year_is_flagged(self):
        info=status(at(2028,3,1,10))
        self.assertFalse(info['known']); self.assertTrue(info['peak'])
        self.assertIn('未收录',describe(info))
        self.assertTrue(workday(at(2028,10,2).date()))

    def test_describe(self):
        self.assertEqual(describe(status(at(2026,12,16,10))),'高峰时段 · 12:00 转为谷时')
        self.assertEqual(describe(status(at(2026,12,18,19))),'谷值时段 · 12月21日 09:00 转为高峰')

    def test_pricing_uses_the_same_calendar(self):
        hour=lambda t:int(t.timestamp()//3600)
        self.assertTrue(peak(hour(at(2026,12,16,10))))
        self.assertFalse(peak(hour(at(2026,10,5,10))))

    def test_holiday_lists(self):
        for year,days in peak_hours.HOLIDAYS.items():
            self.assertTrue(all(d.year==year for d in days))
        self.assertEqual(len(peak_hours.HOLIDAYS[2026]),33); self.assertEqual(len(peak_hours.HOLIDAYS[2027]),29)


if __name__=='__main__': unittest.main()
