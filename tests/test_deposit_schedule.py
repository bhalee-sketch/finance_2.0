from datetime import date, datetime
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.utils.datetime import to_excel

from deposit_plan import save_drafts
from deposit_schedule import deposit_month, maturity_date
from fixed_deposit_database import import_fixed_accounts, store_fixed_accounts


def fixed(number, maturity):
    return {'account':number, 'name':'정기예금 '+number, 'bank':'은행', 'unit':'교비',
            'principal':10000,'maturity':maturity}


def test_bundled_dates_and_multiple_maturities(tmp_path):
    records = {}
    for y,m in [(2026,11),(2026,12),(2027,1),(2027,2)]:
        events, issues = deposit_month(tmp_path,date(y,m,1))
        assert not issues
        records.update(events)
    assert sum(map(len,records.values())) == 75
    assert len(records['2027-02-25']) == 17
    assert maturity_date('2026.2.29') is None
    for value in ('2027-02-03 00:00:00','2027.2.3','20270203','2027/2/3',to_excel(datetime(2027,2,3))):
        assert maturity_date(value)==date(2027,2,3)


def test_schedule_tracks_saved_dates_without_duplicating_editable_planner(tmp_path):
    import qt_ui as qt
    from dashboard_calendar import CalendarPanel, CHECK
    qt.application()
    folder = tmp_path/'deposit plan'
    source = folder/'fixed_accounts.sqlite3'
    first, second = fixed('001','2027.01.31'),fixed('002','2027.01.31')
    store_fixed_accounts(source,{'001':first,'002':second},'test')
    def schedule(day):
        rows = [] if not day else [{'fixed':first,'date':day,'gross':0,'corp':0,'local':0}]
        save_drafts(folder/'drafts.json',(2027,2),{'2027-02':rows})
    with patch('dashboard_calendar.background'):
        planner=CalendarPanel(tmp_path/'업무 기록.sqlite3')
        try:
            jan = date(2027,1,31)
            feb = date(2027,2,1)
            planner.select(jan)
            assert '정기예금 만기 2건' in planner.grid.currentItem().text()
            assert planner.agenda.count()==2
            schedule(feb)
            planner.reload()
            assert planner.agenda.count()==1 and '002' in planner.agenda.item(0).text()
            planner.store.save(None,{0:feb.isoformat(),1:'업무 점검'})
            planner.store.save(None,{0:feb.isoformat(),1:'확인',6:CHECK})
            planner.select(feb)
            planner.reload()
            assert planner.agenda.count()==2 and planner.checks.count()==1
            assert len(planner.store.month(feb))==2
            linked=planner.agenda.item(0)
            assert '정기예금 만기' in linked.text() and '001' in linked.text()
            assert '처리예정일' in linked.toolTip()
            with patch('dashboard_calendar.W.QDialog') as dialog:
                planner.edit(linked)
                dialog.assert_not_called()
            schedule(date(2027,2,2))
            planner.reload()
            assert '정기예금 만기' not in planner.grid.currentItem().text()
            assert planner.agenda.item(0).text()=='업무 점검'
            planner.select(date(2027,2,2))
            assert '정기예금 만기' in planner.grid.currentItem().text()
            schedule(None)
            planner.select(jan)
            assert planner.agenda.count()==2
            store_fixed_accounts(source,{'002':second},'new')
            planner.reload()
            assert planner.agenda.count()==1 and '002' in planner.agenda.item(0).text()
        finally:
            planner.close()


def test_excel_import_and_missing_date(tmp_path):
    file = tmp_path/'accounts.xlsx'
    book=Workbook()
    book.active.append(['계좌번호','은행명','계좌명','회계단위','원금','만기일'])
    book.active.append(['001','은행','예금','교비',10000,datetime(2027,1,12)])
    book.active.append(['002','은행','예금','교비',10000,None])
    book.save(file)
    book.close()
    import_fixed_accounts(file,tmp_path/'deposit plan'/'fixed_accounts.sqlite3')
    events, issues = deposit_month(tmp_path,date(2027,1,1))
    assert not issues
    assert list(events)==['2027-01-12'] and len(events['2027-01-12'])==1
