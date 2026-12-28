"""Read-only calendar projection of the current deposit catalog and monthly plans."""
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
import re
import sqlite3

from openpyxl.utils.datetime import from_excel

from account_verifier import account_key
from deposit_plan import load_drafts
from fixed_deposit_database import DATABASE, load_fixed_accounts


def maturity_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '').strip()
    try:
        if re.fullmatch(r'\d{5}(?:\.\d+)?', text):
            return from_excel(int(float(text))).date()
        if re.fullmatch(r'\d{8}', text):
            return datetime.strptime(text, '%Y%m%d').date()
        match = re.fullmatch(r'(\d{4})[./년-]\s*(\d{1,2})[./월-]\s*(\d{1,2})[일.]?(?:[ T]\d\d:\d\d:\d\d)?', text)
        if match:
            return date(*map(int, match.groups()))
    except ValueError:
        pass
    return None


def deposit_month(settings, day):
    folder = Path(settings) / 'deposit plan'
    database = folder / 'fixed_accounts.sqlite3'
    issues = []
    try:
        accounts = load_fixed_accounts(database if database.exists() else DATABASE)
    except (OSError, sqlite3.Error, ValueError, ArithmeticError):
        accounts = {}
        issues.append('정기예금 계좌 조회 실패')
    try:
        _, drafts = load_drafts(folder / 'drafts.json')
        for rows in drafts.values():
            for row in rows:
                fixed = row['fixed']
                if not account_key(fixed.get('account')) or not fixed.get('bank') or not fixed.get('name'):
                    raise ValueError('해지계획표의 계좌정보가 누락되었습니다.')
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        drafts = {}
        issues.append('해지계획표 조회 실패')
    events = defaultdict(dict)

    def include(due, key, account, source):
        if due and (due.year, due.month) == (day.year, day.month):
            events[due.isoformat()][key] = (account, source)

    # Inspect plans across month boundaries, e.g. a weekend maturity moved to Monday.
    planned = set()
    for rows in drafts.values():
        for row in rows:
            fixed = row['fixed']
            key = account_key(fixed['account'])
            planned.add((key, maturity_date(fixed.get('maturity'))))
            include(row['date'], key, fixed, '처리예정일')
    for key, account in accounts.items():
        due = maturity_date(account['maturity'])
        if (key, due) not in planned and (key, None) not in planned:
            include(due, key, account, '만기일')
    return {day: list(items.values()) for day, items in events.items()}, issues
