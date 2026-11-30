from datetime import date
from decimal import Decimal
import io
import json
import os
from unittest.mock import patch
from urllib.error import HTTPError

from dashboard_widgets import trend_axis
from korean_holidays import load_holidays


def test_live_data_cache_refresh_and_unpublished_year(tmp_path):
    days = {'2026-08-17': ['대체공휴일(광복절)']}
    with patch('korean_holidays.urlopen', return_value=io.BytesIO(json.dumps(days).encode())) as request:
        assert load_holidays(2026, tmp_path).days == days
        assert load_holidays(2026, tmp_path).days == days
        assert request.call_count == 1
    os.utime(tmp_path/'2026.json', (0, 0))
    with patch('korean_holidays.urlopen', side_effect=OSError('offline')):
        offline = load_holidays(2026, tmp_path)
        assert offline.days == days
        assert '저장 자료' in offline.status
    with patch('korean_holidays.urlopen', side_effect=HTTPError('url', 404, '', {}, None)):
        unavailable = load_holidays(2035, tmp_path)
        assert not unavailable.days
        assert '미제공' in unavailable.status
    with patch('korean_holidays.urlopen', return_value=io.BytesIO(b'{"2027-01-01": ["x"]}')):
        assert load_holidays(2026, tmp_path).days == days


def test_calendar_keeps_holidays_separate_from_tasks_and_ignores_late_year(tmp_path):
    import qt_ui as qt
    from dashboard_calendar import CalendarPanel
    from korean_holidays import HolidayYear

    qt.application()
    class CalendarDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 8, 1)

    with patch('dashboard_calendar.date', CalendarDate), patch('dashboard_calendar.background') as jobs:
        panel = CalendarPanel(tmp_path/'업무 기록.sqlite3')
        try:
            panel.select(date(2026,8,17))
            current = jobs.call_args.args[2]
            panel.select(date(2027,1,1))
            later = jobs.call_args.args[2]
            current(HolidayYear({'2026-08-17': ['대체공휴일(광복절)']}, float('inf')))
            assert panel.day == date(2027,1,1)
            assert panel.agenda.item(0).text() == '등록된 일정 없음'
            later(HolidayYear({'2027-01-01':['1월 1일']}, float('inf')))
            assert panel.agenda.item(0).text() == '공휴일 · 1월 1일'
            panel.store.save(None, {0:'2026-08-17', 1:'업무 점검'})
            panel.select(date(2026,8,17))
            item = panel.grid.currentItem()
            assert '대체공휴일(광복절)' in item.text()
            assert '업무 점검' in item.toolTip()
            assert panel.grid.minimumHeight() >= 445
            assert panel.agenda.count() == 2
            assert len(panel.store.month(panel.day)) == 1
        finally:
            panel.close()


def test_trend_axis_tracks_data_and_keeps_zero_when_observed():
    for raw in [('714','1151'),('-110','-80'),('-5','14'),('7','7'),('0','0'),
                ('0','116'),('1.00000001','1.00000002')]:
        values = list(map(Decimal, raw))
        low, high, ticks = trend_axis(values)
        assert low <= min(values) <= max(values) <= high and low < high
        assert ticks and all(low <= t <= high for t in ticks)
        if min(values) > 0:
            assert low > 0
        if max(values) < 0:
            assert high < 0
        if min(values) <= 0 <= max(values):
            assert 0 in ticks
