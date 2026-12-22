"""Qt UI와 Chrome 제어는 별도 스레드. 비밀번호는 저장하지 않고 로그인 한 번에만 사용한다."""
import queue
import threading
from pathlib import Path
import qt_ui as tk
from qt_ui import ttk,messagebox,filedialog
from hometax_login import OneTimePassword,OWNER,EXPIRY
from hometax_download import DownloadError
from hometax_chrome import downloads_folder,download_signed_in
from verifier import KINDS,year_folder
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


def open_hometax(parent,root_path,initial_year,initial_month,center,open_file):
    window=tk.Toplevel(parent,show_on_create=False);window.title('홈택스 자료 내려받기');dark_titlebar(window)
    window.minsize(860,620);center(window,1000,720)
    body=ttk.Frame(window,padding=18);body.pack(fill='both',expand=True)
    ttk.Label(body,text='홈택스 자료 내려받기',style='Section.TLabel').pack(anchor='w')
    ttk.Label(body,text='Chrome 새 탭에서 홈택스에 접속해 매입·매출 세금계산서와 계산서 4종을 받습니다.',
              style='Muted.TLabel',wraplength=800).pack(fill='x',pady=(5,0))
    bar=ttk.Frame(body);bar.pack(fill='x',pady=12)
    year=tk.StringVar(value=str(initial_year));month=tk.StringVar(value=str(initial_month))
    ttk.Label(bar,text='연도').pack(side='left');year_input=ttk.Spinbox(bar,from_=1900,to=9999,textvariable=year,width=7);year_input.pack(side='left',padx=6)
    ttk.Label(bar,text='월').pack(side='left');month_input=ttk.Combobox(bar,textvariable=month,values=[str(m) for m in range(1,13)],state='readonly',width=5);month_input.pack(side='left',padx=6)
    target=tk.StringVar();ttk.Label(body,textvariable=target,style='Accent.TLabel',wraplength=800).pack(anchor='w')
    def preview(*args):
        try:target.set('검증 후 자동 저장  ·  '+str(year_folder(root_path,year.get())/f'{int(month.get())}월'))
        except ValueError:target.set('연도와 월을 확인하세요.')
    year.trace_add('write',preview);month.trace_add('write',preview);preview()
    primary=ttk.Frame(body);primary.pack(fill='x',pady=(10,6))
    signed=ttk.Frame(body);signed.pack(fill='x',pady=(0,6))
    chrome_folder=downloads_folder()
    source_hint=tk.StringVar(value='Chrome 기본 다운로드 폴더에서 원본을 자동으로 찾습니다. 저장 위치를 바꾼 경우에만 지정하세요.')
    ttk.Label(body,text=f'로그인이 필요하면 {OWNER} 공동인증서(만료일 {EXPIRY})를 찾습니다. 보안 키패드나 추가 인증은 Chrome에서 직접 진행하세요.',
              style='Muted.TLabel',wraplength=800).pack(fill='x',pady=(0,8))
    tree=ttk.Treeview(body,columns=('kind','state','info'),show='headings',height=5)
    for key,label,width in [('kind','자료 종류',150),('state','진행',125),('info','저장 파일 / 확인사항',500)]:tree.heading(key,text=label);tree.column(key,width=width,anchor='w')
    tree.pack(fill='both',expand=True)
    for kind in KINDS:tree.insert('','end',iid=kind,values=(kind,'대기',''))
    status=tk.StringVar(value='인증·보안 안내가 나타나면 Chrome에서 직접 확인하세요. 작업 중에는 홈택스 탭을 유지해 주세요.')
    ttk.Label(body,textvariable=status,wraplength=800,style='Muted.TLabel').pack(fill='x',pady=10)
    messages=queue.Queue()
    stop=threading.Event()
    worker=None
    busy=closing=False

    def send(kind,value=None):
        messages.put((kind,value))

    def request_password():
        # Only the UI thread can open the modal. Keep the reply local to this request.
        reply=queue.Queue(maxsize=1)
        send('password',reply)
        while True:
            try:return reply.get(timeout=.2)
            except queue.Empty:
                if stop.is_set():return None

    def cancel():
        stop.set()
        update_buttons()
        status.set('현재 단계가 끝나면 중단합니다. 이미 저장한 파일은 유지됩니다.')

    def update_buttons():
        enabled=not (closing or busy)
        for widget in (new_tab_button,signed_button,folder_button,year_input):
            widget.configure(state='normal' if enabled else 'disabled')
        month_input.configure(state='readonly' if enabled else 'disabled')
        cancel_button.configure(state='normal' if busy and not stop.is_set() else 'disabled')

    cancel_button=ttk.Button(primary,text='중단',command=cancel,state='disabled');cancel_button.pack(side='right',padx=7)
    def choose_downloads():
        nonlocal chrome_folder
        folder=filedialog.askdirectory(parent=window,title='Chrome이 원본을 내려받는 폴더',initialdir=str(chrome_folder))
        if folder:
            chrome_folder=Path(folder)
            source_hint.set('Chrome 원본을 찾을 위치  ·  '+str(chrome_folder))

    def signed_download(new_tab=True):
        nonlocal busy,worker
        if busy or closing:return
        try:
            year_folder(root_path,year.get());y,m=int(year.get()),int(month.get())
            if not 1<=m<=12:raise ValueError('월을 1~12 사이로 선택하세요.')
        except ValueError as e:messagebox.showerror('조회 조건',str(e),parent=window);return
        folder=chrome_folder
        def run_signed():
            try:
                result=download_signed_in(root_path,y,m,folder,stop,lambda value:send('progress',value),
                                          new_tab=new_tab,password_prompt=request_password if new_tab else None)
                send('done',result)
            except DownloadError as exc:send('error',str(exc))
            except Exception:send('error','홈택스 화면을 확인할 수 없습니다. Windows 화면 접근 권한과 다운로드 폴더를 확인하세요.')
            finally:send('closed')
        for kind in KINDS:tree.item(kind,values=(kind,'대기',''))
        stop.clear();busy=True;update_buttons()
        status.set('Chrome 새 탭으로 홈택스를 엽니다.' if new_tab else '로그인된 홈택스 화면을 확인합니다.')
        worker=threading.Thread(target=run_signed,daemon=True);worker.start()

    new_tab_button=ttk.Button(primary,text='홈택스 내려받기',style='Primary.TButton',command=signed_download)
    new_tab_button.pack(side='left',padx=(0,7))
    new_tab_button._q.setDefault(True)
    signed_button=ttk.Button(primary,text='로그인된 홈택스에서 4종 받기',command=lambda:signed_download(False))
    signed_button.pack(side='left',padx=(0,7))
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
                for item in value:tree.item(item[0],values=item)
                complete=sum(row[1] in ('저장 완료','기존 파일 유지') for row in value)
                issue=next((row[2] for row in value if '중단' in row[1]),'')
                status.set(f'{complete}/4종 준비됨. {issue}' if issue else '4종 준비 완료 · 세금계산서 검증을 실행할 수 있습니다.')
            elif kind=='error':status.set(value)
            elif kind=='closed':
                busy=False
                if closing:window.destroy();return
            update_buttons()
        if window.winfo_exists():window.after(100,poll)
    window.protocol('WM_DELETE_WINDOW',close);window.after(100,poll)
    window.deiconify()
