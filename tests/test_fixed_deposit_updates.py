import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import sys,sqlite3,tempfile,time,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from openpyxl import Workbook
import qt_ui as q
from fixed_deposit_database import normalize_source,import_fixed_accounts,load_fixed_accounts,DATABASE
from deposit_accounts import load_accounts,store_accounts
from deposit_plan import read_catalog
from deposit_ui import open_deposit

class FixedUpdateTests(unittest.TestCase):
    def test_supplied_reference_parity(self):
        accounts,excluded=normalize_source(DATABASE.parent/'originals'/'원본 FIXED.xls')
        reference=read_catalog(DATABASE.parent/'originals'/'fixed-reference.xls',True)
        self.assertEqual(set(accounts),set(reference));self.assertEqual(len(accounts),75)
        for key,item in reference.items():
            for field,value in item.items():self.assertEqual(accounts[key][field],value)
        self.assertEqual(load_fixed_accounts(),accounts)
        self.assertEqual(sum(excluded.values())+len(accounts),272)

    def test_monthly_history_and_failed_update_preserves_previous(self):
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder);database=folder/'catalog.sqlite3'
            def write(value):
                file=folder/'monthly.xlsx';book=Workbook();sheet=book.active
                sheet.append(['예금종류','사용여부','계약금액','계좌번호','회계단위','예치기관','예적금명','해약일','만기일'])
                sheet.append(['정기예금','사용',value,'001-01','2112 교비비등록금','KEB하나은행','정기예금',' . . ','2027.01.01'])
                sheet.append(['보통예금','사용',100,'002','2112 교비비등록금','KEB하나은행','보통예금','',''])
                book.save(file);book.close();return file
            import_fixed_accounts(write(100),database)
            import_fixed_accounts(write(200),database)
            self.assertEqual(load_fixed_accounts(database)['00101']['principal'],200)
            self.assertEqual(load_fixed_accounts(database)['00101']['unit'],'교비비')
            with sqlite3.connect(database) as c:self.assertEqual(c.execute('select count(*) from imports').fetchone()[0],2)
            with self.assertRaises(ValueError):import_fixed_accounts(write(-1),database)
            self.assertEqual(load_fixed_accounts(database)['00101']['principal'],200)

    def test_add_replace_and_sort_account_catalogs(self):
        root=q.Tk();errors=[];root.report_callback_exception=lambda *a:errors.append(str(a))
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder=Path(folder)
                open_deposit(root,lambda:folder,lambda w,x,y:w.geometry(f'{x}x{y}'),lambda *a:None)
                window=next(w for w in root.children.values() if isinstance(w,q.Toplevel))
                def wait(predicate):
                    end=time.monotonic()+5
                    while time.monotonic()<end:
                        q.application().processEvents()
                        if errors:self.fail(str(errors))
                        if predicate():return
                        time.sleep(.01)
                    self.fail('Timed out')
                wait(lambda:not window._read_task.busy)
                # Initial delayed catalog load must also finish before uploading.
                wait(lambda:any('정기 75개' in w.text() for w in window._q.findChildren(q.W.QLabel)))
                footer=next(w for w in window._q.findChildren(q.W.QLabel)
                            if w.text()=='계좌와 금액을 입력하고 목록에 추가하세요.')
                self.assertGreaterEqual(footer.height(),footer.fontMetrics().height())
                self.assertLessEqual(footer.mapTo(window._q,footer.rect().bottomLeft()).y(),window._q.rect().bottom())
                dates={w.accessibleName():w for w in window._q.findChildren(q.W.QComboBox)
                       if w.accessibleName() in ('연도','월')}
                self.assertEqual(set(dates),{'연도','월'})
                self.assertEqual(dates['연도'].height(),dates['월'].height())
                self.assertEqual(dates['연도'].geometry().center().y(),dates['월'].geometry().center().y())
                dates['연도'].setEditText('1999')
                processing=next(w for w in window._q.findChildren(q.W.QLineEdit)
                                if w.accessibleName()=='처리예정일 (YYYY-MM-DD)')
                self.assertTrue(processing.text().startswith('1999-'))
                amount_fields={entry.accessibleName():entry for entry in window._q.findChildren(q.W.QLineEdit)
                               if entry.accessibleName() in ('세전이자','법인세','지방소득세')}
                ordered=[amount_fields[name] for name in ('세전이자','법인세','지방소득세')]+[processing]
                self.assertEqual(len({entry.y() for entry in ordered}),1)
                self.assertEqual([entry.x() for entry in ordered],sorted(entry.x() for entry in ordered))
                view=window._q.findChild(q.W.QTableView)
                for width in (1020,1720,1200):
                    window._q.resize(width,760)
                    q.application().processEvents()
                    account_boxes={w.accessibleName():w for w in window._q.findChildren(q.W.QComboBox)}
                    main=account_boxes['출금할 정기예금 계좌']
                    interest=account_boxes['이자 이체 계좌']
                    self.assertLess(processing.width(),amount_fields['법인세'].width())
                    self.assertLess(amount_fields['법인세'].width(),amount_fields['세전이자'].width())
                    self.assertLess(amount_fields['세전이자'].width(),interest.width())
                    self.assertLess(interest.width(),main.width())
                    self.assertLessEqual(main.width(),420)
                    self.assertLess(view.columnWidth(0),view.viewport().width()*.3)
                self.assertEqual(view.model().columnCount(),7)
                self.assertEqual(view.model().headerData(0,q.C.Qt.Orientation.Horizontal),'계좌명')
                table=view.model().sourceModel().owner
                self.assertEqual(table.column('principal','anchor'),'e')
                self.assertEqual(table.column('net','anchor'),'e')
                for entry in window._q.findChildren(q.W.QLineEdit):
                    if entry.accessibleName() in ('세전이자','법인세','지방소득세'):
                        self.assertTrue(entry.alignment() & q.C.Qt.AlignmentFlag.AlignRight)
                buttons={w.text():w for w in window._q.findChildren(q.W.QPushButton)}
                self.assertNotIn('계좌 새로고침',buttons)
                self.assertEqual(sum('계획표 생성' in name for name in buttons),1)
                self.assertIs(buttons['계좌 추가'].parentWidget(),buttons['계획표 생성'].parentWidget())
                self.assertLess(buttons['계좌 추가'].x(),buttons['계획표 생성'].x())

                self.assertLess(buttons['이자이체계좌 설정'].x(),buttons['계좌 추가'].x())

                def account_dialog(regular=False,interest=False):
                    title='이자이체계좌 설정' if interest else '계좌 추가'
                    buttons[title].click()
                    dialog=next(w for w in window.winfo_children() if isinstance(w,q.Toplevel) and w.title()==title)
                    if regular:
                        box=next(w for w in dialog._q.findChildren(q.W.QComboBox) if w.accessibleName()=='계좌 종류')
                        box.setCurrentIndex(1);box.activated.emit(1)
                    return dialog

                def add_account(number,regular=False,interest=False):
                    dialog=account_dialog(regular,interest)
                    values={'계좌번호':number,'은행명':'테스트은행','계좌명':'신규계좌','회계단위':'교비','원금':'10,000'}
                    for entry in dialog._q.findChildren(q.W.QLineEdit):
                        entry.setText(values[entry.accessibleName()])
                    next(w for w in dialog._q.findChildren(q.W.QPushButton) if w.text()=='추가').click()
                    wait(lambda:not window._read_task.busy)

                def upload_accounts(source,regular=False):
                    dialog=account_dialog(regular)
                    with patch.object(q.filedialog,'askopenfilename',return_value=str(source)), \
                         patch.object(q.messagebox,'askyesno',return_value=True):
                        next(w for w in dialog._q.findChildren(q.W.QPushButton) if w.text()=='Excel 업로드로 목록 교체').click()
                    wait(lambda:not window._read_task.busy)

                def choices(name):
                    box=next(w for w in window._q.findChildren(q.W.QComboBox) if w.accessibleName()==name)
                    return [box.itemText(i) for i in range(box.count())]

                local=folder/'settings'/'deposit plan'
                add_account('000-01')
                self.assertEqual(load_fixed_accounts(local/'fixed_accounts.sqlite3')['00001']['principal'],10000)
                self.assertTrue(choices('출금할 정기예금 계좌')[0].startswith('000-01'))
                add_account('000-02',regular=True)
                self.assertIn('00002',load_accounts(local/'regular_accounts.sqlite3'))
                self.assertTrue(choices('원금 이체 계좌')[0].startswith('000-02'))
                self.assertEqual(choices('이자 이체 계좌'),[])
                add_account('000-03',interest=True)
                self.assertEqual(list(load_accounts(local/'interest_accounts.sqlite3')),['00003'])
                self.assertTrue(choices('이자 이체 계좌')[0].startswith('000-03'))
                interest_combo=next(w for w in window._q.findChildren(q.W.QComboBox) if w.accessibleName()=='이자 이체 계좌')
                self.assertFalse(interest_combo.isEnabled())
                check=next(w for w in window._q.findChildren(q.W.QCheckBox) if w.text()=='이자 별도 이체')
                check.click()
                self.assertTrue(interest_combo.isEnabled())

                upload_accounts(DATABASE.parent/'originals'/'원본 FIXED.xls')
                self.assertEqual(window._latest_fixed_import['accounts'],75)
                self.assertNotIn('00001',load_fixed_accounts(local/'fixed_accounts.sqlite3'))
                source=folder/'transfer.xlsx'
                book=Workbook();sheet=book.active
                sheet.append(['계좌번호','은행명','계좌명'])
                sheet.append(['005-01','테스트은행','대체 계좌'])
                book.save(source);book.close()
                upload_accounts(source,regular=True)
                self.assertEqual(list(load_accounts(local/'regular_accounts.sqlite3')),['00501'])
                self.assertEqual(len(choices('원금 이체 계좌')),1)
                self.assertTrue(choices('이자 이체 계좌')[0].startswith('000-03'))
        finally:root.destroy()

    def test_interest_account_search_after_add_and_reopen(self):
        from PySide6.QtTest import QTest
        from deposit_search import resolve_catalog
        root=q.Tk()
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder=Path(folder)
                def wait(predicate):
                    end=time.monotonic()+5
                    while not predicate() and time.monotonic()<end:
                        QTest.qWait(10)
                    self.assertTrue(predicate())

                def open_form():
                    open_deposit(root,lambda:folder,lambda w,x,y:w.geometry(f'{x}x{y}'),lambda *_:None)
                    window=next(w for w in root.winfo_children() if isinstance(w,q.Toplevel))
                    wait(lambda:any('정기 75개' in w.text() for w in window._q.findChildren(q.W.QLabel)))
                    combo=next(b for b in window._q.findChildren(q.W.QComboBox) if b.accessibleName()=='이자 이체 계좌')
                    check=next(w for w in window._q.findChildren(q.W.QCheckBox) if w.text()=='이자 별도 이체')
                    return window,combo,check

                def add(number,name):
                    next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='이자이체계좌 설정').click()
                    dialog=next(d for d in window.winfo_children() if isinstance(d,q.Toplevel) and d.title()=='이자이체계좌 설정')
                    fields={'계좌번호':number,'은행명':'테스트은행','계좌명':name}
                    for editor in dialog._q.findChildren(q.W.QLineEdit):
                        if editor.accessibleName() in fields:editor.setText(fields[editor.accessibleName()])
                    next(b for b in dialog._q.findChildren(q.W.QPushButton) if b.text()=='추가').click()
                    wait(lambda:not window._read_task.busy)

                window,combo,check=open_form()
                add('102-12-3456','신규 이자')
                self.assertFalse(check.isChecked())
                check.click()
                edit=combo.lineEdit()
                self.assertTrue(edit.isEnabled())
                edit.setFocus()
                QTest.keyClicks(edit,'102123456')
                self.assertEqual(edit.text(),'102123456')
                QTest.keyClick(edit,q.C.Qt.Key.Key_Return)
                self.assertEqual(combo.currentText(),'102-12-3456 · 테스트은행 · 신규 이자')
                add('101-23-03456','별도 이자')
                self.assertEqual(combo.currentText(),'102-12-3456 · 테스트은행 · 신규 이자')
                catalog=load_accounts(folder/'settings'/'deposit plan'/'interest_accounts.sqlite3')
                with self.assertRaisesRegex(ValueError,'2개 계좌'):
                    resolve_catalog(catalog,{},'3456')
                for attempt in range(2):
                    if attempt:
                        window.destroy()
                        window,combo,check=open_form()
                        check.click()
                    edit=combo.lineEdit()
                    edit.setFocus()
                    edit.selectAll()
                    QTest.keyClicks(edit,'3456')
                    popup=edit.completer().popup()
                    wait(popup.isVisible)
                    model=popup.model()
                    self.assertEqual(model.rowCount(),2)
                    index=model.index(1,0)
                    self.assertEqual(index.data(),'102-12-3456 · 테스트은행 · 신규 이자')
                    QTest.mouseClick(popup.viewport(),q.C.Qt.MouseButton.LeftButton,
                                     pos=popup.visualRect(index).center())
                    self.assertEqual(combo.currentText(),'102-12-3456 · 테스트은행 · 신규 이자')
                    edit.selectAll()
                    event=q.G.QInputMethodEvent()
                    event.setCommitString('별도이자')
                    q.application().sendEvent(edit,event)
                    wait(popup.isVisible)
                    self.assertEqual(model.rowCount(),1)
                    self.assertTrue(model.index(0,0).data().startswith('101-23-03456'))
                    QTest.keyClick(edit,q.C.Qt.Key.Key_Return)
                    self.assertEqual(combo.currentText(),'101-23-03456 · 테스트은행 · 별도 이자')
        finally:root.destroy()

    def test_interest_digits_from_checkbox_dropdown_and_selected_account(self):
        from PySide6.QtTest import QTest
        root=q.Tk()
        app=q.application()
        Qt=q.C.Qt
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder=Path(folder)
                database=folder/'settings'/'deposit plan'/'interest_accounts.sqlite3'
                store_accounts(database,{n:{'account':n,'bank':'은행','name':'테스트'}
                                         for n in ('1012303456','102123456')},'테스트')
                open_deposit(root,lambda:folder,lambda w,x,y:w.geometry('1020x650'),lambda *_:None)
                window=next(w for w in root.winfo_children() if isinstance(w,q.Toplevel))
                combo=next(w for w in window._q.findChildren(q.W.QComboBox) if w.accessibleName()=='이자 이체 계좌')
                check=next(w for w in window._q.findChildren(q.W.QCheckBox) if w.text()=='이자 별도 이체')
                end=time.monotonic()+5
                while combo.count()!=2 and time.monotonic()<end:QTest.qWait(10)
                self.assertEqual(combo.count(),2)
                window._q.activateWindow()
                QTest.qWait(30)
                # Send keys through the window so a lost focus cannot be hidden
                # by delivering test events directly to the editor.
                def type_digits(digits,keypad=False):
                    modifier=Qt.KeyboardModifier.KeypadModifier if keypad else Qt.KeyboardModifier.NoModifier
                    for digit in digits:
                        self.assertIsNotNone(app.focusWindow())
                        QTest.keyClick(app.focusWindow(),Qt.Key(ord(digit)),modifier)
                    self.assertEqual(combo.currentText(),digits)

                QTest.mouseClick(check,Qt.MouseButton.LeftButton,pos=q.C.QPoint(8,check.height()//2))
                type_digits('03456')
                QTest.keyClick(app.focusWindow(),Qt.Key.Key_Return)
                self.assertTrue(combo.currentText().startswith('1012303456 ·'))
                QTest.mouseClick(combo,Qt.MouseButton.LeftButton,pos=q.C.QPoint(combo.width()-10,combo.height()//2))
                popup=combo.lineEdit().completer().popup()
                self.assertTrue(popup.isVisible())
                type_digits('23456',keypad=True)
                self.assertEqual(popup.model().rowCount(),1)
                QTest.keyClick(app.focusWindow(),Qt.Key.Key_Enter,Qt.KeyboardModifier.KeypadModifier)
                self.assertTrue(combo.currentText().startswith('102123456 ·'))
                QTest.mouseClick(combo.lineEdit(),Qt.MouseButton.LeftButton)
                type_digits('3456')
                self.assertEqual(popup.model().rowCount(),2)
                QTest.keyClick(app.focusWindow(),Qt.Key.Key_Return)
                self.assertEqual(combo.currentText(),'3456')
        finally:root.destroy()

    def test_draft_reopens_in_last_worked_month_and_persists_deletion(self):
        root=q.Tk()
        try:
            with tempfile.TemporaryDirectory() as folder:
                database=Path(folder)/'settings'/'deposit plan'/'interest_accounts.sqlite3'
                store_accounts(database,{'00009':{'account':'000-09','bank':'테스트은행','name':'이자 계좌'}},'테스트')
                def open_window():
                    open_deposit(root,lambda:Path(folder),lambda w,x,y:w.geometry(f'{x}x{y}'),lambda *a:None)
                    window=next(w for w in root.winfo_children() if isinstance(w,q.Toplevel))
                    end=time.monotonic()+5
                    while time.monotonic()<end:
                        q.application().processEvents()
                        if any('정기 75개' in w.text() for w in window._q.findChildren(q.W.QLabel)):break
                        time.sleep(.01)
                    else:self.fail('Catalog load timed out')
                    combo={w.accessibleName():w for w in window._q.findChildren(q.W.QComboBox)}
                    table=window._q.findChild(q.W.QTableView).model().sourceModel().owner
                    buttons={w.text().strip():w for w in window._q.findChildren(q.W.QPushButton)}
                    return window,combo,table,buttons

                window,combo,table,buttons=open_window()
                combo['연도'].setEditText('2026');combo['월'].setCurrentText('12')
                for name in ('출금할 정기예금 계좌','원금 이체 계좌'):
                    combo[name].setEditText(combo[name].itemText(0))
                scheduled_date='2026-12-14'
                for edit in window._q.findChildren(q.W.QLineEdit):
                    if edit.accessibleName()=='처리예정일 (YYYY-MM-DD)':
                        edit.setText(scheduled_date)
                    elif edit.accessibleName() in ('세전이자','법인세','지방소득세'):
                        edit.setText('1000' if edit.accessibleName()=='세전이자' else '0')
                        self.assertEqual(edit.text(),'1,000' if edit.accessibleName()=='세전이자' else '0')
                buttons['목록에 추가'].click()
                self.assertEqual(len(table.get_children()),1)
                self.assertEqual(table.selection(),())
                self.assertFalse(combo['출금할 정기예금 계좌'].currentText())
                self.assertFalse(combo['원금 이체 계좌'].currentText())
                self.assertFalse(buttons['선택 행 삭제'].isEnabled())
                window.destroy()

                window,combo,table,buttons=open_window()
                self.assertEqual(combo['월'].currentText(),'12')
                self.assertEqual(table.cget('columns'),('name','account','principal','net','destination','interest_destination','date'))
                values=table.item('1','values')
                self.assertEqual(values[0],combo['출금할 정기예금 계좌'].itemText(0).split(' · ',2)[2])
                self.assertEqual(values[3],'1,000')
                self.assertEqual(values[4:6],[combo['원금 이체 계좌'].itemText(0).split(' · ',1)[0]]*2)
                self.assertEqual(values[6],scheduled_date)
                # A selected row enters edit mode. Starting a new entry must
                # leave the stored row intact and remove the selection entirely.
                save=buttons['목록에 추가']
                table.selection_set('1')
                self.assertEqual(save.text(),'변경사항 저장')
                self.assertTrue(buttons['선택 행 삭제'].isEnabled())
                fields={w.accessibleName():w for w in window._q.findChildren(q.W.QLineEdit)}
                fields['세전이자'].setText('2200')
                buttons['새로 입력'].click()
                self.assertFalse(fields['세전이자'].text())
                self.assertEqual(table.selection(),())
                self.assertFalse(table._q.currentIndex().isValid())
                self.assertEqual(save.text(),'목록에 추가')
                self.assertEqual(table.item('1','values')[3],'1,000')
                q.application().processEvents()
                self.assertLess(save.mapTo(window._q,save.rect().bottomLeft()).y(),
                                table._q.mapTo(window._q,table._q.rect().topLeft()).y())
                for name in ('출금할 정기예금 계좌','원금 이체 계좌'):
                    combo[name].setEditText(combo[name].itemText(1))
                for name in ('세전이자','법인세','지방소득세'):fields[name].setText('0')
                save.click()
                self.assertEqual(len(table.get_children()),2)
                table.selection_set('2')
                with patch.object(q.messagebox,'askyesno',return_value=False):
                    buttons['선택 행 삭제'].click()
                self.assertEqual(table.selection(),('2',))
                with patch.object(q.messagebox,'askyesno',return_value=True):
                    buttons['선택 행 삭제'].click()
                self.assertEqual(table.get_children(),('1',))
                self.assertEqual(save.text(),'목록에 추가')
                table.selection_set('1')
                check=next(w for w in window._q.findChildren(q.W.QCheckBox) if w.text()=='이자 별도 이체')
                check.setChecked(True)
                combo['이자 이체 계좌'].setEditText(combo['이자 이체 계좌'].itemText(0))
                self.assertEqual(save.text(),'변경사항 저장')
                save.click()
                self.assertEqual(table.item('1','values')[5],'000-09')
                self.assertEqual(save.text(),'목록에 추가')
                self.assertFalse(check.isChecked())
                self.assertFalse(combo['이자 이체 계좌'].currentText())
                combo['월'].setCurrentText('11')
                self.assertEqual(table.get_children(),())
                combo['월'].setCurrentText('12')
                table.selection_set('1')
                self.assertTrue(check.isChecked())
                self.assertTrue(combo['이자 이체 계좌'].currentText().startswith('000-09'))
                self.assertEqual([name for name in buttons if '삭제' in name],['선택 행 삭제'])
                with patch.object(q.messagebox,'askyesno',return_value=True) as confirm:
                    buttons['선택 행 삭제'].click()
                self.assertIn(values[1],confirm.call_args.args[1])
                self.assertFalse(buttons['선택 행 삭제'].isEnabled())
                self.assertEqual(table.get_children(),())
                window.destroy()

                window,combo,table,_=open_window()
                self.assertEqual(combo['월'].currentText(),'12')
                self.assertEqual(table.get_children(),())
                window.destroy()
        finally:root.destroy()

if __name__=='__main__':unittest.main()
