import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from unittest.mock import patch
import time

import pytest
from openpyxl import Workbook
import qt_ui as q
from appendix_store import appendix_sources, available_years, list_sheets, original_file, register_appendix
from appendix_data import load_sheet
from appendix_view import open_appendix_view
from statement_database import register_statement
from statement_ui import open_statement_verify


def write_book(path, name, amount):
    book = Workbook()
    sheet = book.active
    sheet.title = name
    sheet.append(['항목', '금액'])
    sheet.append(['합계', amount])
    book.save(path)
    book.close()


def test_annual_category_replacement_and_original(tmp_path):
    settings = tmp_path / 'settings'
    path = tmp_path / '등록.xlsx'
    for kind, value in [('운영계산서', 0), ('재무상태표', 123)]:
        write_book(path, '명세', value)
        register_appendix(path, settings, 2026, kind)
    write_book(path, '교체', 456)
    with pytest.raises(ValueError, match='이미'):
        register_appendix(path, settings, 2026, '재무상태표')
    register_appendix(path, settings, 2026, '재무상태표', allow_replace=True)
    raw = path.read_bytes()
    path.write_bytes(b'invalid')
    with pytest.raises(ValueError, match='Excel'):
        register_appendix(path, settings, 2026, '재무상태표', allow_replace=True)
    path.unlink()
    assert available_years(settings)[:2] == ['2026', '2025']
    assert available_years()[0] == '2025'
    for kind, name, value in [('운영계산서','명세',0), ('재무상태표','교체',456)]:
        source = appendix_sources(kind, settings)['2026']
        assert list_sheets(kind, '2026', settings) == [name]
        assert load_sheet(source.database, name, '2026')['records'][0]['values'] == ['합계', value]
    assert original_file(source, '재무상태표').read_bytes() == raw


def test_viewer_upload_reopen_and_verify_connection(tmp_path):
    settings = tmp_path / 'settings'
    path = tmp_path / '2026회계연도 운영계산서 부속명세서.xlsx'
    write_book(path, '등록금명세서', 321)
    raw = path.read_bytes()
    opened = []
    root = q.Tk()
    errors = []

    def wait_for(predicate):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            q.application().processEvents()
            assert not errors, errors
            if predicate():
                return
            time.sleep(.01)
        pytest.fail(view._work_status.get())

    def button(name):
        return next(b for b in view._q.findChildren(q.W.QPushButton) if b.text() == name)

    def accept_dialog():
        dialog = q.W.QApplication.activeModalWidget()
        boxes = dialog.findChildren(q.W.QComboBox)
        assert [box.currentText() for box in boxes] == ['2026', '운영계산서']
        dialog.accept()

    try:
        with patch.object(q.messagebox, 'showerror', side_effect=lambda *args,**kw: errors.append(args)):
            view = open_appendix_view(root,lambda *a:None,opened.append,settings)
            wait_for(lambda: view._work_status.get().endswith('건'))
            with patch.object(q.filedialog, 'askopenfilename', return_value=str(path)):
                q.C.QTimer.singleShot(0, accept_dialog)
                button('파일 업로드').click()
            wait_for(lambda: view._work_status.get().startswith('2026년') and view._work_status.get().endswith('1건'))
            view.destroy()
            path.unlink()
            view = open_appendix_view(root,lambda *a:None,opened.append,settings)
            wait_for(lambda: view._work_status.get().startswith('2026년') and view._work_status.get().endswith('1건'))
            button('현재시트열기').click()
            assert opened[0].read_bytes() == raw
            assert view._appendix_model.sheet['records'][0]['values'] == ['합계',321]
            view.destroy()
            path = tmp_path / '2026회계연도.xlsx'
            write_book(path, '운영계산서(전체)', 321)
            register_statement(path, settings, 2026)
            open_statement_verify(root,lambda:tmp_path,lambda *a:None,opened.append,True)
            view = next(w for w in root.children.values() if isinstance(w,q.Toplevel))
            wait_for(lambda: '2026년 저장 자료를 연결' in view._work_status.get())
    finally:
        root.destroy()
