import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
import qt_ui as q
from statement_database import discover_statements, load_record, register_statement, viewer_statements
from statement_ui import open_statement_view


def write_statement(path, amount, title='재무상태표(등록금)'):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append(['과목', '당기', '전기'])
    sheet.append(['자산총계', amount, 0])
    book.save(path)
    book.close()


class StatementUploadTests(unittest.TestCase):
    def test_replacement_and_failed_upload_leave_other_years_and_bundle_intact(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / 'settings'
            path = Path(folder) / 'upload.xlsx'
            write_statement(path, 123)
            register_statement(path, settings, 2026)
            register_statement(path, settings, 2025, allow_replace=True)
            write_statement(path, 456)
            with self.assertRaises(ValueError):
                register_statement(path, settings, 2026)
            register_statement(path, settings, 2026, allow_replace=True)
            write_statement(path, 789, '다른 업무')
            with self.assertRaisesRegex(ValueError, '시트'):
                register_statement(path, settings, 2026, allow_replace=True)
            path.unlink()
            catalog = viewer_statements(settings)
            self.assertEqual(list(catalog)[:2], ['2026', '2025'])
            for year, value in [('2025','123'), ('2026','456')]:
                self.assertEqual(load_record(catalog[year])['sheets'][0]['rows'][0][1], value)
            self.assertNotEqual(catalog['2025'].database, discover_statements()['2025'].database)
            self.assertEqual(catalog['2024'], discover_statements()['2024'])

    def test_viewer_registers_selects_exports_and_reopens(self):
        root = q.Tk()
        errors = []
        def wait_for(predicate):
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                q.application().processEvents()
                self.assertFalse(errors, errors)
                if predicate():return
                time.sleep(.01)
            self.fail(view._work_status.get())
        def open_view():
            open_statement_view(root, lambda: desktop, lambda *a: None, opened.append)
            return next(w for w in root.children.values() if isinstance(w, q.Toplevel))
        def button(label):
            return next(w for w in view._q.findChildren(q.W.QPushButton) if w.text() == label)
        opened = []
        try:
            with tempfile.TemporaryDirectory() as folder, patch.object(q.messagebox, 'showerror',
                    side_effect=lambda *a, **kw: errors.append(a)):
                desktop = Path(folder)
                path = desktop / '2026회계연도.xlsx'
                write_statement(path, 7654321)
                view = open_view()
                wait_for(lambda: '행' in view._work_status.get() and '중' not in view._work_status.get())
                with patch.object(q.filedialog, 'askopenfilename', return_value=str(path)), patch.object(
                        q.simpledialog, 'askinteger', return_value=2026) as choose_year:
                    button('파일 업로드').click()
                    self.assertEqual(choose_year.call_args.kwargs['initialvalue'], 2026)
                def uploaded():
                    return all(word in view._work_status.get() for word in ('2026', '재무상태표(등록금)', '1행'))
                wait_for(uploaded)
                path.unlink()
                for label in ('현재 화면 Excel 저장','연도 전체 Excel 저장'):
                    target = desktop / (label + '.xlsx')
                    with patch('statement_ui.output_path', return_value=target):
                        button(label).click()
                        wait_for(lambda: target in opened)
                    book = load_workbook(target, read_only=True)
                    try:
                        self.assertTrue(any(str(v).replace(',','') == '7654321'
                            for row in book.active.values for v in row))
                    finally:
                        book.close()
                view.destroy()
                view = open_view()
                wait_for(uploaded)
        finally:
            root.destroy()
