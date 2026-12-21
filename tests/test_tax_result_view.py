import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import sys,tempfile,time,unittest
from unittest.mock import patch
from contextlib import ExitStack
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from openpyxl import Workbook,load_workbook
import qt_ui as q
import app
from tax_result_view import read_issue_sheets

class TaxResultTests(unittest.TestCase):
    def test_blank_item_correction_requires_unique_pair(self):
        from tax_invoice_offset import generate_with_counts, offset_rows
        original = ['123-45-67890', None, '318,182.', '31,818.', '350,000.', '일반']
        correction = ['1234567890', '  ', '-318,182.', '-31,818.', '-350,000.', '일반(수정)']
        context = ('2026.11.02', '매입', '세금계산서')
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / '원본.xlsx'
            book = Workbook()
            book.active.append(['사업자번호','품목','공급가액','세액','합계금액','분류',
                                '작성일자','매입/출','계산서종류','Email','발행일자'])
            book.active.append([*original, *context, None, '2026.11.02'])
            book.active.append([*correction, *context, None, '2026.11.03'])
            book.save(source)
            book.close()
            path, remaining, removed = generate_with_counts(source, Path(folder) / '결과.xlsx')
            self.assertEqual((remaining, removed), (0, 2))
            result = load_workbook(path, read_only=True)
            try:
                summary = dict(result['처리요약'].values)
                self.assertEqual(summary['품목 공란 수정 상계 쌍'], 1)
                self.assertEqual(summary['상계 판정 불가 행'], 0)
                self.assertEqual(result['상계제외']['E4'].value, 0)
            finally:
                result.close()

        for rows, contexts in [
            ([original, original, correction], [context] * 3),
            ([original, correction, correction], [context] * 3),
            ([original, correction], None),
            ([original, correction], [context, None]),
            ([original, correction], [context, ('2026.11.03', '매입', '세금계산서')]),
            ([original, correction], [context, ('2026.11.02', '매출', '세금계산서')]),
            ([original, correction], [context, ('2026.11.02', '매입', '계산서')]),
            ([original, correction[:-1] + ['일반']], [context] * 2),
            ([original, correction[:3] + [-31817] + correction[4:]], [context] * 2),
        ]:
            with self.subTest(rows=rows, contexts=contexts):
                removed, counts = offset_rows(rows, range(6), contexts)
                self.assertFalse(removed)
                self.assertEqual(counts['상계 판정 불가 행'], len(rows))

    def test_verify_in_memory_does_not_request_output_path(self):
        from verifier import run,KINDS
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);month=root/'1월';month.mkdir()
            for kind in KINDS:
                for home in (True,False):
                    book=Workbook();sheet=book.active
                    if home:
                        sheet.append(['자료']);sheet.cell(10,2,'123-45-67890');sheet.cell(10,3,'업체')
                        for column,value in ((5,100),(6,10),(7,110)):sheet.cell(10,column,value)
                    else:
                        sheet.append(['사업자번호','거래처명'])
                        sheet.append(['1234567890','업체',None,None,None,100,10,110 if '세금' in kind else 100])
                    book.save(month/f'{"홈택스" if home else "학사"}_{kind}.xlsx');book.close()
            before=set(root.rglob('*.xlsx'))
            with patch('verifier.result_path',side_effect=AssertionError('Unexpected saving')):
                result=run(root,(1,),'test',save=False)
            try:
                self.assertEqual(len(result.sheetnames),5)
                self.assertTrue(all(not sheet['rows'] for sheet in read_issue_sheets(result)))
                self.assertEqual(set(root.rglob('*.xlsx')),before)
            finally:result.close()

    def test_offset_preview_and_explicit_export(self):
        from datetime import date
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            folder = Path(folder)
            month = folder / 'settings' / 'taxinvoice' / str(date.today().year) / '1월'
            month.mkdir(parents=True)
            source = folder / '미처리.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.append(['세금계산서 목록'])
            sheet.append(['사업자번호','품목','공급가액','세액','합계금액','분류'])
            for item, price in [('취소', 100), ('취소', -100), ('잔여', 2000)]:
                sheet.append(['1234567890', item, price, price // 10, price * 11 // 10, '일반'])
            book.save(source)
            book.close()
            original = source.read_bytes()
            stack.enter_context(patch.object(app, 'desktop', return_value=folder))
            stack.enter_context(patch('result_paths.desktop_dir', return_value=folder))
            stack.enter_context(patch('startup_update.check_on_start'))
            stack.enter_context(patch.object(q.Tk, 'mainloop'))
            opener = stack.enter_context(patch.object(app, 'open_result_file'))
            errors = stack.enter_context(patch.object(q.messagebox, 'showerror'))
            picker = stack.enter_context(patch.object(q.filedialog, 'askopenfilename',
                side_effect=['', str(folder / 'missing.xlsx'), str(source), '']))
            runner = stack.enter_context(patch('verifier.run'))
            app.main()
            root = q._default_root
            stack.callback(root.destroy)
            workspace = root._launcher.workspace
            workspace.open('g2c0')
            window = workspace.tabs['g2c0']
            q.application().processEvents()
            offset = next(b for b in window._q.findChildren(q.W.QPushButton) if b.text() == '미처리 상계')
            excel = next(b for b in window._q.findChildren(q.W.QPushButton) if b.text() == '엑셀로 열기')
            links = next(label for label in window._q.findChildren(q.W.QLabel) if '저장 폴더' in label.text())
            self.assertFalse(excel.isEnabled())
            self.assertFalse(links.isVisible())
            loading = stack.enter_context(patch('background_read.LoadingIndicator'))

            def wait_for_task():
                deadline = time.monotonic() + 5
                while window._read_task.busy and time.monotonic() < deadline:
                    q.application().processEvents()
                    time.sleep(.01)
                self.assertFalse(window._read_task.busy)
                self.assertTrue(offset.isEnabled())

            previous = window._work_status.get()
            offset.click()
            picker.assert_called_once()
            self.assertIs(picker.call_args.kwargs['parent'], window)
            self.assertEqual(Path(picker.call_args.kwargs['initialdir']), month)
            self.assertEqual(previous, window._work_status.get())
            offset.click()
            wait_for_task()
            errors.assert_not_called()
            self.assertIn('미처리 상계 중단', window._work_status.get())
            self.assertFalse(excel.isEnabled())
            self.assertEqual(offset.text(), '미처리 상계')
            opener.assert_not_called()
            offset.click()
            self.assertFalse(offset.isEnabled())
            self.assertIn('미처리 상계 중', window._work_status.get())
            self.assertEqual(Path(picker.call_args.kwargs['initialdir']), folder)
            wait_for_task()
            loading.assert_not_called()
            self.assertEqual(picker.call_count, 3)
            opener.assert_not_called()
            self.assertFalse((folder / '검증결과').exists())
            self.assertFalse(links.isVisible())
            self.assertTrue(excel.isEnabled())
            self.assertIn('미처리 잔여 1건 · 상계 제외 2건', window._work_status.get())
            self.assertEqual(original, source.read_bytes())
            view = window._tax_results
            self.assertEqual([view.tabs.tabText(i) for i in range(view.tabs.count())],
                             ['미처리결과 (1)', '상계제외 (2)', '원자료 (3)', '처리요약'])
            def shown():
                return [view.tree.item(item, 'values') for item in view.tree.get_children()]
            self.assertEqual(shown()[0], ['1234567890', '잔여', '2,000', '200', '2,200', '일반'])
            self.assertEqual(shown()[1][:5], ['합계', '', '2,000', '200', '2,200'])
            view.tabs.setCurrentIndex(1)
            self.assertEqual([r[4] for r in shown()], ['110', '-110', '0'])
            view.tabs.setCurrentIndex(2)
            self.assertEqual(len(shown()), 4)
            view.tabs.setCurrentIndex(3)
            self.assertIn(['미처리 잔여', '1'], shown())
            offset.click()  # Cancelling the picker keeps the current preview.
            self.assertEqual(view.tabs.currentIndex(), 3)
            opener.assert_not_called()
            source.unlink()
            excel.click()
            wait_for_task()
            opener.assert_called_once()
            target = Path(opener.call_args.args[0])
            self.assertEqual(target.parent, folder / '검증결과')
            self.assertTrue(target.name.startswith('세금계산서 미처리 상계_'))
            self.assertTrue(links.isVisible())
            self.assertEqual(links.toolTip(), str(target.parent))
            excel.click()
            wait_for_task()
            links.linkActivated.emit('folder')
            self.assertEqual([call.args[0] for call in opener.call_args_list], [target, target, target.parent])
            result = load_workbook(target, read_only=True)
            try:
                self.assertEqual(result.active.title, '미처리결과')
                self.assertEqual(result.active['B3'].value, '잔여')
                self.assertEqual(result.active['E4'].value, 2200)
                self.assertEqual(result['상계제외'].max_row, 5)
            finally:
                result.close()

            verify = next(b for b in window._q.findChildren(q.W.QPushButton) if b.text() == '검증 실행')
            verified = Workbook()
            verified.active.append(['금액검증', '금액차이'])
            verified.active.append(['차이', 750])
            runner.return_value = verified
            verify.click()
            self.assertFalse(excel.isEnabled())
            deadline = time.monotonic() + 5
            while not excel.isEnabled() and time.monotonic() < deadline:
                q.application().processEvents()
                time.sleep(.01)
            self.assertEqual(shown(), [['차이', '750']])
            excel.click()
            wait_for_task()
            normal = opener.call_args.args[0]
            self.assertTrue(normal.name.startswith('세금계산서 검증_'))
            source.write_bytes(original)
            with patch.object(q.filedialog, 'askopenfilename', return_value=str(source)):
                offset.click()
                wait_for_task()
            self.assertEqual(view.tabs.tabText(0), '미처리결과 (1)')
            self.assertEqual(opener.call_args.args[0], normal)
            excel.click()
            wait_for_task()
            self.assertNotIn(opener.call_args.args[0], (target, normal))
            errors.assert_not_called()

    def test_filter_and_embedded_result_after_verification(self):
        with tempfile.TemporaryDirectory() as folder,ExitStack() as stack:
            folder=Path(folder);output=folder/'result.xlsx';book=Workbook();book.active.title='검증요약'
            headers=['상태','사업자번호HT','상호_HT','공급가액차이','금액검증']
            sheet=book.create_sheet('01월_매입세금');sheet.append(headers)
            sheet.append(['양쪽','001','정상업체',0,'정상'])
            sheet.append(['양쪽','002','차이업체',100,'차이'])
            sheet.append(['홈택스만','003','단독업체',0,'정상'])
            sheet=book.create_sheet('01월_매출세금');sheet.append(headers);sheet.append(['양쪽','004','정상업체',0,'정상'])
            book.save(output);book.close()
            sheets=read_issue_sheets(output)
            self.assertEqual([len(s['rows']) for s in sheets],[1,0])
            stack.enter_context(patch.object(app,'desktop',return_value=folder))
            stack.enter_context(patch('result_paths.desktop_dir',return_value=folder))
            stack.enter_context(patch('startup_update.check_on_start'))
            stack.enter_context(patch.object(q.Tk,'mainloop'))
            opener=stack.enter_context(patch.object(app,'open_result_file'))
            memory_book=load_workbook(output)
            from decimal import Decimal
            memory_book['01월_매입세금']['D3']=Decimal('-22000.25')
            runner=stack.enter_context(patch('verifier.run',return_value=memory_book))
            app.main();root=q._default_root;errors=[]
            root.report_callback_exception=lambda *a:errors.append(str(a))
            try:
                workspace=root._launcher.workspace;workspace.open('g2c0');window=workspace.tabs['g2c0']
                q.application().processEvents()
                button=next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='검증 실행')
                offset=next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='미처리 상계')
                self.assertIs(button.parent(),offset.parent())
                self.assertLess(button.width(),180)
                boxes={b.accessibleName():b for b in window._q.findChildren(q.W.QComboBox) if b.accessibleName()}
                self.assertIs(boxes['검증 구분'].parent(),boxes['검증 연도'].parent())
                self.assertLess(boxes['검증 구분'].width(),240)
                self.assertLess(boxes['검증 월·기간'].width(),180)
                for text,name in [('검증 연도','검증 연도'),('검증','검증 구분'),('월·기간','검증 월·기간')]:
                    label=next(w for w in window._q.findChildren(q.W.QLabel) if w.text()==text)
                    label_y=label.mapToGlobal(label.rect().center()).y()
                    control=boxes[name]
                    self.assertLessEqual(abs(label_y-control.mapToGlobal(control.rect().center()).y()),2)
                downloads=next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='홈택스 자료 내려받기')
                self.assertIs(downloads.parent(),boxes['검증 월·기간'].parent())
                button.click();end=time.monotonic()+5
                while time.monotonic()<end:
                    q.application().processEvents()
                    if errors:self.fail(str(errors))
                    if window._tax_results.tabs.count()==2:break
                    time.sleep(.01)
                self.assertEqual(window._tax_results.tabs.count(),2)
                tree=window._tax_results.tree
                item,=tree.get_children()
                self.assertEqual(tree.item(item,'values'),['양쪽','002','차이업체','-22,000.25','차이'])
                self.assertIn('1건',window._work_status.get())
                opener.assert_not_called()
                self.assertFalse(list((folder/'검증결과').glob('*.xlsx')))
                self.assertEqual(runner.call_args.kwargs,{'save':False})
                excel=next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='엑셀로 열기')
                self.assertIs(excel.parent(),button.parent())
                excel.click()
                deadline=time.monotonic()+5
                while not opener.called and time.monotonic()<deadline:
                    q.application().processEvents();time.sleep(.01)
                opener.assert_called_once()
                self.assertTrue(Path(opener.call_args.args[0]).is_file())
                self.assertEqual(window._tax_results.tree._q.horizontalScrollBarPolicy(),q.C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                q.application().processEvents()
                widths=sum(window._tax_results.tree._q.columnWidth(i) for i in range(5))
                self.assertEqual(widths,window._tax_results.tree._q.viewport().width())
                self.assertEqual(runner.call_args.args[1],(1,))
                window._tax_results.tabs.setCurrentIndex(1);q.application().processEvents()
                self.assertFalse(window._tax_results.tree.get_children())
                self.assertIn('차이가 없습니다',window._tax_results.note.get())
            finally:root.destroy()

if __name__=='__main__':unittest.main()
