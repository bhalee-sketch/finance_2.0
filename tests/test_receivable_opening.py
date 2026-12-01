import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from openpyxl import Workbook
import qt_ui as q

from receivable_opening import change_opening,opening_year
from suspense_data import load_ledger,FIELDS
from suspense_engine import run
from suspense_export import summary
from suspense_manual import apply_manual_match,prepare_match,release_matches
from suspense_store import load_settings
from suspense_ui import open_suspense


class OpeningTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.desktop=Path(self.temp.name)
        self.path=self.desktop/'2026회계연도.xlsx'
        self.make_book()
        self.ledger=load_ledger(self.path,'원장','미수금')

    def make_book(self,amount=25000):
        book=Workbook()
        for sheet in [book.active,book.create_sheet('다른 원장')]:
            if sheet==book.active:sheet.title='원장'
            sheet.append((*FIELDS,'목'))
            sheet.append(('1','2027-02-28','재무팀','거래처',0,amount,'수납','미수금'))
        book.save(self.path);book.close()

    def add(self,money):
        return change_opening({},self.ledger,2026,'','재무팀','거래처',money)

    def test_fiscal_year_scoping_amounts_and_manual_replay(self):
        self.assertEqual(opening_year(self.ledger,{}),2026)
        settings=self.add('100,000')
        result=run(self.ledger,settings)
        opening=settings['opening_receivables'][0]['id']
        payment=self.ledger['rows'][0].row_id
        metrics=dict(summary(result))
        self.assertEqual((metrics['전기이월 등록액'],metrics['원본 차변합계'],metrics['원본 대변합계']),(100000,0,25000))
        self.assertEqual(len(run(result['ledger'],settings)['ledger']['rows']),2)
        approved=prepare_match(result,settings,{opening:100000,payment:25000},'담당자','회수',True)
        manual=apply_manual_match(result,approved)
        self.assertEqual(run(self.ledger,approved)['validation']['residual'][opening],(75000,0))
        with self.assertRaisesRegex(ValueError,'취소'):
            change_opening(approved,self.ledger,2026,'','재무팀','거래처','',opening,True)
        released=release_matches(manual,approved,{manual['groups'][0].id})
        deleted=change_opening(released['settings'],self.ledger,2026,'','재무팀','거래처','',opening,True)
        self.assertEqual(run(released['ledger'],deleted)['validation']['debit'],0)
        edited=change_opening(settings,self.ledger,2026,'','재무팀','거래처',25000,opening)
        self.assertEqual(len(run(self.ledger,edited)['groups']),1)
        self.assertEqual(run(load_ledger(self.path,'다른 원장','미수금'),settings)['validation']['debit'],0)
        self.make_book(80000)
        self.assertEqual(run(load_ledger(self.path,'원장','미수금'),settings)['validation']['net'],20000)
        with self.assertRaisesRegex(ValueError,'같은'):
            change_opening(settings,self.ledger,2026,'','재무팀','거래처','90')
        for invalid in ('0','-11','1.2','abc'):
            with self.assertRaises(ValueError):self.add(invalid)

    def test_duplicate_source_carryovers_and_another_fiscal_year(self):
        from dataclasses import replace
        from datetime import date
        original=self.ledger['rows'][0]
        row=replace(original,voucher='전기이월',debit=45000,credit=0)
        with self.assertRaisesRegex(ValueError,'원장'):
            change_opening({},dict(self.ledger,rows=[row]),2026,'','재무팀','거래처',45000)
        settings=self.add(25000)
        next_year=dict(self.ledger,rows=[replace(original,day=date(2027,3,1))])
        self.assertEqual(run(next_year,settings)['validation']['debit'],0)
        empty=dict(self.ledger,rows=[],path=str(self.desktop/'빈 원장.xlsx'))
        entries=change_opening({},empty,2024,'','','',50000)
        result=run(empty,entries)
        self.assertEqual(result['ledger']['rows'][0].day,date(2024,3,1))
        self.assertEqual(result['validation']['net'],50000)

    def test_editor_saves_and_reloads_without_modifying_excel(self):
        before=self.path.read_bytes()
        parent=q.Tk()
        errors=[]
        def wait(predicate):
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                q.application().processEvents()
                self.assertFalse(errors,errors)
                if predicate():return
                time.sleep(.01)
            self.fail(view._work_status.get())
        def button(widget,label):
            return next(b for b in widget._q.findChildren(q.W.QPushButton) if b.text()==label)
        try:
            with patch.object(q.messagebox,'showerror',side_effect=lambda *a,**kw:errors.append(a)),patch.object(q.filedialog,'askopenfilename',return_value=str(self.path)):
                open_suspense(parent,lambda:self.desktop,lambda w,x,y:w.geometry(f'{x}x{y}'),lambda _:None,'미수금')
                view=next(w for w in parent.children.values() if isinstance(w,q.Toplevel))
                button(view,'파일 선택').click()
                wait(lambda:'시트를 확인' in view._work_status.get())
                button(view,'전기이월 미수금 등록').click()
                def dialogs():return [w for w in view.children.values() if isinstance(w,q.Toplevel) and w.title()=='전기이월 미수금 등록']
                wait(dialogs);dialog=dialogs()[0]
                fields={f.accessibleName():f for f in dialog._q.findChildren(q.W.QLineEdit)}
                fields['거래처'].setText('거래처');fields['부서'].setText('재무팀');fields['이월 금액(원)'].setText('25000')
                self.assertEqual(fields['이월 금액(원)'].text(),'25,000')
                button(dialog,'추가').click()
                wait(lambda:'검산 완료' in view._work_status.get())
                saved=load_settings(self.desktop/'settings'/'receivable'/'approvals.json')
                result=run(load_ledger(self.path,'원장','미수금'),saved)
                self.assertEqual((len(result['groups']),result['validation']['net']),(1,0))
                self.assertEqual(before,self.path.read_bytes())
        finally:parent.destroy()
