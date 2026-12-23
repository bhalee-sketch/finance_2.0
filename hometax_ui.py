"""Qt UI와 Chrome 제어는 별도 스레드. 비밀번호는 저장하지 않고 로그인 한 번에만 사용한다."""
import queue
import threading
from pathlib import Path
import qt_ui as tk
from qt_ui import ttk,messagebox,filedialog
from hometax_login import OneTimePassword,OWNER,EXPIRY
from hometax_download import READY_STATES, DOWNLOAD_ORDER,DownloadError
from hometax_chrome import downloads_folder,download_signed_in
from hometax_save import export_paths, export_verified
from hometax_window import successful_downloads
from verifier import year_folder
from ui_theme import dark_titlebar


def ask_certificate_password(parent):
    dialog=tk.Toplevel(parent,show_on_create=False);dialog.title('공동인증서 비밀번호');dark_titlebar(dialog)
    dialog.transient(parent)
    panel=ttk.Frame(dialog,padding=18);panel.pack(fill='both',expand=True)
    ttk.Label(panel,text=f'{OWNER}  ·  만료일 {EXPIRY}',style='Accent.TLabel').pack(anchor='w')
    ttk.Label(panel,text='인증서 비밀번호',wraplength=360).pack(anchor='w',pady=(10,4))
    entry=ttk.Entry(panel,show='●',width=28);entry.pack(fill='x',pady=6)
    ttk.Label(panel,text='비밀번호는 저장하지 않습니다.',style='Muted.TLabel').pack(anchor='w',pady=(4,0))
    result=[]
    def finish(submit=False):
        if submit:
            value=entry.get()
            if not value:return
            result.append(OneTimePassword(value));value=None
        entry.delete(0,'end');dialog.destroy()
    buttons=ttk.Frame(panel);buttons.pack(fill='x',pady=(12,0))
    ttk.Button(buttons,text='취소',command=finish).pack(side='right')
    ttk.Button(buttons,text='로그인 시작',command=lambda:finish(True)).pack(side='right',padx=8)
    dialog.bind('<Return>',lambda e:finish(True));dialog.bind('<Escape>',lambda e:finish())
    dialog.protocol('WM_DELETE_WINDOW',finish)
    dialog.update_idletasks()
    center=parent._q.mapToGlobal(parent._q.rect().center())
    screen=(tk.application().screenAt(center) or parent._q.screen()).availableGeometry()
    width=min(max(400,dialog.winfo_reqwidth()+12),screen.width()-24)
    height=min(max(220,dialog.winfo_reqheight()+12),screen.height()-24)
    x=max(screen.left()+12,min(center.x()-width//2,screen.right()-width-11))
    y=max(screen.top()+12,min(center.y()-height//2,screen.bottom()-height-11))
    dialog.geometry(f'{width}x{height}{x:+d}{y:+d}');dialog._q.setFixedSize(width,height)
    dialog.deiconify();dialog.grab_set()
    dialog._q.raise_();dialog._q.activateWindow();entry.focus_set()
    parent.wait_window(dialog)
    return result.pop() if result else None


def choose_save_options(parent,month_folder,options,center):
    dialog=tk.Toplevel(parent,show_on_create=False)
    dialog.title('홈택스 저장 설정')
    dialog.transient(parent)
    dark_titlebar(dialog)
    panel=ttk.Frame(dialog,padding=18);panel.pack(fill='both',expand=True)
    ttk.Label(panel,text='추가 저장 폴더와 파일명',style='Section.TLabel').pack(anchor='w')
    ttk.Label(panel,text='월 폴더에는 검증용 파일을 유지하고, 아래 폴더에도 원하는 이름으로 저장합니다. 확장자는 원본에 맞춰 자동으로 붙습니다.',
              style='Muted.TLabel',wraplength=540).pack(fill='x',pady=(6,12))
    directory=tk.StringVar(value=options[0] if options else '')
    row=ttk.Frame(panel);row.pack(fill='x',pady=(0,10))
    ttk.Entry(row,textvariable=directory,state='readonly').pack(side='left',fill='x',expand=True)
    def choose():
        path=filedialog.askdirectory(parent=dialog,title='추가 저장할 폴더',initialdir=directory.get() or str(month_folder.parent))
        if path:directory.set(str(path))
    ttk.Button(row,text='폴더 선택',command=choose).pack(side='right',padx=(6,0))
    entries={}
    for kind in DOWNLOAD_ORDER:
        row=ttk.Frame(panel);row.pack(fill='x',pady=3)
        ttk.Label(row,text=kind,width=16).pack(side='left')
        entry=ttk.Entry(row)
        entry.insert(0,options[1][kind] if options else '홈택스'+kind)
        entry.pack(side='left',fill='x',expand=True)
        entries[kind]=entry
    result=[options]
    def apply(enabled):
        if enabled:
            names={k:entry.get() for k,entry in entries.items()}
            try:export_paths(directory.get(),names,month_folder)
            except (ValueError,OSError) as exc:
                messagebox.showerror('저장 설정',str(exc),parent=dialog)
                return
            result[0]=(directory.get(),names)
        else:result[0]=None
        dialog.destroy()
    controls=ttk.Frame(panel);controls.pack(fill='x',pady=(16,0))
    ttk.Button(controls,text='월 폴더만 사용',command=lambda:apply(False)).pack(side='left')
    ttk.Button(controls,text='적용',style='Primary.TButton',command=lambda:apply(True)).pack(side='right')
    ttk.Button(controls,text='취소',command=dialog.destroy).pack(side='right',padx=8)
    dialog.protocol('WM_DELETE_WINDOW',dialog.destroy)
    dialog.bind('<Escape>',lambda event:dialog.destroy())
    dialog.update_idletasks()
    center(dialog,600,max(395,dialog.winfo_reqheight()+12))
    dialog.deiconify();dialog.grab_set()
    parent.wait_window(dialog)
    return result[0]


def open_hometax(parent,root_path,initial_year,initial_month,center,open_file):
    window=tk.Toplevel(parent,show_on_create=False);window.title('홈택스 자료 내려받기');dark_titlebar(window)
    window.minsize(860,620);center(window,1000,720)
    body=ttk.Frame(window,padding=18);body.pack(fill='both',expand=True)
    ttk.Label(body,text='홈택스 자료 내려받기',style='Section.TLabel').pack(anchor='w')
    ttk.Label(body,text='로그인돼 있으면 바로 4종을 받습니다. 인증서 자동 입력이 가능할 때만 Work Space가 비밀번호를 요청합니다.',
              style='Muted.TLabel',wraplength=800).pack(fill='x',pady=(5,0))
    bar=ttk.Frame(body);bar.pack(fill='x',pady=12)
    year=tk.StringVar(value=str(initial_year));month=tk.StringVar(value=str(initial_month))
    ttk.Label(bar,text='연도').pack(side='left');year_input=ttk.Spinbox(bar,from_=1900,to=9999,textvariable=year,width=7);year_input.pack(side='left',padx=6)
    ttk.Label(bar,text='월').pack(side='left');month_input=ttk.Combobox(bar,textvariable=month,values=[str(m) for m in range(1,13)],state='readonly',width=5);month_input.pack(side='left',padx=6)
    options=None
    default_folder=chrome_folder=downloads_folder()
    source_hint=tk.StringVar()
    target=tk.StringVar();ttk.Label(body,textvariable=target,style='Accent.TLabel',wraplength=800).pack(anchor='w')
    def preview(*args):
        source_hint.set('이번에 받은 파일만 월 폴더로 옮깁니다. Chrome 다운로드 위치를 바꾼 경우에만 지정하세요.'
                        if chrome_folder==default_folder else 'Chrome 원본을 찾을 위치  ·  '+str(chrome_folder))
        try:
            folder=year_folder(root_path,year.get())/f'{int(month.get())}월'
            target.set('검증 후 파일명 변경 및 자동 이동  ·  '+str(folder)+('\n추가 저장  ·  '+options[0] if options else ''))
        except ValueError:target.set('연도와 월을 확인하세요.')
    year.trace_add('write',preview);month.trace_add('write',preview);preview()
    primary=ttk.Frame(body);primary.pack(fill='x',pady=(10,6))
    signed=ttk.Frame(body);signed.pack(fill='x',pady=(0,6))
    ttk.Label(body,text=f'사용 인증서  ·  {OWNER} (만료일 {EXPIRY})    작업이 끝날 때까지 홈택스 탭을 유지해 주세요.',
              style='Muted.TLabel',wraplength=800).pack(fill='x',pady=(0,8))
    tree=ttk.Treeview(body,columns=('kind','state','info'),show='headings',height=5)
    for key,label,width in [('kind','자료 종류',150),('state','진행',165),('info','확인사항',500)]:tree.heading(key,text=label);tree.column(key,width=width,anchor='w')
    tree.pack(fill='both',expand=True)
    for kind in DOWNLOAD_ORDER:tree.insert('','end',iid=kind,values=(kind,'대기',''))
    status=tk.StringVar(value='인증·보안 안내가 나타나면 Chrome에서 직접 확인하세요. 작업 중에는 홈택스 탭을 유지해 주세요.')
    ttk.Label(body,textvariable=status,wraplength=800,style='Muted.TLabel').pack(fill='x',pady=10)
    messages=queue.Queue()
    stop=threading.Event()
    worker=None
    busy=closing=False

    def send(kind,value=None):
        messages.put((kind,value))

    def request_password():
        # The Chrome worker waits here while Qt owns the password dialog.
        reply=queue.Queue(maxsize=1)
        send('password',reply)
        while not stop.is_set():
            try:return reply.get(timeout=.2)
            except queue.Empty:pass
        return None

    def cancel():
        stop.set()
        update_buttons()
        status.set('현재 단계가 끝나면 중단합니다. 이미 저장한 파일은 유지됩니다.')

    def update_buttons():
        enabled=not (closing or busy)
        for widget in (download_button,save_button,folder_button,year_input):
            widget.configure(state='normal' if enabled else 'disabled')
        month_input.configure(state='readonly' if enabled else 'disabled')
        cancel_button.configure(state='normal' if busy and not stop.is_set() else 'disabled')

    cancel_button=ttk.Button(primary,text='중단',command=cancel,state='disabled');cancel_button.pack(side='right',padx=7)
    def choose_downloads():
        nonlocal chrome_folder
        folder=filedialog.askdirectory(parent=window,title='Chrome이 원본을 내려받는 폴더',initialdir=str(chrome_folder))
        if folder:
            chrome_folder=Path(folder)
            preview()

    def configure_save():
        nonlocal options
        try:folder=year_folder(root_path,year.get())/f'{int(month.get())}월'
        except ValueError as exc:
            messagebox.showerror('저장 설정',str(exc),parent=window)
            return
        options=choose_save_options(window,folder,options,center)
        preview()

    def signed_download():
        nonlocal busy,worker
        if busy or closing:return
        try:
            year_folder(root_path,year.get());y,m=int(year.get()),int(month.get())
            if not 1<=m<=12:raise ValueError('월을 1~12 사이로 선택하세요.')
            paths=export_paths(*options,year_folder(root_path,y)/f'{m}월') if options else None
        except (ValueError,OSError) as e:messagebox.showerror('조회 조건',str(e),parent=window);return
        preview()
        folder=chrome_folder
        def run_signed():
            try:
                result=download_signed_in(root_path,y,m,folder,stop,lambda value:send('progress',value),
                                          request_password=request_password)
                if paths:
                    send('progress','검증한 파일을 지정한 이름으로 저장하고 있습니다.')
                    result=export_verified(result,paths,stop)
                send('done',result)
            except DownloadError as exc:send('error',str(exc))
            except Exception:send('error','홈택스 화면을 확인할 수 없습니다. Windows 화면 접근 권한과 다운로드 폴더를 확인하세요.')
            finally:send('closed')
        for kind in DOWNLOAD_ORDER:tree.item(kind,values=(kind,'대기',''))
        stop.clear();busy=True;update_buttons()
        status.set('Chrome에서 홈택스 로그인 상태를 확인합니다.')
        try:
            worker=threading.Thread(target=run_signed,daemon=True)
            worker.start()
        except RuntimeError:
            busy=False
            update_buttons()
            status.set('내려받기를 시작하지 못했습니다. 다시 시도해 주세요.')

    download_button=ttk.Button(primary,text='홈택스 내려받기',style='Primary.TButton',command=signed_download)
    download_button.pack(side='left',padx=(0,7))
    download_button._q.setDefault(True)
    save_button=ttk.Button(primary,text='추가 저장 설정',command=configure_save)
    save_button.pack(side='left',padx=(0,7))
    ttk.Label(signed,textvariable=source_hint,style='Muted.TLabel',wraplength=620).pack(side='left',fill='x',expand=True)
    folder_button=ttk.Button(signed,text='Chrome 원본 위치 변경',command=choose_downloads)
    folder_button.pack(side='right')
    def open_folder():
        try:
            folder=year_folder(root_path,year.get())/f'{int(month.get())}월';folder.mkdir(parents=True,exist_ok=True);open_file(folder)
        except Exception as e:messagebox.showerror('폴더 열기',str(e),parent=window)
    ttk.Button(primary,text='월 폴더 열기',command=open_folder).pack(side='right')
    def close():
        nonlocal closing
        if worker and worker.is_alive():
            closing=True
            cancel()
            return
        window.destroy()

    def poll():
        nonlocal busy
        while not messages.empty():
            kind,value=messages.get_nowait()
            if kind=='password':
                secret=None
                try:
                    if not stop.is_set():
                        secret=ask_certificate_password(window)
                finally:
                    if stop.is_set() and secret is not None:
                        secret.clear()
                        secret=None
                    value.put(secret)
            elif kind=='progress':
                if not stop.is_set():status.set(value)
            elif kind=='done':
                for label,state,detail in value:
                    tree.item(label,values=(label,state,'' if state in READY_STATES else detail))
                if successful_downloads(value):
                    target.set('')
                    source_hint.set('')
                    summary='홈택스 자료 내려받기 완료'
                else:
                    complete=sum(row[1] in READY_STATES for row in value)
                    issue=next((row[2] for row in value if '중단' in row[1]),'나머지 자료를 확인하세요.')
                    summary=f'{complete}/4종 준비됨. {issue}'
                retained=', '.join(row[0] for row in value if '원본 유지' in row[1])
                if retained:summary+=f' {retained} 원본을 정리하지 못했습니다. 다운로드 폴더를 확인하세요.'
                status.set(summary)
            elif kind=='error':status.set(value)
            elif kind=='closed':
                busy=False
                if closing:window.destroy();return
            update_buttons()
        if window.winfo_exists():window.after(100,poll)
    window.protocol('WM_DELETE_WINDOW',close);window.after(100,poll)
    window.deiconify()
