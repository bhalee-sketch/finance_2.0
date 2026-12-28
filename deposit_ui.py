"""정기예금 해지계획 입력 화면."""
from datetime import date
from pathlib import Path
import re
import shutil
import sqlite3
from numeric_tree import NumericTreeview
import qt_ui as tk
from qt_ui import ttk, filedialog, messagebox
from deposit_plan import find_catalog, read_catalog, plan_entry, save_plan, period, load_drafts, save_drafts
from account_verifier import account_key
from ui_theme import dark_titlebar
from verifier import number
from statement_catalog import amount_text
from deposit_search import search_catalog,resolve_catalog
from fixed_deposit_database import DATABASE as FIXED_DATABASE,load_fixed_accounts,import_fixed_accounts,store_fixed_accounts
from deposit_accounts import DATABASE as REGULAR_DATABASE,load_accounts,import_accounts,store_accounts


class InterestComboBox(tk.DropDownComboBox):
    """Use the same editable suggestion list for typing and the arrow button."""
    def eventFilter(self,watched,event):
        if (event.type()==tk.C.QEvent.Type.MouseButtonRelease and watched is self.lineEdit()
                and event.button()==tk.C.Qt.MouseButton.LeftButton and not watched.hasSelectedText()
                and self.findText(watched.text())>=0):
            watched.selectAll()
        return super().eventFilter(watched,event)

    def showPopup(self):
        editor=self.lineEdit()
        completer=editor.completer()
        self.setFocus()
        editor.selectAll()
        self.before_popup()
        completer.setCompletionPrefix('')
        completer.complete()

    def hidePopup(self):
        editor=self.lineEdit()
        popup=editor.completer().popup() if editor and editor.completer() else None
        if popup:popup.hide()
        super().hidePopup()


class InterestSearch(ttk.Combobox):
    qt_type=InterestComboBox


def format_amount_entry(entry):
    field=entry._q
    field.setAlignment(tk.C.Qt.AlignmentFlag.AlignRight)

    def group(text):
        raw=text.replace(',','')
        match=re.fullmatch(r'([+-]?)([0-9]*)(\.[0-9]*)?',raw)
        if not match or not match[2]:return
        formatted=match[1]+re.sub(r'(?<=[0-9])(?=(?:[0-9]{3})+$)',',',match[2])+(match[3] or '')
        if formatted==text:return
        cursor=field.cursorPosition()
        remaining=len(text[:cursor].replace(',',''))
        position=0
        while remaining and position<len(formatted):
            if formatted[position]!=',':remaining-=1
            position+=1
        field.setText(formatted)
        field.setCursorPosition(position)

    field.textChanged.connect(group)


