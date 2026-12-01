import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
import qt_ui as q
from suspense_data import FIELDS, load_ledger
from suspense_engine import run
from suspense_manual import prepare_match, apply_manual_match
from suspense_ui import open_suspense


def workbook(path):
    book=Workbook()
    sheet=book.active
    sheet.title='공통원장'
    sheet.append((*FIELDS,'목'))
    for account,day,name,debit,credit in [
        ('미수금',1,'정상거래',100,0),('미수금',2,'정상거래',0,100),
        ('미수금',3,'부분거래',250,0),('미수금',4,'부분거래',0,150),
        ('미수금',1,'선회수',0,17),('미수금',3,'선회수',17,0),
        ('가수금',1,'예치금',0,300),('가수금',2,'예치금',300,0),
    ]:
        sheet.append((str(sheet.max_row),f'2026-04-{day:02}',name,name,debit,credit,name,account))
    book.save(path)
    book.close()


class ReceivableTests(unittest.TestCase):
    def test_original_columns_chronology_and_partial_approval_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'원장.xlsx'
            workbook(source)
            ledger=load_ledger(source,'공통원장','미수금')
            result=run(ledger)
            self.assertEqual((len(ledger['rows']),len(ledger['excluded'])),(6,2))
            self.assertEqual(len(result['groups']),1)
            group=result['groups'][0]
            byrow={t.row:t.row_id for t in ledger['rows']}
            self.assertEqual((group.debits,group.credits),((byrow[2],),(byrow[3],)))
            updated=prepare_match(result,{}, {byrow[4]:250,byrow[5]:150},'담당자','일부 회수',allow_partial=True)
            for review in [apply_manual_match(result,updated),run(ledger,updated)]:
                check=review['validation']
                self.assertTrue(check['ok'])
                self.assertEqual((check['debit'],check['credit'],check['net']),(367,267,100))
                self.assertEqual(check['residual'][byrow[4]],(100,0))
                self.assertEqual(check['residual'][byrow[5]],(0,0))
                self.assertEqual(check['residual'][byrow[6]],(0,17))
            suspense=run(load_ledger(source,'공통원장'))
            self.assertEqual(len(suspense['groups']),1)
            self.assertEqual(suspense['validation']['debit'],300)

    def test_upload_and_export_each_window_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            desktop=Path(folder)
            source=desktop/'통합.xlsx'
            workbook(source)
            root=q.Tk()
            try:
                for name,directory in [('미수금','receivable'),('가수금','suspense')]:
                    opened=[]
                    open_suspense(root,lambda:desktop,lambda w,x,y:w.geometry(f'{x}x{y}'),opened.append,name)
                    view=next(w for w in root.children.values() if isinstance(w,q.Toplevel))
                    def button(label):
                        return next(b for b in view._q.findChildren(q.W.QPushButton) if b.text()==label)
                    def wait(predicate):
                        deadline=time.monotonic()+25
                        while time.monotonic()<deadline:
                            q.application().processEvents()
                            if predicate():return
                            time.sleep(.01)
                        self.fail(view._work_status.get())
                    output=desktop/(name+'.xlsx')
                    self.assertEqual(view.title(),name+' 정산검증')
                    with patch.object(q.filedialog,'askopenfilename',return_value=str(source)), patch(
                            'suspense_ui.result_path',return_value=output) as target:
                        button('파일 선택').click()
                        wait(lambda:'시트를 확인' in view._work_status.get())
                        button('정산검증 실행').click()
                        wait(lambda:(desktop/'settings'/directory/'approvals.json').is_file())
                        button('현재화면 엑셀열기').click()
                        wait(lambda:bool(opened))
                        self.assertTrue(target.call_args.args[0].startswith(name+'_'))
                        book=load_workbook(output,read_only=True)
                        records=list(book.active.values)
                        book.close()
                        self.assertGreater(len(records),1)
                        self.assertTrue(any(('정상거래' if name=='미수금' else '예치금') in row for row in records))
                    view.destroy()
            finally:
                root.destroy()
