"""User-entered opening receivables, scoped to a fiscal year and ledger sheet."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import os
import re
from uuid import uuid4

from suspense_data import Transaction, amount, compact


def source_key(ledger):
    return os.path.normcase(str(Path(ledger['path']).resolve()))


def same_source(entry,ledger):
    return entry['sheet']==ledger['sheet'] and (entry['path']==source_key(ledger) or entry['hash']==ledger['hash'])


def opening_year(ledger,settings):
    years={t.day.year-int(t.day.month<3) for t in ledger['rows'] if t.row>0}
    if len(years)>1:
        raise ValueError('전기이월은 단일 회계연도 원장에 등록할 수 있습니다. 원장의 회계일자를 확인하세요.')
    if years:return years.pop()
    match=re.search(r'(?<!\d)(20\d{2})\s*(?:회계연도|년도|년)',Path(ledger['path']).stem)
    if match:return int(match[1])
    saved={e['year'] for e in settings.get('opening_receivables',[]) if same_source(e,ledger)}
    if len(saved)==1:return saved.pop()
    today=date.today()
    return today.year-int(today.month<3)


def scoped_entries(settings,ledger,year):
    return [e for e in settings.get('opening_receivables',[]) if e['year']==year and same_source(e,ledger)]


def check_existing_opening(rows,entry):
    for row in rows:
        if row.row<=0 or row.debit<=0:continue
        if not any(compact(value).startswith(('전기이월','전년이월','전년도이월','기초잔액','기초미수금'))
                   for value in (row.voucher,row.description)):continue
        if all(not left or not right or compact(left)==compact(right) for left,right in (
                (row.unit,entry['unit']),(row.department,entry['department']),(row.counterparty,entry['party']))):
            raise ValueError(f'원장 {row.row}행에 이월 금액이 있습니다. 중복되는 등록 내역을 확인하세요.')


def change_opening(settings,ledger,year,unit,department,party,value,entry_id=None,delete=False):
    if ledger.get('account_name')!='미수금':raise ValueError('미수금 원장을 선택하세요.')
    updated=deepcopy(settings)
    entries=updated.setdefault('opening_receivables',[])
    scoped=scoped_entries(updated,ledger,year)
    original=next((e for e in scoped if e['id']==entry_id),None)
    if entry_id and not original:raise ValueError('등록된 이월 내역을 다시 선택하세요.')
    if original:
        linked=set()
        for event in settings.get('actions',[]):
            if event.get('file_hash')!=ledger['hash'] or event.get('sheet') not in (None,ledger['sheet']):continue
            ids=set(event['rows'])
            if not linked.isdisjoint(ids):linked.clear()
            if event['action']=='approve' and original['id'] in ids:linked=ids
        if linked:raise ValueError('매칭내역에서 이 이월 건의 사용자 매칭을 먼저 취소하세요.')
    if delete:
        if not original:raise ValueError('삭제할 이월 내역을 선택하세요.')
        entries.remove(original)
        return updated
    value=amount(value)
    if value<=0:raise ValueError('이월 금액은 1원 이상으로 입력하세요.')
    fields={'unit':unit.strip(),'department':department.strip(),'party':party.strip()}
    if any(e is not original and all(compact(e[k])==compact(v) for k,v in fields.items()) for e in scoped):
        raise ValueError('같은 회계단위·부서·거래처의 이월 내역이 있습니다. 목록에서 선택해 수정하세요.')
    check_existing_opening(ledger['rows'],fields)
    entry=dict(fields,year=year,value=value,path=source_key(ledger),hash=ledger['hash'],sheet=ledger['sheet'])
    if original:original.update(entry)
    else:entries.append(dict(entry,id='opening-'+uuid4().hex))
    return updated


def with_openings(ledger,settings):
    # A manual recheck can pass the already augmented ledger.
    rows=[t for t in ledger['rows'] if t.row>0]
    entries=[e for e in settings.get('opening_receivables',[]) if same_source(e,ledger)]
    if entries:
        year=opening_year(ledger,settings)
        for i,entry in enumerate((e for e in entries if e['year']==year),1):
            check_existing_opening(rows,entry)
            rows.append(Transaction(entry['id'],-i,'전기이월 등록','전기이월',date(year,3,1),
                                    entry['department'],entry['party'],entry['value'],0,
                                    '전기이월 미수금',unit=entry['unit'],account_name='미수금'))
    return dict(ledger,rows=sorted(rows,key=lambda t:(t.day,t.row,t.voucher)))


def open_editor(parent,ledger,settings,apply,center):
    import qt_ui as tk
    from qt_ui import ttk,messagebox
    from deposit_ui import format_amount_entry
    from statement_ui import table
    from ui_theme import dark_titlebar

    year=opening_year(ledger,settings)
    dialog=tk.Toplevel(parent,show_on_create=False)
    dialog.title('전기이월 미수금 등록');dialog.transient(parent);dark_titlebar(dialog)
    screen=parent._q.screen().availableGeometry()
    center(dialog,min(740,screen.width()-40),min(510,screen.height()-60))
    panel=ttk.Frame(dialog,padding=12);panel.pack(fill='both',expand=True)
    panel.columnconfigure(0,weight=1);panel.rowconfigure(1,weight=1)
    heading=ttk.Frame(panel);heading.grid(row=0,column=0)
    ttk.Label(heading,text=f'{Path(ledger["path"]).name} · {ledger["sheet"]}').pack(anchor='w')
    uncertain=not any(t.row>0 for t in ledger['rows']) and not re.search(
        r'(?<!\d)20\d{2}\s*(?:회계연도|년도|년)',Path(ledger['path']).stem
    ) and not any(same_source(e,ledger) for e in settings.get('opening_receivables',[]))
    selected_year=tk.StringVar(value=str(year))
    if uncertain:
        line=ttk.Frame(heading);line.pack(anchor='w')
        ttk.Label(line,text='이월금을 적용할 회계연도').pack(side='left')
        ttk.Combobox(line,textvariable=selected_year,values=list(map(str,range(2000,2100))),width=8,state='readonly').pack(side='left')
    else:
        ttk.Label(heading,text=f'{year-1}회계연도 말 잔액을 {year}년 3월 1일 미수금으로 등록합니다.').pack(anchor='w')
    columns=('회계단위','부서','거래처','이월 금액(원)')
    holder=ttk.Frame(panel);holder.grid(row=1,column=0)
    tree=table(holder,columns);tree.configure(selectmode='browse')
    entries={e['id']:e for e in scoped_entries(settings,ledger,year)}
    for col in columns:tree.column(col,width=128,stretch=True,anchor='e' if col==columns[-1] else 'w')
    for key,e in entries.items():
        tree.insert('','end',iid=key,values=(e['unit'],e['department'],e['party'],f'{e["value"]:,}'))
    form=ttk.Frame(panel);form.grid(row=2,column=0)
    variables=[]
    for i,label in enumerate(columns):
        form.columnconfigure(i,weight=1)
        ttk.Label(form,text=label).grid(row=0,column=i)
        var=tk.StringVar();variables.append(var)
        field=ttk.Entry(form,textvariable=var,width=12);field.grid(row=1,column=i)
        field._q.setAccessibleName(label)
        if i==3:format_amount_entry(field)
        else:field._q.setPlaceholderText('선택 입력')
    def select(event=None):
        ids=tree.selection()
        if ids:
            e=entries[ids[0]]
            for var,value in zip(variables,(e['unit'],e['department'],e['party'],str(e['value']))):var.set(value)
    tree.bind('<<TreeviewSelect>>',select)
    def commit(edit=False,delete=False):
        ids=tree.selection()
        if edit and not ids:
            messagebox.showinfo('전기이월 미수금','목록에서 변경할 이월 내역을 선택하세요.',parent=dialog);return
        if delete and not messagebox.askyesno('전기이월 미수금','선택한 이월 내역을 삭제하고 재검증할까요?',parent=dialog):return
        try:
            updated=change_opening(settings,ledger,int(selected_year.get()),*(v.get() for v in variables),
                                   entry_id=ids[0] if edit else None,delete=delete)
        except ValueError as error:
            messagebox.showerror('전기이월 미수금',str(error),parent=dialog);return
        dialog.destroy()
        apply(updated)
    actions=ttk.Frame(panel);actions.grid(row=3,column=0)
    for title,command in [('추가',commit),('선택 수정',lambda:commit(True)),('선택 삭제',lambda:commit(True,True)),('닫기',dialog.destroy)]:
        ttk.Button(actions,text=title,command=command).pack(side='left',padx=3)
    dialog.deiconify();dialog.grab_set()
    return dialog
