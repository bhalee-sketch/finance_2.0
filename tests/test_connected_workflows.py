import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import sys,time,tempfile,unittest
from unittest.mock import patch
from contextlib import ExitStack
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import qt_ui as q
from openpyxl import Workbook,load_workbook
from statement_ui import open_statement_verify
from finance_ui import open_ledger
from finance_data import LEDGER_COLUMNS

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.root=q.Tk();self.errors=[];self.opened=[];self.stack=ExitStack()
        self.root.report_callback_exception=lambda *a:self.errors.append(str(a))
        self.stack.enter_context(patch.object(q.messagebox,'showerror',side_effect=lambda *a,**k:self.errors.append(str(a))))
        self.stack.enter_context(patch('statement_ui.output_path',return_value=self.folder/'result.xlsx'))
        self.stack.enter_context(patch('ledger_cache.cache_folder',return_value=self.folder/'cache'))
    def tearDown(self):
        self.root.destroy();self.stack.close();self.tmp.cleanup()
    def window(self):
        return next(w for w in self.root.children.values() if isinstance(w,q.Toplevel))
    def wait(self,predicate):
        end=time.monotonic()+20
        while time.monotonic()<end:
            q.application().processEvents()
            if self.errors:self.fail(str(self.errors))
            if predicate():return
            time.sleep(.01)
        self.fail('Timed out')
    def click(self,w,text):
        next(b for b in w._q.findChildren(q.W.QPushButton) if b.text()==text).click()
    def test_appendix_database_verification(self):
        with patch('statement_catalog.discover_years',side_effect=AssertionError('External discovery')):
            open_statement_verify(self.root,lambda:self.folder,lambda *a:None,self.opened.append,True)
            w=self.window()
            self.wait(lambda:'저장 자료를 연결' in w._work_status.get())
            self.click(w,'검증 실행')
            self.wait(lambda:'건 중 일치' in w._work_status.get())
            self.assertFalse(self.opened)
            self.assertFalse((self.folder/'result.xlsx').exists())
            self.click(w,'엑셀로 열기')
            self.wait(lambda:bool(self.opened))
        book=load_workbook(self.opened[0]);self.assertGreater(book.active.max_row,10)
        results=[r[5].value for r in list(book.active)[1:]]
        self.assertTrue(set(results)<={'일치','차이','확인필요'})
        print('Appendix results:',{s:results.count(s) for s in set(results)})
        book.close()
    def test_combined_verification(self):
        from statement_database import register_statement
        settings=self.folder/'settings'
        school=self.folder/'university.xlsx'
        book=Workbook();book.active.title='자금계산서(전체)'
        book.active.append(['현금']+[None]*7+[-100])
        book.create_sheet('재무상태표(등록금)').append(['현금',None,None,None,12])
        book.create_sheet('재무상태표(전체)').append(['현금',None,None,None,200])
        book.create_sheet('운영계산서(전체)').append(['현금',None,None,None,300])
        for sheet in book:
            sheet.insert_rows(1);sheet['A1']='과목'
        book.save(school)
        register_statement(school,settings,2026)
        book['재무상태표(전체)']['E2']=400
        book.save(school);book.close()
        register_statement(school,settings,2025,allow_replace=True)
        school.unlink()
        combined=self.folder/'combined.xlsx'
        book=Workbook();book.active.append(['현금',None,100]);book.save(combined);book.close()
        open_statement_verify(self.root,lambda:self.folder,lambda *a:None,self.opened.append)
        w=self.window()
        self.wait(lambda:'2026회계연도' in w._work_status.get())
        boxes={b.accessibleName():b for b in w._q.findChildren(q.W.QComboBox)}
        buttons=[b.text() for b in w._q.findChildren(q.W.QPushButton)]
        self.assertEqual(buttons.count('파일 업로드'),1)
        self.assertNotIn('선택',buttons)
        with patch.object(q.filedialog,'askopenfilename',return_value=str(combined)) as choose:
            self.click(w,'파일 업로드')
            for year,mode,amount in [('2026','자금계산서 검증',-100),('2026','재무상태표 검증',200),
                                     ('2026','운영계산서 검증',300),('2025','재무상태표 검증',400)]:
                boxes['회계연도'].setCurrentText(year)
                boxes['검증 구분'].setCurrentText(mode)
                self.opened.clear()
                self.click(w,'검증 · 결과 저장');self.wait(lambda:bool(self.opened))
                result=load_workbook(self.opened[0],read_only=True)
                try:
                    row=next(r for r in result.active.values if r[0]=='현금')
                    self.assertEqual(row[0],'현금')
                    self.assertIn(f'={amount}',row[1])
                    self.assertEqual(row[5],'일치' if amount==-100 else '불일치')
                finally:result.close()
            choose.assert_called_once()
    def test_ledger_registration_survives_reopen_without_original(self):
        p=self.folder/'2024원장.xlsx';b=Workbook();s=b.active;s.append(LEDGER_COLUMNS)
        record=dict.fromkeys(LEDGER_COLUMNS,'');record.update(년도='2024',회계일자='20240301',차변=1234,대변=0,적요='거래 검증')
        s.append([record[k] for k in LEDGER_COLUMNS]);b.save(p);b.close()
        from ledger_database import discover_years
        self.stack.enter_context(patch('ledger_database.discover_years',side_effect=lambda db=None:discover_years(db) if db else {}))
        open_ledger(self.root,lambda:self.folder,lambda *a:None,lambda *a:None)
        w=self.window();self.wait(lambda:'저장된 원장 없음' in [x.text() for x in w._q.findChildren(q.W.QLabel)])
        with patch.object(q.filedialog,'askopenfilename',return_value=str(p)),patch.object(q.simpledialog,'askinteger',return_value=2024):
            self.click(w,'원장등록')
        self.wait(lambda:'1건 등록 완료' in w._work_status.get())
        w.destroy();p.unlink()
        open_ledger(self.root,lambda:self.folder,lambda *a:None,lambda *a:None)
        w=self.window()
        self.wait(lambda:w._work_status.get().startswith('원장 준비 완료'))
        self.assertEqual(w._ledger_model.rowCount(),0)
        self.click(w,'조회')
        self.wait(lambda:w._work_status.get().startswith('조회 완료'))
        labels=[x.text() for x in w._q.findChildren(q.W.QLabel)]
        self.assertTrue(any('차변 1,234원' in x and '1건' in x for x in labels),labels)

if __name__=='__main__':unittest.main()
