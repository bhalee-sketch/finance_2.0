"""Browse and register annual financial statement appendices."""
from datetime import date
from pathlib import Path
import qt_ui as tk
from qt_ui import ttk
from result_paths import desktop_dir
from statement_loader import extract_year_from_path
from appendix_store import DATA, SOURCES, appendix_sources, available_years, list_sheets, original_file, register_appendix
from statement_ui import Jobs
from appendix_data import load_sheet
from appendix_model import AppendixModel,display_value

def upload_options(window, path):
    from appearance import controller
    from ui_theme import dark_titlebar
    dialog = tk.W.QDialog(window._q)
    dialog.setWindowTitle('부속명세서 등록')
    form = tk.W.QFormLayout(dialog)
    filename = tk.W.QLabel(path.name)
    filename.setTextFormat(tk.C.Qt.TextFormat.PlainText)
    filename.setWordWrap(True)
    form.addRow(filename)
    today = date.today()
    year = tk.W.QComboBox()
    year.addItems([str(value) for value in range(2099, 1999, -1)])
    year.setCurrentText(extract_year_from_path(path) or str(today.year - int(today.month < 3)))
    form.addRow('회계연도', year)
    kind = tk.W.QComboBox()
    kind.addItems(list(SOURCES))
    detected = next((name for name in SOURCES if name in path.stem.replace(' ', '')), None)
    kind.setPlaceholderText('구분 선택')
    kind.setCurrentIndex(kind.findText(detected) if detected else -1)
    form.addRow('부속명세서 구분', kind)
    buttons = tk.W.QDialogButtonBox()
    save = buttons.addButton('등록', tk.W.QDialogButtonBox.ButtonRole.AcceptRole)
    save.setEnabled(kind.currentIndex() >= 0)
    kind.currentIndexChanged.connect(lambda index: save.setEnabled(index >= 0))
    buttons.addButton('취소', tk.W.QDialogButtonBox.ButtonRole.RejectRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    theme = controller(window)
    dark_titlebar(dialog, theme=theme.theme if theme else 'light')
    if dialog.exec() == tk.W.QDialog.DialogCode.Accepted:
        return year.currentText(), kind.currentText()


def open_appendix_view(parent,center,open_file=None,settings=None):
    if settings is None:
        settings = desktop_dir() / 'settings'
    window=tk.Toplevel(parent,show_on_create=False);window.title('부속명세서 조회');center(window,1200,750)
    body=ttk.Frame(window,padding=12);body.pack(fill='both',expand=True)
    toolbar=ttk.Frame(body);toolbar.pack(fill='x',pady=(0,8))
    bar=tk.W.QHBoxLayout(toolbar._q);bar.setContentsMargins(0,0,0,0);bar.setSpacing(8)
    bar.addWidget(tk.W.QLabel('회계연도'),0,tk.C.Qt.AlignmentFlag.AlignVCenter)
    years=available_years(settings);year=tk.StringVar(value=years[0] if years else '')
    year_box=ttk.Combobox(toolbar,textvariable=year,values=years,state='readonly',width=8)
    bar.addWidget(year_box._q,0,tk.C.Qt.AlignmentFlag.AlignVCenter);year_box._q.show();year_box._q.setAccessibleName('부속명세서 회계연도')
    def open_current():
        from qt_ui import messagebox
        index=tabs.currentIndex()
        if index<0:return
        category,name=entries[index]
        try:
            source=original_file(appendix_sources(category,settings)[year.get()],category)
            if open_file:open_file(source)
            else:
                from app import open_result_file
                open_result_file(source)
        except Exception as error:messagebox.showerror('현재 시트 원본 열기',str(error),parent=window)
    original=tk.W.QPushButton('현재시트열기');original.setAccessibleName('현재시트열기');original.clicked.connect(open_current)
    bar.addWidget(original,0,tk.C.Qt.AlignmentFlag.AlignVCenter)
    upload_button=ttk.Button(toolbar,text='파일 업로드',command=lambda:upload())
    bar.addWidget(upload_button._q,0,tk.C.Qt.AlignmentFlag.AlignVCenter);upload_button._q.show();bar.addStretch()
    tab_host=ttk.Frame(body);tab_host.pack(fill='x',pady=(0,8))
    tab_layout=tk.W.QVBoxLayout(tab_host._q);tab_layout.setContentsMargins(0,0,0,0)
    tabs=tk.WorkflowTabBar();tabs.setObjectName('AppendixSheetTabs');tabs.setAccessibleName('부속명세서 시트');tabs.setShape(tk.W.QTabBar.Shape.RoundedNorth)
    tabs.setExpanding(False);tabs.setMinimumWidth(0)
    tabs.setSizePolicy(tk.W.QSizePolicy.Policy.Ignored,tk.W.QSizePolicy.Policy.Fixed);tab_layout.addWidget(tabs)
    entries=[(category,name) for category in SOURCES for name in list_sheets(category,year.get(),settings)]
    for category,name in entries:
        index=tabs.addTab(name);tabs.setTabToolTip(index,category+' · '+name)
    status=tk.StringVar();ttk.Label(body,textvariable=status).pack(side='bottom',fill='x',pady=(8,0))
    host=ttk.Frame(body);host.pack(fill='both',expand=True)
    layout=tk.W.QVBoxLayout(host._q);layout.setContentsMargins(0,0,0,0)
    view=tk.W.QTableView();layout.addWidget(view)
    model=AppendixModel(window,view);view.setModel(model)
    view.setSortingEnabled(False);view.horizontalHeader().setSectionsClickable(False)
    view.horizontalHeader().setSortIndicatorShown(False);view.horizontalHeader().setStretchLastSection(False)
    view.setEditTriggers(tk.W.QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setAlternatingRowColors(True);view.setShowGrid(True);view.setWordWrap(False)
    view.setTextElideMode(tk.C.Qt.TextElideMode.ElideRight)
    view.setVerticalScrollMode(tk.W.QAbstractItemView.ScrollMode.ScrollPerPixel)
    jobs=Jobs(window,status);jobs.controls=[tab_host,year_box,upload_button]
    window._appendix_table=view;window._appendix_model=model
    window._appendix_tabs=tabs;window._appendix_sheet_entries=entries
    window._appendix_year=year_box

    def fit(event=None):
        for column,header in enumerate(model.sheet['headers']):
            fit_text=any(label in header for label in ('내용','구분'))
            width=max(120,min(280,tk.G.QFontMetrics(view.font()).horizontalAdvance(header)+24))
            for row in range(model.rowCount()):
                index=model.index(row,column);value=index.data(tk.C.Qt.ItemDataRole.UserRole)
                font=index.data(tk.C.Qt.ItemDataRole.FontRole)
                measured=tk.G.QFontMetrics(font).horizontalAdvance(display_value(value))+20
                width=max(width,measured if fit_text or isinstance(value,(int,float)) else min(280,measured))
            view.setColumnWidth(column,width)
        view.verticalHeader().setDefaultSectionSize(max(28,tk.G.QFontMetrics(view.font()).height()+8))
        view.viewport().update()

    def change_sheet(index):
        if jobs.busy or index<0:return
        category,name=entries[index];requested_year=year.get()
        def display(sheet):
            view.clearSpans();model.replace(sheet)
            for row,start,span,label in sheet.get('spans',[]):view.setSpan(row,start,1,span)
            fit()
            status.set(f'{requested_year}년 · {category} · {name} · {model.rowCount():,}건')
        source=appendix_sources(category,settings)[requested_year]
        jobs.run(lambda:load_sheet(source.database,name,requested_year),display)
    def change_year(event=None,preferred_kind=None):
        if jobs.busy:return
        entries[:]=[(category,name) for category in SOURCES for name in list_sheets(category,year.get(),settings)]
        tabs.blockSignals(True)
        while tabs.count():tabs.removeTab(0)
        for category,name in entries:
            index=tabs.addTab(name);tabs.setTabToolTip(index,category+' · '+name)
        selected=next((i for i,(category,_) in enumerate(entries) if category==preferred_kind),0)
        if entries:tabs.setCurrentIndex(selected)
        tabs.blockSignals(False)
        view.clearSpans();model.replace({'headers':[],'records':[]})
        if entries:change_sheet(selected)
        else:status.set('선택 연도의 자료가 없습니다.')
    def upload():
        if jobs.busy:return
        filename=tk.filedialog.askopenfilename(parent=window,title='부속명세서 파일 업로드',
                                               filetypes=[('Excel','*.xlsx *.xlsm')])
        if not filename:return
        path=Path(filename)
        choice=upload_options(window,path)
        if choice is None:return
        selected,category=choice
        replace=selected in appendix_sources(category,settings)
        if replace and not tk.messagebox.askyesno('부속명세서 교체',
                f'{selected}회계연도 {category} 부속명세서를 이 파일로 교체할까요?',parent=window):return
        def registered(_):
            year_box.configure(values=available_years(settings))
            year.set(selected)
            change_year(preferred_kind=category)
        jobs.run(lambda:register_appendix(path,settings,selected,category,allow_replace=replace),registered)
        status.set(f'{selected}회계연도 {category} 부속명세서 등록 중…')
    year_box.bind('<<ComboboxSelected>>',change_year)
    tabs.currentChanged.connect(change_sheet)
    window.bind('<<ThemeChanged>>',fit)
    window.after(100,lambda:change_sheet(tabs.currentIndex()))
    window.deiconify()
    return window
