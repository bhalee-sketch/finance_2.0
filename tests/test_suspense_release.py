import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import time

from openpyxl import Workbook

import qt_ui as q
from suspense_data import Transaction
from suspense_engine import run
from suspense_manual import apply_manual_match, open_reassignment, prepare_match, release_matches
from suspense_store import load_settings,save_settings


def sample(account):
    rows=[]
    for row,(value,opening,party) in enumerate([(500,True,'가'),(500,False,'가'),(200,True,'나'),(200,False,'나'),(700,True,'다')],1):
        debit=opening==(account=='미수금')
        rows.append(Transaction(str(row),row,'원장',str(row),date(2026,4,row),party,party,
                                value if debit else 0,0 if debit else value,party,account_name=account))
    return {'rows':rows,'hash':'sample','sheet':'원장','account_name':account}


class ReleaseTests(unittest.TestCase):
    def test_auto_release_partial_relink_and_cancel_survive_reload(self):
        for account in ('가수금','미수금'):
            with self.subTest(account=account),tempfile.TemporaryDirectory() as directory:
                original=sample(account)
                initial=run(original)
                target=next(g for g in initial['groups'] if '1' in g.ids)
                other=next(g for g in initial['groups'] if '3' in g.ids)
                undone=release_matches(initial,initial['settings'],{target.id})
                path=Path(directory)/'approvals.json'
                save_settings(path,undone['settings'])
                again=run(original,load_settings(path))
                for review in (undone,again):
                    self.assertEqual([g.id for g in review['groups']],[other.id])
                    self.assertEqual(sum(review['validation']['residual']['1']),500)
                    self.assertTrue(review['validation']['ok'])
                updated=prepare_match(again,again['settings'],{'2':500,'5':700},'사용자','부분 정산',True)
                partial=apply_manual_match(again,updated)
                matched=next(g for g in partial['groups'] if '5' in g.ids)
                self.assertEqual(sum(partial['validation']['residual']['5']),200)
                undone=release_matches(partial,updated,{matched.id,other.id})
                for review in (undone,run(original,undone['settings'])):
                    self.assertFalse(review['groups'])
                    for row in original['rows']:
                        self.assertEqual(review['validation']['residual'][row.row_id],(row.debit,row.credit))

    def test_cancel_selected_group_from_matching_tab(self):
        from suspense_data import FIELDS
        from suspense_ui import open_suspense
        parent=q.Tk()
        try:
            with tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                path=root/'원장.xlsx'
                book=Workbook()
                sheet=book.active
                sheet.append((*FIELDS,'목'))
                for row in sample('미수금')['rows']:
                    sheet.append((row.voucher,row.day,row.department,row.counterparty,row.debit,
                                  row.credit,row.description,'미수금'))
                book.save(path);book.close()
                open_suspense(parent,lambda:root,lambda w,x,y:w.geometry(f'{x}x{y}'),lambda _:None,'미수금')
                view=next(w for w in parent.children.values() if isinstance(w,q.Toplevel))
                def button(name):
                    return next(b for b in view._q.findChildren(q.W.QPushButton) if b.text()==name)
                def wait_for(predicate):
                    deadline=time.monotonic()+12
                    while time.monotonic()<deadline:
                        q.application().processEvents()
                        if predicate():return
                        time.sleep(.01)
                    self.fail(view._work_status.get())
                with patch.object(q.filedialog,'askopenfilename',return_value=str(path)):
                    button('파일 선택').click()
                wait_for(lambda:'시트를 확인' in view._work_status.get())
                button('정산검증 실행').click()
                wait_for(lambda:'검산 완료' in view._work_status.get())
                tabs=view._q.findChild(q.W.QTabWidget)
                matching=tabs.currentWidget().findChild(q.W.QTableView)
                self.assertEqual(matching.model().rowCount(),4)
                matching.selectRow(0)
                with patch.object(q.messagebox,'askyesno',return_value=False) as confirm:
                    button('매칭 취소').click()
                    confirm.assert_called_once()
                self.assertEqual(matching.model().rowCount(),4)
                with patch.object(q.messagebox,'askyesno',return_value=True):
                    button('매칭 취소').click()
                self.assertEqual(matching.model().rowCount(),2)
                tabs.setCurrentIndex(next(i for i in range(tabs.count()) if tabs.tabText(i)=='미매칭 잔여'))
                q.application().processEvents()
                residual=tabs.currentWidget().findChild(q.W.QTableView)
                self.assertEqual(residual.model().rowCount(),3)
                settings=load_settings(root/'settings'/'receivable'/'approvals.json')
                self.assertEqual(settings['actions'][-1]['action'],'release')
        finally:
            parent.destroy()

    def test_reassignment_footer_and_tables_fit_after_resize(self):
        parent=q.Tk()
        try:
            result=run(sample('미수금'))
            dialog=open_reassignment(parent,result,result['settings'],lambda w,x,y:w.geometry(f'{x}x{y}'),lambda updated:True)
            q.application().processEvents()
            buttons={b.text():b for b in dialog._q.findChildren(q.W.QPushButton)}
            for width,height in ((1600,880),(1100,640),(800,520)):
                dialog._q.resize(width,height)
                q.application().processEvents()
                pane=dialog._q.findChild(q.W.QSplitter)
                tables=pane.findChildren(q.W.QTableView)
                self.assertEqual(len(tables),2)
                self.assertGreater(min(t.viewport().height() for t in tables),height//3)
                rects=[]
                for name in ('교체 저장','취소'):
                    button=buttons[name]
                    rect=q.C.QRect(button.mapTo(dialog._q,q.C.QPoint()),button.size())
                    self.assertTrue(dialog._q.rect().contains(rect),(width,height,rect))
                    self.assertGreater(rect.top(),pane.mapTo(dialog._q,pane.rect().bottomLeft()).y())
                    rects.append(rect)
                self.assertFalse(rects[0].intersects(rects[1]))
        finally:
            parent.destroy()
