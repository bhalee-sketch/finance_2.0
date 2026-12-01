import struct

import pytest
import xlrd
from openpyxl import load_workbook

from finance_data import merge_excel


def record(code, payload=b''):
    return struct.pack('<HH', code, len(payload)) + payload


def bof(section):
    return record(0x0809, struct.pack('<HHHHII', 0x0600, section, 0x0DBB, 0x07CC, 0x41, 6))


def exported_sheet(path, extra_record=b''):
    end = record(0x000A)
    header = bof(5) + record(0x00E0, bytes(20))
    name = b'Balance'
    boundsheet = struct.pack('<BB', len(name), 0) + name
    offset = len(header) + 4 + 6 + len(boundsheet) + len(end)
    directory = record(0x0085, struct.pack('<IBB', offset, 0, 0) + boundsheet)
    blank = record(0x0201, struct.pack('<HHH', 1, 8, 0))
    title = record(0x0204, struct.pack('<HHHHB', 1, 1, 0, 5, 0) + b'Title')
    amount = record(0x0203, struct.pack('<HHHd', 3, 8, 0, 123456))
    path.write_bytes(header + directory + end + blank * 3 + extra_record + bof(16) + title + amount + end)


def test_blank_records_before_sheet_and_report_coordinates(tmp_path):
    source = tmp_path / '합계잔액시산표(전체).xls'
    exported_sheet(source)
    with pytest.raises(xlrd.XLRDError, match='Expected BOF'):
        xlrd.open_workbook(str(source))
    dest, _ = merge_excel([source], tmp_path / '통합.xlsx')
    book = load_workbook(dest)
    try:
        sheet = book[source.stem]
        assert all(cell.value is None for cell in sheet[1])
        assert sheet['B2'].value == 'Title'
        assert sheet['I4'].value == 123456
    finally:
        book.close()
    with pytest.raises(ValueError, match='첫 행의 헤더'):
        merge_excel([source], tmp_path / '원장.xlsx', ledger=True)


def test_unexpected_record_stops_merge_without_replacing_prior_result(tmp_path):
    source = tmp_path / 'unexpected.xls'
    exported_sheet(source, record(0x0203, struct.pack('<HHHd', 1, 1, 0, 100)))
    target = tmp_path / '통합.xlsx'
    target.write_bytes(b'previous result')
    with pytest.raises(ValueError, match=source.name):
        merge_excel([source], target)
    assert target.read_bytes() == b'previous result'
