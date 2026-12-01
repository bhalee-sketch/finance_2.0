import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook,load_workbook
import qt_ui as q
from finance_data import merge_prepaid_tax
from finance_ui import open_merge,open_prepaid_tax_merge


def source(path):
    book=Workbook()
    tab=book.active
    tab.append(list('ABCDEFGHIJKL'))
    tab.append(['제외',datetime(2026,11,30),'제외','정기예금','하나은행','001-02-00003','제외',0.14,100000,14000,1400,'이자수입'])
    tab.append([])
    tab.append([None,'2026-12-01',None,'보통예금',None,None,None,0,0,0,0,None])
    book.create_sheet('추가 시트').append(['무시'])
    book.save(path);book.close()


class MergeTests(unittest.TestCase):
    def test_mapping_types_order_and_file_level_exclusion(self):
        with TemporaryDirectory() as folder:
            folder=Path(folder)
            files=[folder/'비등록금회계.xlsx',folder/'등록금회계.xlsx']
            for path in files:source(path)
            bad=folder/'열 부족.xlsx'
            book=Workbook();book.active.append(['열 부족']);book.active.append([1]);book.save(bad);book.close()
            dest=folder/'결과.xlsx'
            before=[p.read_bytes() for p in files]
            path,count,skipped=merge_prepaid_tax([files[0],bad,files[1]],dest)
            self.assertEqual(path,dest);self.assertEqual(count,4)
            self.assertIn(bad.name,skipped[0])
            book=load_workbook(path)
            try:
                self.assertEqual(book.sheetnames,['선급법인세_통합'])
                rows=list(book.active.values)
                self.assertEqual(rows[0],('회계단위','연월일','예적금명','예치기관','사업자번호','세율','과세표준(수입이자)','선급법인세','법인지방소득세','수입계정'))
                self.assertEqual(rows[1],(files[0].stem,datetime(2026,11,30),'정기예금','하나은행','001-02-00003',0.14,100000,14000,1400,'이자수입'))
                self.assertEqual(rows[2][-4:],(0,0,0,None));self.assertEqual(rows[3][0],files[1].stem)
                self.assertEqual(book.active.freeze_panes,'A2')
            finally:book.close()
            with self.assertRaisesRegex(ValueError,'데이터'):merge_prepaid_tax([bad],folder/'실패.xlsx')
            self.assertFalse((folder/'실패.xlsx').exists())
            self.assertEqual(before,[p.read_bytes() for p in files])

    def test_native_file_drop_and_picker_can_be_combined(self):
        with TemporaryDirectory() as folder:
            folder=Path(folder)
            files=[folder/'교비 전체.xlsx',folder/'별도 회계.xlsx']
            for path in files:source(path)
            root=q.Tk()
            try:
                for create in (open_merge,open_prepaid_tax_merge):
                    opened=[];errors=[]
                    view=create(root,lambda:folder,lambda w,x,y:w.geometry('900x600'),opened.append)
                    q.application().processEvents()
                    surface=view._q.findChild(q.W.QTableView).viewport()
                    mime=q.C.QMimeData()
                    mime.setUrls([q.C.QUrl.fromLocalFile(str(p)) for p in files])
                    action=q.C.Qt.DropAction.CopyAction
                    buttons=q.C.Qt.MouseButton.LeftButton;keys=q.C.Qt.KeyboardModifier.NoModifier
                    point=surface.rect().center()
                    enter=q.G.QDragEnterEvent(point,action,mime,buttons,keys)
                    q.application().sendEvent(surface,enter)
                    drop=q.G.QDropEvent(q.C.QPointF(point),action,mime,buttons,keys)
                    q.application().sendEvent(surface,drop)
                    self.assertEqual(surface.parent().model().rowCount(),2,create.__name__)
                    def click(label):
                        next(b for b in view._q.findChildren(q.W.QPushButton) if b.text()==label).click()
                    with patch.object(q.filedialog,'askopenfilenames',return_value=[str(files[1])]):
                        click('파일 추가')
                    self.assertEqual(surface.parent().model().rowCount(),2)
                    target=folder/(create.__name__+'.xlsx')
                    with patch('finance_ui.target_file',return_value=target),patch.object(q.messagebox,'showerror',side_effect=lambda *a,**kw:errors.append(a)):
                        click('통합 · 저장')
                        end=time.monotonic()+10
                        while not errors and not opened and time.monotonic()<end:
                            q.application().processEvents();time.sleep(.01)
                    self.assertFalse(errors,errors);self.assertEqual(opened,[target])
                    book=load_workbook(target)
                    self.assertEqual(len(book.sheetnames),2 if create is open_merge else 1)
                    book.close();view.destroy()
            finally:root.destroy()
