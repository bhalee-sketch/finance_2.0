"""Annual Korean public holidays from the holidays-kr monthly-almanac dataset."""
from dataclasses import dataclass
from datetime import date
from http.client import HTTPException
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
from urllib.error import HTTPError
from urllib.request import urlopen

BASE_URL = 'https://raw.githubusercontent.com/hyunbinseo/holidays-kr/main/public'
CACHE_SECONDS = 7 * 24 * 3600
RETRY_SECONDS = 300


@dataclass(frozen=True)
class HolidayYear:
    days: dict[str, list[str]]
    next_check: float
    status: str = ''


def validate_days(year, data):
    if not isinstance(data, dict) or not data:
        raise ValueError('공휴일 자료 형식 오류')
    for key, names in data.items():
        day = date.fromisoformat(key)
        if (day.year != year or key != day.isoformat() or not isinstance(names, list) or not names
                or not all(isinstance(name, str) and name.strip() for name in names)):
            raise ValueError('공휴일 날짜 또는 명칭 오류')
    return data


def load_holidays(year, directory):
    cache = Path(directory) / f'{year}.json'
    previous = None
    now = time.time()
    try:
        previous = validate_days(year, json.loads(cache.read_text(encoding='utf-8')))
        stamp = cache.stat().st_mtime
        if stamp <= now < stamp + CACHE_SECONDS:
            return HolidayYear(previous, stamp + CACHE_SECONDS)
    except (OSError, ValueError, TypeError):
        pass

    try:
        with urlopen(f'{BASE_URL}/{year}.json', timeout=6) as response:
            days = validate_days(year, json.load(response))
    except (OSError, HTTPException, ValueError, TypeError) as error:
        missing = isinstance(error, HTTPError) and error.code == 404
        message = '공휴일 자료 미제공' if missing else '공휴일 조회 실패'
        if previous is not None:
            message += ' · 저장 자료 표시'
        return HolidayYear(previous or {}, now + RETRY_SECONDS, message)

    # Atomic replacement also permits concurrent application windows to read the cache.
    temporary = None
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=cache.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(days, stream, ensure_ascii=False)
        temporary.replace(cache)
    except OSError:
        pass  # Fresh results remain available in memory if this directory is read-only.
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return HolidayYear(days, now + CACHE_SECONDS)
