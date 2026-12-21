"""Windows/macOS 데스크톱 메뉴 프로그램."""
from pathlib import Path
from datetime import date
import os
import sys
import subprocess
import threading
import queue
import qt_ui as tk
from qt_ui import ttk, filedialog, messagebox
from ui_theme import apply_theme, dark_titlebar
from launcher import Launcher

def open_result_file(path):
    path = str(Path(path).resolve(strict=True))
    if sys.platform == 'win32':
        os.startfile(path)
    else:
        command = 'open' if sys.platform == 'darwin' else 'xdg-open'
        subprocess.run([command, path], check=True, capture_output=True, timeout=15)


from result_paths import desktop_dir as desktop

def center_window(window, width, height):
    window.update_idletasks()
    x = max(0, (window.winfo_screenwidth() - width) // 2)
    y = max(0, (window.winfo_screenheight() - height) // 2)
    window.geometry(f'{width}x{height}+{x}+{y}')


def open_account(parent):
    from account_ui import open_account_view
    return open_account_view(parent,center_window,open_result_file)


def main():
    root=tk.Tk()
    from app_icon import apply_app_icon
    apply_app_icon(root)
    from app_version import application_title
    root.title(application_title()); apply_theme(root)
    def open_tax():
        from verifier import PERIODS, run, year_folder, create_year_folders
        window=tk.Toplevel(root); window.title('세금계산서 검증'); center_window(window,1120,760); dark_titlebar(window)
        frame=ttk.Frame(window,padding=24); frame.pack(fill='both',expand=True)
        path=tk.StringVar(value=str(desktop()/'settings'/'taxinvoice'))
        mode=tk.StringVar(value='월 단위 검증');choice=tk.StringVar(value='1월')
        heading=ttk.Frame(frame);heading.pack(fill='x',pady=(0,8))
        ttk.Label(heading,text='세금계산서 검증',style='Section.TLabel').pack(side='left',padx=(0,12))
        preview=tk.StringVar()
        path_note=ttk.Label(heading,textvariable=preview,style='Muted.TLabel',font=('맑은 고딕',9))
        path_note._q.setMaximumWidth(600);path_note.pack(side='left',fill='x',expand=True)
        def choose_path():
            selected=filedialog.askdirectory(parent=window,title='세금계산서 자료 경로')
            if selected:path.set(selected)
        ttk.Button(heading,text='경로 변경',command=choose_path).pack(side='right')
        def open_month_folder():
            if mode.get()!='월 단위 검증':
                messagebox.showinfo('월 폴더 열기','월 단위 검증에서 월을 선택하세요.',parent=window);return
            try:
                folder=year_folder(path.get(),year.get())/choice.get()
                folder.mkdir(parents=True,exist_ok=True);open_result_file(folder)
            except (ValueError,OSError) as e:messagebox.showerror('월 폴더 열기',str(e),parent=window)
        folder_actions=ttk.Frame(frame)
        def reset_month_files():
            if busy:
                messagebox.showinfo('초기화','검증이 끝난 후 초기화하세요.',parent=window);return
            if mode.get()!='월 단위 검증':
                messagebox.showinfo('초기화','월 단위 검증에서 초기화할 월을 선택하세요.',parent=window);return
            from tax_reset import reset_candidates,recycle_inputs
            try:
                if choice.get() not in [f'{m}월' for m in range(1,13)]:raise ValueError('올바른 월을 선택하세요.')
                folder=year_folder(path.get(),year.get())/choice.get()
                files=reset_candidates(folder)
                if not files:
                    messagebox.showinfo('초기화','선택한 월에 초기화할 홈택스·학사 파일이 없습니다.',parent=window);return
                names='\n'.join(p.name for p in files)
                if not messagebox.askyesno('검증 자료 초기화',f'{folder}\n\n다음 {len(files)}개 파일을 휴지통으로 이동할까요?\n{names}\n\n검증 결과·다른 자료·하위 폴더는 유지합니다.',parent=window):return
                moved,failed=recycle_inputs(folder,files)
                status.set(f'{year.get()}년 {choice.get()} 초기화: {len(moved)}개 파일을 휴지통으로 이동했습니다.')
                if failed:messagebox.showwarning('일부 파일 초기화 실패',f'{len(moved)}개 이동 완료\n'+'\n'.join(failed),parent=window)
                else:messagebox.showinfo('초기화 완료',f'{len(moved)}개 파일을 휴지통으로 이동했습니다.\n자료를 다시 내려받아 검증하세요.',parent=window)
            except (ValueError,OSError,ImportError) as exc:messagebox.showerror('초기화 실패',str(exc),parent=window)
        ttk.Button(folder_actions,text='초기화',command=reset_month_files).pack(side='right',padx=(6,0))
        ttk.Button(folder_actions,text='폴더 열기',command=open_month_folder).pack(side='right')
        year=tk.StringVar(value=str(date.today().year))
        year_row=ttk.Frame(frame); year_row.pack(fill='x',pady=12)
        ttk.Label(year_row,text='검증 연도').pack(side='left',padx=(0,10))
        year_box=ttk.Combobox(year_row,textvariable=year,values=[str(y) for y in range(date.today().year+2,1999,-1)],state='readonly',width=7)
        year_box.pack(side='left');year_box._q.setAccessibleName('검증 연도')
        def create_folders():
            try:
                folder=create_year_folders(path.get(),year.get())
                messagebox.showinfo('연도 폴더 준비 완료',f'{folder}\n1월~12월 폴더가 준비되었습니다. 기존 파일은 유지됩니다.',parent=window)
            except (ValueError,OSError) as e:
                messagebox.showerror('폴더 생성 실패',str(e),parent=window)
        offset_folder = None

        def open_offset():
            nonlocal offset_folder
            if busy or export_task.busy:
                return
            base = Path(path.get()) / year.get()
            initial = next((p for p in (offset_folder, base / choice.get(), base, base.parent)
                            if p is not None and p.is_dir()), desktop())
            source = filedialog.askopenfilename(
                parent=window, initialdir=str(initial), title='미처리 상계 · 원본 Excel 선택',
                filetypes=[('Excel', '*.xls *.xlsx *.xlsm')])
            if not source:
                return
            offset_folder = Path(source).parent
            clear_result('미처리 상계 중…')
            offset_button.configure(text='상계 중…')

            def work():
                from tax_invoice_offset import prepare_offset
                return prepare_offset(source)

            def done(report):
                nonlocal offset_report
                offset_button.configure(text='미처리 상계')
                results.set_results(list(report.sheets.values()), offset=True)
                offset_report = report
                excel_button.configure(state='normal')
                remaining = len(report.sheets['미처리결과']['rows'])
                excluded = len(report.sheets['상계제외']['rows'])
                status.set(f'상계 완료 · 미처리 잔여 {remaining:,}건 · 상계 제외 {excluded:,}건 · {Path(source).name}')

            def failed(error):
                offset_button.configure(text='미처리 상계')
                results.note.set('상계할 원본 파일을 다시 선택하세요.')
                status.set(f'미처리 상계 중단 · {error}')

            if export_task.run(work, done, failed, show_dialog=False):
                status.set(f'미처리 상계 중… · {Path(source).name}')
        def open_download():
            from hometax_ui import open_hometax
            selected_month=int(choice.get()[:-1]) if mode.get()=='월 단위 검증' else PERIODS[choice.get()][0]
            open_hometax(window,path.get(),year.get(),selected_month,center_window,open_result_file)
        button=ttk.Button(folder_actions,text='검증 실행',command=lambda:execute(),style='Primary.TButton',padding=(10,5))
        button.pack(side='right',padx=(8,0))
        offset_button=ttk.Button(folder_actions,text='미처리 상계',command=open_offset)
        offset_button._q.setToolTip('원본 Excel 파일을 선택하면 바로 상계하고 결과를 엽니다.')
        offset_button.pack(side='right',padx=(8,0))
        ttk.Button(folder_actions,text='연도 폴더 만들기',command=create_folders).pack(side='right')
        def export_school():
            from school_export_ui import open_school_export
            if mode.get()!='월 단위 검증':
                messagebox.showinfo('학사 자료 저장','월 단위 검증에서 저장할 월을 선택하세요.',parent=window)
                return
            selected_month=int(choice.get()[:-1])
            open_school_export(window,path.get(),year.get(),selected_month,center_window)

        def update_preview(*_):
            nonlocal offset_folder
            offset_folder = None
            try:
                preview.set(str(year_folder(path.get(),year.get())/choice.get()))
                path_note._q.setToolTip(preview.get())
            except ValueError: preview.set('올바른 연도와 기본 폴더를 입력하세요.')
        year.trace_add('write',update_preview); path.trace_add('write',update_preview);choice.trace_add('write',update_preview)
        update_preview()

        ttk.Label(year_row,text='검증').pack(side='left',padx=(12,4))
        modes=ttk.Combobox(year_row,textvariable=mode,values=['월 단위 검증','신고기간 검증'],state='readonly',width=12); modes.pack(side='left')
        modes._q.setAccessibleName('검증 구분')
        ttk.Label(year_row,text='월·기간').pack(side='left',padx=(10,4))
        select=ttk.Combobox(year_row,textvariable=choice,values=[f'{m}월' for m in range(1,13)],state='readonly',width=8); select.pack(side='left')
        select._q.setAccessibleName('검증 월·기간')
        def change(_):
            values=[f'{m}월' for m in range(1,13)] if mode.get()=='월 단위 검증' else list(PERIODS)
            select.configure(values=values); choice.set(values[0])
        modes.bind('<<ComboboxSelected>>',change)
        ttk.Button(year_row,text='학사 자료 저장',command=export_school).pack(side='left',padx=(24,6))
        ttk.Button(year_row,text='홈택스 자료 내려받기',command=open_download).pack(side='left')
        # Use one native row layout so labels and dropdowns share a vertical center.
        from shiboken6 import delete as delete_qt_object
        old_layout=year_row._q.layout();row_widgets=[]
        while old_layout.count():
            item=old_layout.takeAt(0)
            if item.widget() is not None:row_widgets.append(item.widget())
        delete_qt_object(old_layout)
        aligned_row=tk.W.QHBoxLayout(year_row._q);aligned_row.setContentsMargins(0,0,0,0);aligned_row.setSpacing(8)
        for widget in row_widgets:
            if isinstance(widget,tk.W.QPushButton) and widget.text()=='학사 자료 저장':aligned_row.addSpacing(16)
            aligned_row.addWidget(widget,0,tk.C.Qt.AlignmentFlag.AlignVCenter)
        aligned_row.addStretch()
        folder_actions.pack(fill='x',pady=(0,8))
        verified_workbook=None;offset_report=None;excel_path=None

        def clear_result(message):
            nonlocal verified_workbook, offset_report, excel_path
            if verified_workbook is not None:
                verified_workbook.close()
            verified_workbook = offset_report = excel_path = None
            excel_button.configure(state='disabled')
            folder_link._q.hide()
            results.clear(message)

        def open_excel():
            snapshot = offset_report if offset_report is not None else verified_workbook
            if snapshot is None or busy or export_task.busy:return
            from result_paths import result_path
            feature = '세금계산서 미처리 상계' if offset_report is not None else '세금계산서 검증'
            def work():
                if excel_path is not None and excel_path.is_file():
                    return excel_path
                target = result_path(feature)
                snapshot.save(target)
                return target
            def done(path):
                nonlocal excel_path
                excel_path=path;status.set(f'저장 완료 · {path}')
                folder_link._q.setToolTip(str(path.parent))
                folder_link._q.show()
                try:open_result_file(path)
                except (OSError,subprocess.SubprocessError) as exc:messagebox.showerror('Excel 열기',str(exc),parent=window)
            def failed(error):
                status.set(f'Excel 저장 실패 · {error}')
                messagebox.showerror('Excel 저장',str(error),parent=window)
            export_task.run(work,done,failed)

        def open_saved_folder(_link):
            if excel_path is not None and not busy and not export_task.busy:
                try:open_result_file(excel_path.parent)
                except (OSError,subprocess.SubprocessError) as exc:status.set(f'저장 폴더 열기 실패 · {exc}')
        excel_button=ttk.Button(folder_actions,text='엑셀로 열기',command=open_excel,state='disabled')
        excel_button.pack(side='right',before=button,padx=(8,0))
        instructions = ttk.Frame(frame)
        instructions.pack(fill='x',pady=(6,8))
        folder_link = ttk.Label(instructions, text='<a href="folder">저장 폴더</a>')
        folder_link._q.setTextInteractionFlags(tk.C.Qt.TextInteractionFlag.TextBrowserInteraction)
        folder_link._q.linkActivated.connect(open_saved_folder)
        folder_link.pack(side='left',padx=(0,12))
        folder_link._q.hide()
        ttk.Label(instructions,text='월별 홈택스·학사 자료 각 4종을 준비하고, 학사 조회 기간을 선택 월과 맞춰 주세요.',wraplength=1000).pack(fill='x',expand=True)
        status=tk.StringVar(value='검증 결과는 화면에 표시합니다. 엑셀로 열기를 누르면 저장 후 엽니다.')
        window._work_status=status
        ttk.Label(frame,textvariable=status,wraplength=1000,style='Muted.TLabel').pack(side='bottom',fill='x',pady=6)
        from tax_result_view import TaxResultView,read_issue_sheets
        results=TaxResultView(frame)
        window._tax_results=results
        from background_read import BackgroundRead
        export_task=BackgroundRead(window,status,manage_close=False)
        messages=queue.Queue(); busy=False
        from loading_ui import watch_loading
        watch_loading(window,status,lambda:busy)
        def close():
            if not busy and not export_task.busy:
                if verified_workbook is not None:verified_workbook.close()
                window.destroy()
        window.protocol('WM_DELETE_WINDOW',close)
        def poll():
            nonlocal busy,verified_workbook
            try: success, result=messages.get_nowait()
            except queue.Empty: window.after(100,poll); return
            busy=False; button.configure(state='normal'); offset_button.configure(state='normal'); status.set('검증 완료' if success else '자료 확인 필요')
            if success:
                workbook,issue_sheets=result
                verified_workbook=workbook
                excel_button.configure(state='normal')
                results.set_results(issue_sheets)
                status.set(f'검증 완료 · 차이 {sum(len(sheet["rows"]) for sheet in issue_sheets):,}건 · Excel 저장은 엑셀로 열기를 누르세요.')
            else:
                results.note.set('검증 자료를 확인한 후 다시 실행하세요.')
                messagebox.showerror('검증 중단',result,parent=window)
        def execute():
            nonlocal busy
            if busy or export_task.busy:return
            months=(int(choice.get()[:-1]),) if mode.get()=='월 단위 검증' else PERIODS[choice.get()]
            try: folder=year_folder(path.get(),year.get())
            except ValueError as e:
                messagebox.showerror('연도 설정 확인',str(e),parent=window)
                return
            label=f'{year.get().strip()}_{choice.get()}'
            clear_result('검증 중…')
            busy=True; button.configure(state='disabled'); offset_button.configure(state='disabled'); status.set('엑셀 자료를 검증하고 있습니다…')
            def work():
                try:
                    result=run(folder,months,label,save=False)
                    messages.put((True,(result,read_issue_sheets(result))))
                except Exception as e: messages.put((False,str(e)))
            threading.Thread(target=work,daemon=True).start(); window.after(100,poll)

    def rental_view():
        from rental_ui import open_rentals
        open_rentals(root,desktop,center_window,open_result_file)
    def suspense_view(account_name="가수금"):
        from suspense_ui import open_suspense
        open_suspense(root,desktop,center_window,open_result_file,account_name)

    def deposit_view():
        from deposit_ui import open_deposit
        open_deposit(root,desktop,center_window,open_result_file)

    def loans_view():
        from loan_ui import open_loans
        open_loans(root,center_window,open_result_file,launcher.workspace.dashboard.refresh_loans)

    def transfer_view():
        from transfer_ui import open_transfer
        open_transfer(root,desktop,center_window,open_result_file)

    def macro_view(kind):
        from macro_ui import open_macro
        open_macro(root,desktop,center_window,open_result_file,kind)

    def statement_view():
        from statement_ui import open_statement_view
        open_statement_view(root,desktop,center_window,open_result_file)

    def statement_verify_view(include_appendices=False):
        from statement_ui import open_statement_verify
        open_statement_verify(root,desktop,center_window,open_result_file,include_appendices)

    def analysis_view():
        from finance_ui import open_analysis
        open_analysis(root,desktop,center_window,open_result_file)

    def ledger_view():
        from finance_ui import open_ledger
        open_ledger(root,desktop,center_window,open_result_file)

    def merge_view(is_ledger=False):
        from finance_ui import open_merge
        open_merge(root,desktop,center_window,open_result_file,is_ledger)

    def prepaid_tax_view():
        from finance_ui import open_prepaid_tax_merge
        open_prepaid_tax_merge(root,desktop,center_window,open_result_file)

    def other_tasks_view():
        from finance_ui import open_other_tasks
        open_other_tasks(root,desktop,center_window,open_result_file)

    def audit_view():
        from audit_ui import open_audit
        open_audit(root,desktop,center_window,open_result_file)

    def closing_review_view():
        from closing_review_ui import open_closing_review
        open_closing_review(root,desktop,center_window)

    def work_records_view():
        from work_records_ui import open_work_records
        open_work_records(root,desktop,center_window,launcher.workspace.dashboard.planner)

    def appendix_view():
        from appendix_view import open_appendix_view
        open_appendix_view(root,center_window,open_result_file)

    groups=[
        ('1. 재무제표',[
            ('재무제표 조회',statement_view),
            ('부속명세서 조회',appendix_view),
            ('계정별원장 조회',ledger_view),
            ('합산재무제표 검증',statement_verify_view),
            ('재무제표/부속명세서 검증',lambda:statement_verify_view(True)),
        ]),
        ('2. 분석도구',[
            ('재무분석',analysis_view),
            ('결산검토',closing_review_view),
            ('계정과목 검토',audit_view),
            ('차입금관리',loans_view),
            ('임대사항',rental_view),
        ]),
        ('3. 업무도구',[
            ('세금계산서 검증',open_tax),
            ('예금시재 검증',lambda:open_account(root)),
            ('정기예금 해지계획표',deposit_view),
            ('자금이체 문구 생성',transfer_view),
            ('가수금 정산검증',suspense_view),
            ('미수금 정산검증',lambda:suspense_view('미수금')),
        ]),
        ('4. 재원·계좌 검증',[
            ('지출계좌별 재원코드',lambda:macro_view('expense')),
            ('기부금계좌별 잔액',lambda:macro_view('donation')),
            ('임의기금 재원별 지출내역',lambda:macro_view('fund')),
        ]),
        ('5. 통합 작업',[
            ('원장통합',lambda:merge_view(True)),
            ('재무제표 Excel 통합',merge_view),
            ('선급법인세 통합',prepaid_tax_view),
            ('기타작업',other_tasks_view),
        ]),
        ('6. 업무 기록',[
            ('업무 기록장',work_records_view),
        ]),
    ]
    from app_profile import menu_groups,settings_path
    work_settings=desktop()/'settings'
    launcher=Launcher(root,menu_groups(groups),settings_path(work_settings/'launcher.json'),work_settings=work_settings)
    root._launcher=launcher
    from app_profile import beta_label
    if beta_label():print('BETA_MENU_READY='+beta_label()+':'+','.join(title for _,cards in launcher.groups for title,_ in cards),flush=True)
    from update_ui import signal_ready
    from startup_update import check_on_start
    def ready():
        signal_ready()
        check_on_start(root)
    root.after_idle(ready)
    root.mainloop()

if __name__=='__main__': main()