def open_deposit(parent, desktop, center, open_file):
    window=tk.Toplevel(parent);window.title('정기예금 해지계획표')
    default_width=1200
    center(window,default_width,760);dark_titlebar(window)
    window.minsize(1020,650)

    frame=ttk.Frame(window,padding=16);frame.pack(fill='both',expand=True)
    header=ttk.Frame(frame);header.pack(fill='x',pady=(0,12))
    ttk.Label(header,text='정기예금 해지계획표',style='Section.TLabel').pack(side='left')
    body=ttk.Frame(frame)
    footer=ttk.Frame(frame)
    root=tk.StringVar(value=str(desktop()/'settings'/'deposit plan'))
    folder=Path(root.get())
    fixed_database=folder/'fixed_accounts.sqlite3'
    regular_database=folder/'regular_accounts.sqlite3'
    interest_database=folder/'interest_accounts.sqlite3'
    today=date.today()
    draft_path=folder/'drafts.json'
    draft_error=None
    try:last_period,drafts=load_drafts(draft_path)
    except (OSError,ValueError,TypeError,KeyError) as exc:
        draft_error=exc;last_period=None;drafts={}
    y,m=last_period or (today.year,today.month)
    year=tk.StringVar(value=str(y));month=tk.StringVar(value=str(m))
    processing=tk.StringVar()
    line=ttk.Frame(frame);line.pack(fill='x',pady=(0,10))
    ttk.Label(line,text='연도').pack(side='left')
    year_box=ttk.Combobox(line,textvariable=year,values=list(range(today.year+5,today.year-11,-1)),width=6)
    year_box._q.setAccessibleName('연도')
    year_box._q.setInsertPolicy(tk.W.QComboBox.InsertPolicy.NoInsert)
    year_box._q.setValidator(tk.G.QIntValidator(1900,9999,year_box._q))
    year_box._q.lineEdit().setStyleSheet('background: transparent; border: none; padding: 0;')
    year_box.pack(side='left',padx=8)
    ttk.Label(line,text='월').pack(side='left')
    month_box=ttk.Combobox(line,textvariable=month,values=list(range(1,13)),width=4,state='readonly')
    month_box._q.setAccessibleName('월')
    month_box.pack(side='left',padx=8)
    footer.pack(side='bottom',fill='x',pady=(6,0))
    body.pack(fill='both',expand=True)
    form=ttk.Frame(body);form.pack(fill='x',anchor='w')
    form._q.setMaximumWidth(default_width-32)
    listing=ttk.Frame(body);listing.pack(fill='both',expand=True)
    editing=None
    fixed={};regular={};interest={};foptions={};roptions={};ioptions={};entries={};counter=0
    fvalue=tk.StringVar();dest=tk.StringVar();other=tk.StringVar();separate_interest=tk.BooleanVar(value=False)
    info=tk.StringVar()
    counts=tk.StringVar(value='계좌정보 불러오는 중…')
    summary=tk.StringVar(value='해지 목록 · 0건')
    ttk.Label(line,textvariable=counts,style='Muted.TLabel').pack(side='left',padx=12)
    status=tk.StringVar(value='계좌 목록의 원금은 자동 반영됩니다. 이자와 세금은 직접 입력하세요.')
    window._work_status=status
    from background_read import BackgroundRead
    reader=BackgroundRead(window,status)
    def refresh_options():
        nonlocal foptions,roptions,ioptions
        def options_for(accounts):
            return {f"{v['account']} · {v['bank']} · {v['name']}":k for k,v in sorted(accounts.items())}
        foptions,roptions,ioptions=map(options_for,(fixed,regular,interest))
        for box,var,options in ((fbox,fvalue,foptions),(dbox,dest,roptions),(obox,other,ioptions)):
            box.configure(values=list(options))
            if var.get() not in options:var.set('')
        counts.set(f'정기 {len(fixed)}개 · 원금 이체계좌 {len(regular)}개 · 이자 {len(interest)}개')
        show_principal()

    def load():
        def work():
            catalogs=[];notes=[]
            for is_fixed,local,bundled,read_db in (
                (True,fixed_database,FIXED_DATABASE,load_fixed_accounts),
                (False,regular_database,REGULAR_DATABASE,load_accounts),
            ):
                try:
                    source=local if local.exists() else bundled if bundled.exists() else find_catalog(folder,is_fixed)
                    catalogs.append(read_db(source) if source.suffix.lower()=='.sqlite3' else read_catalog(source,is_fixed))
                except (ValueError,OSError,sqlite3.Error) as exc:
                    catalogs.append({});notes.append(str(exc))
            try:catalogs.append(load_accounts(interest_database) if interest_database.exists() else {})
            except (ValueError,OSError,sqlite3.Error) as exc:
                catalogs.append({});notes.append(str(exc))
            return catalogs,notes
        def done(result):
            nonlocal fixed,regular,interest
            (fixed,regular,interest),notes=result
            refresh_options()
            status.set('계좌와 금액을 입력하고 목록에 추가하세요.' if not notes
                       else '계좌 추가에서 누락된 계좌 목록을 등록하세요.')
            if entries:status.set(f'저장된 해지 목록 {len(entries)}건을 불러왔습니다.')
            if draft_error:status.set('저장된 해지 목록을 읽을 수 없습니다.')
            if notes:messagebox.showwarning('계좌정보 확인','\n'.join(notes),parent=window)
        reader.run(work,done,failed)

    def failed(exc):
        status.set('계좌 목록을 저장하지 못했습니다.')
        messagebox.showerror('계좌정보 확인',str(exc),parent=window)

    def manage_accounts(interest_only=False):
        if reader.busy:return
        dialog=tk.Toplevel(window);dialog.title('이자이체계좌 설정' if interest_only else '계좌 추가');dialog.transient(window)
        center(dialog,520,365);dark_titlebar(dialog);dialog.grab_set()
        form=ttk.Frame(dialog,padding=16);form.pack(fill='both',expand=True)
        transfer_database=interest_database if interest_only else regular_database
        kind=tk.StringVar(value='이자 이체 계좌' if interest_only else '정기예금 계좌')
        if not interest_only:
            kind_box=ttk.Combobox(form,textvariable=kind,values=['정기예금 계좌','이체 계좌'],state='readonly')
            kind_box._q.setAccessibleName('계좌 종류');kind_box.pack(fill='x',pady=(0,8))
        else:
            ttk.Label(form,text=f'등록된 이자 이체 계좌 · {len(interest)}개').pack(anchor='w',pady=(0,8))
        fields={};fixed_fields=ttk.Frame(form)
        for key,title in [('account','계좌번호'),('bank','은행명'),('name','계좌명'),('unit','회계단위'),('principal','원금')]:
            container=ttk.Frame(form if key in ('account','bank','name') else fixed_fields)
            container.pack(fill='x',pady=3)
            ttk.Label(container,text=title,width=10).pack(side='left')
            field=tk.StringVar();fields[key]=field
            entry=ttk.Entry(container,textvariable=field);entry._q.setAccessibleName(title);entry.pack(side='left',fill='x',expand=True)
            if key=='principal':format_amount_entry(entry)
        if not interest_only:fixed_fields.pack(fill='x')
        def sync(_=None):
            if kind.get()=='정기예금 계좌':fixed_fields.pack(fill='x',before=buttons)
            else:fixed_fields.pack_forget()
        def saved(is_fixed,catalog,message):
            nonlocal fixed,regular,interest
            if interest_only:interest=catalog
            elif is_fixed:fixed=catalog
            else:regular=catalog
            refresh_options()
            if interest_only:
                if separate_interest.get():focus_interest()
                else:
                    message+=' 이자 별도 이체를 체크하면 검색할 수 있습니다.'
            status.set(message)
        def add_account():
            is_fixed=kind.get()=='정기예금 계좌'
            try:
                item={key:fields[key].get().strip() for key in ('account','bank','name')}
                key=account_key(item['account'])
                if not key or not re.fullmatch(r'[0-9 -]+',item['account']):
                    raise ValueError('계좌번호는 숫자와 하이픈으로 입력하세요.')
                if not item['bank'] or not item['name']:raise ValueError('은행명과 계좌명을 입력하세요.')
                if is_fixed:
                    item['unit']=fields['unit'].get().strip()
                    item['principal']=number(fields['principal'].get())
                    if not item['unit'] or item['principal']<=0:raise ValueError('회계단위와 0원보다 큰 원금을 입력하세요.')
                catalog=dict(interest if interest_only else fixed if is_fixed else regular)
                if key in catalog:raise ValueError('이미 등록된 계좌번호입니다.')
                catalog[key]=item
            except ValueError as exc:
                messagebox.showwarning('계좌 입력 확인',str(exc),parent=dialog);return
            dialog.destroy()
            def work():
                if is_fixed:store_fixed_accounts(fixed_database,catalog,'개별 등록')
                else:store_accounts(transfer_database,catalog,'개별 등록',replace=True)
            reader.run(work,lambda _:saved(is_fixed,catalog,'계좌를 추가했습니다.'),failed)
        def upload():
            if entries and not interest_only:
                messagebox.showwarning('계좌 목록 교체','작성 중인 해지 항목을 모두 삭제한 뒤 계좌 목록을 교체하세요.',parent=dialog);return
            is_fixed=kind.get()=='정기예금 계좌'
            source=filedialog.askopenfilename(parent=dialog,title=f'{kind.get()} 목록 선택',filetypes=[('Excel','*.xls *.xlsx *.xlsm')])
            if not source:return
            if not messagebox.askyesno('계좌 목록 교체',f'현재 {kind.get()} 목록을 선택한 Excel 파일로 교체할까요?',parent=dialog):return
            dialog.destroy()
            def work():
                if not is_fixed:
                    report=import_accounts(source,transfer_database,replace=True)
                    return load_accounts(transfer_database),report
                report=import_fixed_accounts(source,fixed_database)
                archive=folder/'originals'
                try:
                    archive.mkdir(parents=True,exist_ok=True)
                    target=archive/(report['sha256'][:16]+'-'+Path(source).name)
                    if not target.exists():shutil.copy2(source,target)
                except OSError:pass  # The validated account snapshot is already stored.
                return load_fixed_accounts(fixed_database),report
            def done(result):
                catalog,report=result
                if is_fixed:window._latest_fixed_import=report
                saved(is_fixed,catalog,f'Excel로 계좌 목록을 교체했습니다. ({len(catalog)}개)')
            reader.run(work,done,failed)
        buttons=ttk.Frame(form);buttons.pack(fill='x',pady=(12,4))
        ttk.Button(buttons,text='Excel 업로드로 목록 교체',command=upload).pack(side='left')
        ttk.Button(buttons,text='추가',command=add_account,style='Primary.TButton').pack(side='right')
        if not interest_only:kind_box.bind('<<ComboboxSelected>>',sync)
        hint='Excel 열: 계좌번호, 은행명, 계좌명' if interest_only else '정기예금 Excel은 회계단위와 원금 열도 필요합니다.'
        ttk.Label(form,text=hint,style='Muted.TLabel').pack(anchor='w',pady=(4,0))

    ttk.Button(header,text='계획표 생성',command=lambda:generate(),style='Primary.TButton').pack(side='right')
    ttk.Button(header,text='계좌 추가',command=manage_accounts).pack(side='right',padx=(0,8))
    ttk.Button(header,text='이자이체계좌 설정',command=lambda:manage_accounts(True)).pack(side='right',padx=(0,8))
    mode=tk.StringVar(value='새 항목 입력')
    heading=ttk.Frame(form);heading.pack(fill='x',pady=(0,6))
    ttk.Label(heading,textvariable=mode,style='Accent.TLabel').pack(side='left')
    ttk.Label(heading,textvariable=info,style='Muted.TLabel').pack(side='left',padx=16)
    accounts=ttk.Frame(form);accounts.pack(fill='x')
    for col,weight in enumerate((36,32,32)):accounts.columnconfigure(col,weight=weight)
    ttk.Label(accounts,text='출금할 정기예금 계좌').grid(row=0,column=0,sticky='w')
    ttk.Label(accounts,text='원금 이체 계좌').grid(row=0,column=1,sticky='w')
    def focus_interest():
        if separate_interest.get():
            obox._q.setFocus()
            obox._q.lineEdit().selectAll()
    ttk.Checkbutton(accounts,text='이자 별도 이체',variable=separate_interest,
                    command=focus_interest).grid(row=0,column=2,sticky='w')
    def account_input(col,label,var):
        widget=InterestSearch if var is other else ttk.Combobox
        box=widget(accounts,textvariable=var,state='normal')
        box._q.setAccessibleName(label)
        box._q.setSizeAdjustPolicy(tk.W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box._q.lineEdit().setPlaceholderText('계좌명 또는 계좌번호 검색')
        def reveal_account(*_):
            text=var.get()
            box._q.setToolTip(text)
            if ' · ' in text:box._q.lineEdit().setCursorPosition(0)
        var.trace_add('write',reveal_account)
        box.grid(row=1,column=col,sticky='ew')
        return box
    fbox=account_input(0,'출금할 정기예금 계좌',fvalue)
    dbox=account_input(1,'원금 이체 계좌',dest)
    obox=account_input(2,'이자 이체 계좌',other)
    def show_principal(_=None):
        try:key=resolve_catalog(fixed,foptions,fvalue.get())
        except ValueError:key=None
        f=fixed.get(key)
        info.set(f"회계단위: {f['unit']}  |  원금: {f['principal']:,.0f}원" if f else '계좌를 선택하세요.')
    fbox.bind('<<ComboboxSelected>>',show_principal)
    def toggle_interest(*_):
        obox._q.setEnabled(separate_interest.get())
        obox._q.lineEdit().setPlaceholderText('이자 이체 계좌 검색' if separate_interest.get() else '원금 이체 계좌와 동일')
    separate_interest.trace_add('write',toggle_interest)
    toggle_interest()
    def attach_search(box,var,lookup,is_fixed=False):
        box._q.setCompleter(None)
        completer=None
        box._q.setInsertPolicy(tk.W.QComboBox.InsertPolicy.NoInsert)
        def labels(query,catalog,options):
            if not query.strip() or query in options:return list(options)
            keys=set(search_catalog(catalog,query))
            return [label for label,key in options.items() if key in keys]
        def candidates():
            catalog,options=lookup()
            box.configure(values=labels(var.get(),catalog,options))
            return catalog,options
        def changed(event=None):
            candidates()
            if is_fixed:show_principal()
        def complete(event=None):
            if completer is not None:completer.popup().hide()
            catalog,options=lookup() if completer is not None else candidates()
            try:
                key=resolve_catalog(catalog,options,var.get())
                var.set(next(label for label,value in options.items() if value==key))
                box._q.lineEdit().setCursorPosition(0)
            except ValueError:
                if event is not None and getattr(event,'keysym','')=='Return':
                    box.event_generate('<Down>')
            if is_fixed:show_principal()
        if box is obox:
            # Use the committed editor text, including paste and Korean IME input.
            # Keep suggestions separate so filtering cannot reset the editor.
            editor=box._q.lineEdit()
            editor.installEventFilter(box._q)
            suggestions=tk.C.QStringListModel(editor)
            completer=tk.W.QCompleter(suggestions,editor)
            completer.setCompletionMode(tk.W.QCompleter.CompletionMode.UnfilteredPopupCompletion)
            editor.setCompleter(completer)
            completer.activated[str].connect(var.set)
            def suggest(text):
                suggestions.setStringList(labels(text,*lookup()) if text.strip() else [])
            editor.textEdited.connect(suggest)
            editor.returnPressed.connect(complete)
            box.configure(postcommand=lambda:suggestions.setStringList(list(lookup()[1])))
        else:
            box.configure(postcommand=candidates)
            box.bind('<KeyRelease>',changed)
            box.bind('<Return>',complete)
        box.bind('<FocusOut>',complete)
        box.bind('<<ComboboxSelected>>',complete)
    attach_search(fbox,fvalue,lambda:(fixed,foptions),True)
    attach_search(dbox,dest,lambda:(regular,roptions))
    attach_search(obox,other,lambda:(interest,ioptions))
    gross=tk.StringVar();corp=tk.StringVar();local=tk.StringVar()
    grid=ttk.Frame(form);grid.pack(fill='x',pady=8)
    for column,(label,var) in enumerate([('세전이자',gross),('법인세',corp),('지방소득세',local),('처리예정일',processing)]):
        is_date=var is processing
        grid.columnconfigure(column,weight=(29,24,24,19)[column])
        ttk.Label(grid,text=label).grid(row=0,column=column,sticky='w',padx=4)
        input_box=ttk.Entry(grid,textvariable=var,width=12 if is_date else 9)
        input_box._q.setAccessibleName('처리예정일 (YYYY-MM-DD)' if is_date else label)
        if is_date:input_box._q.setPlaceholderText('YYYY-MM-DD')
        else:format_amount_entry(input_box)
        input_box.grid(row=1,column=column,sticky='ew',padx=4,pady=(3,0))
    buttons=ttk.Frame(grid);buttons.grid(row=1,column=4,sticky='e')
    hint=tk.StringVar()
    def show_net(*_):
        try:
            amounts=[var.get().strip() for var in (gross,corp,local)]
            if not all(amounts):
                hint.set('이자와 세금이 없으면 0을 입력하세요.')
                return
            before,tax,regional=map(number,amounts)
            if min(before,tax,regional)<0 or before<tax+regional:raise ValueError()
            hint.set(f'세후이자  {before-tax-regional:,.0f}원')
        except ValueError:
            hint.set('세전이자와 세금 금액을 확인하세요.')
    for var in (gross,corp,local):var.trace_add('write',show_net)
    show_net()
    net_label=ttk.Label(grid,textvariable=hint,style='Muted.TLabel')
    net_label.grid(row=0,column=4,sticky='e')
    net_label._q.setAlignment(tk.C.Qt.AlignmentFlag.AlignRight | tk.C.Qt.AlignmentFlag.AlignVCenter)
    grid.columnconfigure(4,minsize=net_label._q.sizeHint().width())
    ttk.Separator(listing).pack(fill='x')
    actions=ttk.Frame(listing);actions.pack(fill='x',pady=8)
    ttk.Label(actions,textvariable=summary,style='Accent.TLabel').pack(side='left')
    ttk.Label(actions,text='수정하거나 삭제할 행을 선택하세요.',style='Muted.TLabel').pack(side='left',padx=14)
    table=ttk.Frame(listing);table.pack(fill='both',expand=True)
    columns=[('name','계좌명',160),('account','출금계좌',150),('principal','원금',120),
             ('net','세후이자',95),('destination','원금 계좌',150),
             ('interest_destination','이자 계좌',150),('date','처리일',100)]
    tree=NumericTreeview(table,columns=[col for col,_,_ in columns],show='headings',height=9,selectmode='browse')
    for col,label,width in columns:
        tree.heading(col,text=label)
        anchor='e' if col in ('principal','net') else 'w' if col=='name' else 'center'
        tree.column(col,width=width,minwidth=75,anchor=anchor)
    def fit_columns(_):
        # Share extra room among the data columns while keeping dates compact.
        extra=max(0,tree._q.viewport().width()-sum(width for _,_,width in columns))
        weights=(26,16,14,12,16,16,0)
        used=0
        for (col,_,width),weight in zip(columns,weights,strict=True):
            share=extra*(used+weight)//100-extra*used//100
            tree.column(col,width=width+share)
            used+=weight
    tree.bind('<Configure>',fit_columns,add='+')
    def row_values(entry):
        fixed_account=entry['fixed']
        destination=entry['destination']
        interest_destination=entry['interest_destination'] or destination
        return (fixed_account['name'],fixed_account['account'],f"{fixed_account['principal']:,.0f}",
                f"{entry['gross']-entry['corp']-entry['local']:,.0f}",destination['account'],
                interest_destination['account'],entry['date'].isoformat())

    def save_entries(updated):
        nonlocal drafts,entries
        if draft_error:raise ValueError(f'저장된 작업 내역을 읽을 수 없습니다. {draft_error}')
        y,m=period(year.get(),month.get())
        snapshot={**drafts,f'{y}-{m:02}':list(updated.values())}
        save_drafts(draft_path,(y,m),snapshot)
        drafts=snapshot;entries=updated
        summary.set(f'해지 목록 · {len(entries)}건')

    def reset_form(focus=True):
        nonlocal editing
        editing=None
        tree._q.clearSelection()
        tree._q.setCurrentIndex(tk.C.QModelIndex())
        for field in (fvalue,dest,other,gross,corp,local):field.set('')
        separate_interest.set(False)
        try:
            y,m=period(year.get(),month.get())
            processing.set(today.isoformat() if (y,m)==(today.year,today.month) else f'{y}-{m:02}-01')
        except ValueError:
            processing.set('')
        mode.set('새 항목 입력')
        save_button.configure(text='목록에 추가')
        show_principal()
        delete_button.configure(state='disabled')
        if focus:fbox._q.setFocus()

    def new_entry():
        reset_form()
        status.set('새 항목을 입력하세요. 저장된 목록은 그대로 유지됩니다.')

    def show_draft():
        nonlocal entries,counter
        reset_form(False)
        tree.delete(*tree.get_children())
        try:
            y,m=period(year.get(),month.get())
            records=drafts.get(f'{y}-{m:02}',[])
        except ValueError:
            records=[]
        entries={str(i):entry for i,entry in enumerate(records,1)}
        counter=len(entries)
        for iid,entry in entries.items():tree.insert('','end',iid=iid,values=row_values(entry))
        summary.set(f'해지 목록 · {len(entries)}건')
        status.set('목록에서 수정할 행을 선택하거나 새 항목을 입력하세요.')

    def save_entry():
        nonlocal counter
        try:
            if editing is not None and tree.selection()!=(editing,):
                raise ValueError('수정할 행을 다시 선택하세요.')
            interest_key=None
            interest_catalog=interest
            if separate_interest.get():
                previous=entries[editing]['interest_destination'] if editing else None
                if previous and other.get()==previous['account'] and account_key(other.get()) not in interest:
                    interest_key=account_key(other.get())
                    interest_catalog={**interest,interest_key:previous}
                else:
                    interest_key=resolve_catalog(interest,ioptions,other.get())
            entry=plan_entry(fixed,regular,resolve_catalog(fixed,foptions,fvalue.get()),
                             resolve_catalog(regular,roptions,dest.get()),interest_key,
                             gross.get(),corp.get(),local.get(),processing.get(),year.get(),month.get(),
                             interest_accounts=interest_catalog)
            key=account_key(entry['fixed']['account']);replace=editing
            if any(account_key(e['fixed']['account'])==key and iid!=replace for iid,e in entries.items()):raise ValueError('이미 등록된 정기예금 계좌입니다.')
            if replace:iid=replace
            else:counter+=1;iid=str(counter)
            save_entries({**entries,iid:entry})
            values=row_values(entry)
            if replace:tree.item(iid,values=values)
            else:tree.insert('', 'end',iid=iid,values=values)
            tree.see(iid)
            reset_form()
            verb='수정' if replace else '추가'
            status.set(f"{entry['fixed']['name']} 항목을 {verb}하고 저장했습니다.")
        except (OSError,ValueError,KeyError) as e:messagebox.showwarning('입력 확인',str(e),parent=window)
    def select_entry(_):
        nonlocal editing
        sel=tree.selection()
        if not sel:
            if editing is not None:reset_form(False)
            return
        e=entries.get(sel[0])
        if not e:return
        editing=sel[0]
        mode.set(f"수정 중  ·  {e['fixed']['account']}")
        status.set('수정 후 변경사항 저장을 누르세요. 다른 건을 추가하려면 새로 입력을 누르세요.')
        save_button.configure(text='변경사항 저장')
        delete_button.configure(state='normal')
        def display_account(options,account):
            key=account_key(account['account'])
            return next((label for label,value in options.items() if value==key),account['account'])
        fvalue.set(display_account(foptions,e['fixed']))
        dest.set(display_account(roptions,e['destination']))
        separate_interest.set(bool(e['interest_destination']))
        other.set(display_account(ioptions,e['interest_destination']) if e['interest_destination'] else '')
        gross.set(amount_text(e['gross']));corp.set(amount_text(e['corp']));local.set(amount_text(e['local']));processing.set(e['date'].isoformat());show_principal()
    tree.bind('<<TreeviewSelect>>',select_entry)

    def delete_selected():
        selected=editing
        if selected is None or tree.selection()!=(selected,):return
        account=entries[selected]['fixed']['account']
        if not messagebox.askyesno('해지 목록 삭제',f'선택한 계좌 {account}\n해지 목록에서 삭제할까요?',parent=window):return
        try:save_entries({iid:entry for iid,entry in entries.items() if iid!=selected})
        except (OSError,ValueError) as exc:
            messagebox.showerror('해지 목록 저장 실패',str(exc),parent=window);return
        reset_form()
        tree.delete(selected)
        status.set('1건을 삭제하고 해지 목록을 저장했습니다.')

    save_button=ttk.Button(buttons,text='목록에 추가',command=save_entry,style='Primary.TButton')
    save_button.pack(side='right')
    ttk.Button(buttons,text='새로 입력',command=new_entry).pack(side='right',padx=8)
    delete_button=ttk.Button(actions,text='선택 행 삭제',command=delete_selected,state='disabled')
    delete_button.pack(side='right')
    tree.pack(fill='both',expand=True)
    ttk.Separator(footer).pack(fill='x',pady=(0,4))
    ttk.Label(footer,textvariable=status,style='Muted.TLabel',wraplength=740).pack(fill='x')
    def generate():
        if reader.busy:return
        snapshot=(root.get(),year.get(),month.get(),list(entries.values()))
        def done(path):
            status.set('해지계획표를 저장했습니다. 결과 파일을 엽니다.')
            try:open_file(path)
            except Exception as e:messagebox.showwarning('저장 완료 · 열기 실패',f'{path}\n\n{e}',parent=window)
        def failed(error):
            status.set('계획표 생성 실패');messagebox.showerror('계획표 생성 실패',str(error),parent=window)
        reader.run(lambda:save_plan(*snapshot),done,failed)
    show_draft()
    year.trace_add('write',lambda *_:show_draft())
    month.trace_add('write',lambda *_:show_draft())
    window.after(100,load)
