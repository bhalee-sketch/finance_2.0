from openpyxl import Workbook

from statement_appendix import run_statement_appendix_verification


def test_reserve_cells_follow_registered_fiscal_year(tmp_path):
    accounts = ['임의연구적립금', '임의건축적립금', '임의장학적립금', '임의특정목적적립금']
    statement = tmp_path / '2025회계연도.xlsx'
    appendix = tmp_path / '부속명세서.xlsx'
    book = Workbook()
    balance = book.active
    balance.title = '재무상태표(전체)'
    for account, value in zip(accounts, (110, 120, 150, 170)):
        balance.append([account, None, None, None, value])
    book.create_sheet('자금계산서(전체)').append(['과목', '등록금', '비등록금'])
    book.save(statement)
    book.close()
    book = Workbook()
    sheet = book.active
    sheet.title = '적립금명세서'
    for row in range(11, 18):
        sheet.cell(row, 8, 10 * row)
    book.save(appendix)
    book.close()

    def reserve_items(**options):
        result = run_statement_appendix_verification('.', str(statement), str(appendix), **options)
        return {item['account']: item for item in result['items'] if item['account'] in accounts}

    current = reserve_items(fiscal_year='2026')
    assert [current[a]['supp_amount'] for a in accounts] == [110, 120, 150, 170]
    assert all(current[a]['is_match'] for a in accounts)
    previous = reserve_items()
    assert [previous[a]['supp_amount'] for a in accounts] == [110, 250, 140, 160]
