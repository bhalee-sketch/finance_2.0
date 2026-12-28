"""Monthly planner backed by editable schedule sheets in the existing work record book."""
import calendar
from datetime import date
from pathlib import Path
import re
import sqlite3
import time

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from work_records import RecordBook, SECTIONS
from dashboard_widgets import background
from deposit_schedule import deposit_month
from korean_holidays import HolidayYear, RETRY_SECONDS, load_holidays

HEADERS = (*SECTIONS['일정'], '시작', '종료', '구분')
CHECK = '체크사항'
MATURITY = '정기예금 만기'
DAY_DETAIL = C.Qt.ItemDataRole.UserRole + 1


class DayDelegate(W.QStyledItemDelegate):
    '''Render calendar days with a distinct line for linked deposits.'''
    def paint(self, painter, option, index):
        detail = index.data(DAY_DETAIL)
        if not detail:
            return super().paint(painter,option,index)
        number, holiday, maturity, titles, today = detail
        selected = bool(option.state & W.QStyle.StateFlag.State_Selected)
        light = option.palette.base().color().lightness() > 128
        accent = G.QColor('#7149a9' if light else '#c9afff')
        badge = G.QColor('#f0eafa' if light else '#403257')
        text = option.palette.text().color()
        painter.save()
        painter.setClipRect(option.rect)
        if selected:
            painter.fillRect(option.rect, G.QColor('#f8f5fd' if light else '#342842'))
            painter.setPen(G.QPen(accent, 2))
            painter.drawRect(option.rect.adjusted(1,1,-1,-1))
        rect = option.rect.adjusted(5,4,-5,-3)
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        font = G.QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        line = painter.fontMetrics().height()+3
        top = C.QRect(rect.left(),rect.top(),rect.width(),line)
        day_color = text
        if holiday or index.column()==0:
            day_color = G.QColor('#b33e54' if light else '#ff9da9')
        elif index.column()==6:
            day_color = G.QColor('#4264ae' if light else '#a7c5ff')
        if today:
            painter.setPen(C.Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(C.QRect(top.x(),top.y(),line,line))
        painter.setPen(G.QColor('#ffffff' if light else '#241930') if today else day_color)
        painter.drawText(top.adjusted(0,0,line-top.width(),0), C.Qt.AlignmentFlag.AlignCenter, str(number))
        font.setBold(False)
        font.setPointSizeF(max(8.0,font.pointSizeF()-1))
        painter.setFont(font)
        metrics = painter.fontMetrics()
        alignment = C.Qt.AlignmentFlag.AlignLeft | C.Qt.AlignmentFlag.AlignVCenter
        if holiday:
            label = top.adjusted(line+3,0,0,0)
            painter.setPen(day_color)
            painter.drawText(label,alignment,metrics.elidedText(holiday,C.Qt.TextElideMode.ElideRight,label.width()))
        y = top.bottom()+3
        height = metrics.height()+4
        if maturity:
            box = C.QRect(rect.left(),y,rect.width(),height)
            painter.setPen(C.Qt.PenStyle.NoPen)
            painter.setBrush(badge)
            painter.drawRoundedRect(box,4,4)
            painter.setPen(accent)
            painter.save()
            painter.translate(box.x()+3,box.y())
            painter.scale(min(1.0,(box.width()-6)/max(1,metrics.horizontalAdvance(maturity))),1.0)
            painter.drawText(C.QRect(0,0,max(box.width(),metrics.horizontalAdvance(maturity)+3),height),alignment,maturity)
            painter.restore()
            y += height + 1
        painter.setPen(text)
        limit = max(0,(rect.bottom()-y+1)//height)
        for i, title in enumerate(titles[:limit]):
            remaining = len(titles)-limit
            suffix = f' +{remaining}' if i == limit-1 and remaining>0 else ''
            line_text = metrics.elidedText(title,C.Qt.TextElideMode.ElideRight,rect.width()-metrics.horizontalAdvance(suffix))
            painter.drawText(C.QRect(rect.x(),y,rect.width(),height),alignment,line_text+suffix)
            y += height
        painter.restore()



class PlannerStore:
    def __init__(self, path):
        self.path = Path(path)

    def month(self, first):
        if not self.path.exists():
            return []
        book = RecordBook(self.path)
        with book.transaction() as db:
            tasks = [tid for tid, in db.execute('SELECT task FROM grid_cells WHERE row_num=0 AND col_num=0 AND value=?',
                                                (HEADERS[0],))]
            events = []
            for tid in tasks:
                headers = dict(db.execute('SELECT col_num,value FROM grid_cells WHERE task=? AND row_num=0',(tid,)))
                if tuple(headers.get(i) for i in range(4)) != HEADERS[:4]:
                    continue
                rows = db.execute('''SELECT c.row_num,c.col_num,c.value FROM grid_cells c JOIN grid_cells d
                    ON d.task=c.task AND d.row_num=c.row_num AND d.col_num=0
                    WHERE c.task=? AND c.row_num>0 AND c.col_num<7 AND d.value LIKE ?''',
                    (tid, first.strftime('%Y-%m')+'-%'))
                entries = {}
                for r,col,value in rows:
                    if col<4 or headers.get(col)==HEADERS[col]:
                        entries.setdefault(r, ['']*7)[col] = value
                for r, values in entries.items():
                    if values[1]:
                        events.append(((tid,r), values))
            return sorted(events,key=lambda e:(e[1][0],e[1][4],e[1][1]))

    def save(self, key, values):
        book = RecordBook(self.path)
        with book.transaction() as db:
            db.execute('BEGIN IMMEDIATE')
            if key is None:
                name = '대시보드 업무 일정'
                suffix = 1
                while True:
                    task = db.execute('SELECT id FROM tasks WHERE name=?',(name,)).fetchone()
                    if not task:
                        tid = db.execute('INSERT INTO tasks(name) VALUES(?)',(name,)).lastrowid
                        db.executemany('INSERT INTO grid_cells VALUES(?,0,?,?)',((tid,i,h) for i,h in enumerate(HEADERS)))
                        break
                    tid = task[0]
                    header = dict(db.execute('SELECT col_num,value FROM grid_cells WHERE task=? AND row_num=0',(tid,)))
                    if all(header.get(i)==h for i,h in enumerate(HEADERS)):
                        break
                    suffix += 1
                    name = f'대시보드 업무 일정 ({suffix})'
                r = db.execute('SELECT MAX(row_num)+1 FROM grid_cells WHERE task=?',(tid,)).fetchone()[0]
            else:
                tid,r = key
            for col,val in values.items():
                if col>=4:
                    head = db.execute('SELECT value FROM grid_cells WHERE task=? AND row_num=0 AND col_num=?',(tid,col)).fetchone()
                    if head and head[0]!=HEADERS[col]:
                        if val:
                            raise ValueError('업무 기록장의 사용자 열과 겹칩니다. 해당 시트에서 수정하세요.')
                        continue
                    db.execute('INSERT OR IGNORE INTO grid_cells VALUES(?,0,?,?)',(tid,col,HEADERS[col]))
                if val:
                    db.execute('INSERT INTO grid_cells VALUES(?,?,?,?) ON CONFLICT(task,row_num,col_num) DO UPDATE SET value=excluded.value',
                               (tid,r,col,val))
                else:
                    db.execute('DELETE FROM grid_cells WHERE task=? AND row_num=? AND col_num=?',(tid,r,col))


class CalendarPanel(W.QWidget):
    changed = C.Signal()

    def __init__(self, path):
        super().__init__()
        self.store = PlannerStore(path)
        self.day = date.today()
        self.events = []
        self.holiday_years = {}
        self.pending_years = set()
        self.planner_error = ''
        self.layout_grid = W.QGridLayout(self)
        self.layout_grid.setContentsMargins(0,0,0,0)
        left = self.left = W.QGroupBox('월간 업무 달력')
        left.setObjectName('DashboardMonth')
        layout = W.QVBoxLayout(left)
        layout.setContentsMargins(6, 4, 6, 4)
        bar = W.QHBoxLayout()
        layout.addLayout(bar)
        self.month_title = W.QLabel()
        self.month_title.setStyleSheet('font-size:15pt; font-weight:700;')
        self.month_title.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
        for title, fn in [('‹',lambda:self.shift(-1)),('›',lambda:self.shift(1)),('오늘',lambda:self.select(date.today()))]:
            btn = W.QPushButton(title)
            btn.clicked.connect(fn)
            if title=='‹':
                btn.setAccessibleName('이전 달')
            elif title=='›':
                btn.setAccessibleName('다음 달')
            bar.addWidget(btn)
            if title=='‹':
                bar.addWidget(self.month_title)
        bar.addStretch()
        add = W.QPushButton('+ 일정 추가')
        add.setProperty('role','Primary.TButton')
        add.clicked.connect(lambda:self.edit())
        bar.addWidget(add)
        self.grid = W.QTableWidget(0,7)
        self.grid.setItemDelegate(DayDelegate(self.grid))
        self.grid.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.verticalHeader().hide()
        self.grid.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch)
        self.grid.verticalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch)
        self.grid.setHorizontalHeaderLabels(list('일월화수목금토'))
        self.grid.currentCellChanged.connect(self.pick)
        layout.addWidget(self.grid)
        self.holiday_status = W.QLabel()
        self.holiday_status.setWordWrap(True)
        self.holiday_status.setToolTip('공휴일 출처 · 월력요항 기반 holidays-kr')
        layout.addWidget(self.holiday_status)
        right = self.right = W.QWidget()
        side = W.QVBoxLayout(right)
        side.setContentsMargins(0,0,0,0)
        self.agenda_box = W.QGroupBox()
        schedule = W.QVBoxLayout(self.agenda_box)
        self.agenda = W.QListWidget()
        self.agenda.setHorizontalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.agenda.setVerticalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.agenda.setSpacing(3)
        self.agenda.setMinimumWidth(156)
        self.agenda.itemDoubleClicked.connect(lambda i:self.edit(i))
        schedule.addWidget(self.agenda)
        edit_button = W.QPushButton('선택 일정 수정')
        edit_button.clicked.connect(lambda:self.edit(self.agenda.currentItem()) if self.agenda.currentItem() else None)
        edit_button.setEnabled(False)
        self.agenda.currentItemChanged.connect(
            lambda item,_:edit_button.setEnabled(bool(item and item.data(C.Qt.ItemDataRole.UserRole))))
        schedule.addWidget(edit_button)
        side.addWidget(self.agenda_box, 3)
        checks = W.QGroupBox('주요 체크사항')
        ck = W.QVBoxLayout(checks)
        self.checks = W.QListWidget()
        self.checks.itemChanged.connect(self.toggle)
        self.checks.itemDoubleClicked.connect(lambda i:self.edit(i,True))
        ck.addWidget(self.checks)
        add_check = W.QPushButton('+ 체크사항 추가')
        add_check.clicked.connect(lambda:self.edit(check=True))
        ck.addWidget(add_check)
        side.addWidget(checks, 2)
        for view in (self.agenda,self.checks):
            view.setSizePolicy(W.QSizePolicy.Policy.Expanding,W.QSizePolicy.Policy.Ignored)
            view.setMinimumHeight(48)
            view.setWordWrap(True)
        self.arrange(False)
        self.reload()

    def arrange(self,narrow):
        self.right.setMinimumHeight(385 if narrow else 0)
        self.layout_grid.addWidget(self.left,0,0)
        self.layout_grid.addWidget(self.right,int(narrow),int(not narrow))
        self.layout_grid.setColumnStretch(0,3)
        self.layout_grid.setColumnStretch(1,int(not narrow))

    def shift(self,delta):
        y,m = divmod(self.day.year*12+self.day.month-1+delta,12)
        self.select(date(y,m+1,min(self.day.day,calendar.monthrange(y,m+1)[1])))

    def select(self,day):
        self.day = day
        self.reload()

    def reload(self):
        try:
            self.events = self.store.month(self.day)
            self.planner_error = ''
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.events = []
            self.planner_error = str(exc)
        self.deposits, self.deposit_issues = deposit_month(self.store.path.parent, self.day)
        self.request_holidays()
        self.draw_month()

    def request_holidays(self):
        year = self.day.year
        current = self.holiday_years.get(year)
        if year in self.pending_years or (current and time.time() < current.next_check):
            return
        self.pending_years.add(year)
        directory = self.store.path.parent / '공휴일'

        def done(result):
            self.pending_years.discard(year)
            self.holiday_years[year] = result
            if self.day.year == year:
                self.draw_month()

        def failed(error):
            done(HolidayYear(current.days if current else {}, time.time() + RETRY_SECONDS,
                             '공휴일 조회 실패 · 저장 자료 표시' if current and current.days else '공휴일 조회 실패'))

        background(self, lambda: load_holidays(year, directory), done, failed)

    def draw_month(self):
        holidays = self.holiday_years.get(self.day.year)
        notice = '공휴일 조회 중…' if holidays is None else holidays.status
        notice = '  ·  '.join(filter(None, (notice, *self.deposit_issues)))
        self.holiday_status.setText(notice)
        self.holiday_status.setVisible(bool(notice))
        weeks = calendar.Calendar(6).monthdayscalendar(self.day.year,self.day.month)
        self.grid.blockSignals(True)
        self.grid.clearContents()
        self.grid.setRowCount(len(weeks))
        row_height = max(78, self.grid.fontMetrics().height() * 3 + 20)
        header_height = self.grid.horizontalHeader().sizeHint().height()
        self.grid.setMinimumHeight(max(445, header_height + row_height * len(weeks) + 4))
        self.month_title.setText(f'{self.day.year}년 {self.day.month}월')
        for row,week in enumerate(weeks):
            for col,n in enumerate(week):
                if not n:
                    continue
                day = self.day.replace(day=n)
                entries = [e[1][1] for e in self.events if e[1][0]==day.isoformat()]
                names = holidays.days.get(day.isoformat(), []) if holidays else []
                linked = self.deposits.get(day.isoformat(), [])
                maturity = MATURITY if linked else ''
                if len(linked)>1:
                    maturity += f' {len(linked)}건'
                holiday = ' · '.join(names)
                lines = ['  '.join(filter(None,(str(n), holiday)))]
                if maturity:
                    lines.append(maturity)
                lines.extend(entries)
                item = W.QTableWidgetItem('\n'.join(lines))
                item.setData(C.Qt.ItemDataRole.UserRole,n)
                item.setData(DAY_DETAIL,(n, holiday, maturity, entries, day==date.today()))
                item.setToolTip('\n'.join(filter(None, [*names,maturity,*entries])))
                item.setTextAlignment(C.Qt.AlignmentFlag.AlignTop|C.Qt.AlignmentFlag.AlignLeft)
                if names or col in (0, 6):
                    item.setForeground(G.QColor('#A43D53' if names or col == 0 else '#475CB0'))
                self.grid.setItem(row,col,item)
                if day==self.day:
                    self.grid.setCurrentCell(row,col)
        self.grid.blockSignals(False)
        self.show_day()

    def pick(self,row,col,*_):
        item = self.grid.item(row,col)
        if item and item.data(C.Qt.ItemDataRole.UserRole):
            self.day = self.day.replace(day=item.data(C.Qt.ItemDataRole.UserRole))
            self.show_day()

    def show_day(self):
        self.agenda_box.setTitle(f'{self.day.month}월 {self.day.day}일 일정')
        self.agenda.clear()
        holidays = self.holiday_years.get(self.day.year)
        if holidays:
            for name in holidays.days.get(self.day.isoformat(), []):
                holiday = W.QListWidgetItem('공휴일 · ' + name)
                holiday.setForeground(G.QColor('#A43D53'))
                holiday.setFlags(C.Qt.ItemFlag.ItemIsEnabled)
                self.agenda.addItem(holiday)
        for account,source in self.deposits.get(self.day.isoformat(), []):
            label = f"{MATURITY}  ·  {account['bank']}\n{account['account']}\n{account['name']}"
            item = W.QListWidgetItem(label)
            item.setSizeHint(C.QSize(0, self.agenda.fontMetrics().lineSpacing()*4+10))
            item.setToolTip(f"{label}\n원금 {account['principal']:,.0f}원\n자동 연동 · {source}")
            item.setFlags(C.Qt.ItemFlag.ItemIsEnabled | C.Qt.ItemFlag.ItemIsSelectable)
            self.agenda.addItem(item)
        if self.planner_error:
            self.agenda.addItem('업무 일정 조회 실패 · ' + self.planner_error)
        self.checks.blockSignals(True)
        self.checks.clear()
        for key,v in self.events:
            if v[0]!=self.day.isoformat():
                continue
            check = v[6]==CHECK
            title = ' – '.join(filter(None,v[4:6]))
            item = W.QListWidgetItem('  '.join(filter(None,(title,v[1]))))
            item.setData(C.Qt.ItemDataRole.UserRole,(key,v))
            item.setToolTip(item.text())
            (self.checks if check else self.agenda).addItem(item)
            if check:
                item.setCheckState(C.Qt.CheckState.Checked if v[3]=='완료' else C.Qt.CheckState.Unchecked)
        self.checks.blockSignals(False)
        if not self.agenda.count():
            item = W.QListWidgetItem('등록된 일정 없음')
            item.setFlags(C.Qt.ItemFlag.NoItemFlags)
            self.agenda.addItem(item)

    def persist(self,key,changes):
        try:
            self.store.save(key,changes)
            self.changed.emit()
            return True
        except (OSError,ValueError,sqlite3.Error) as exc:
            W.QMessageBox.warning(self,'일정 저장',str(exc))
            return False

    def toggle(self,item):
        data = item.data(C.Qt.ItemDataRole.UserRole)
        if data:
            self.persist(data[0],{3:'완료' if item.checkState()==C.Qt.CheckState.Checked else '진행 중'})
            self.reload()

    def edit(self,item=None,check=False):
        data = item.data(C.Qt.ItemDataRole.UserRole) if item else None
        if item and not data:
            return
        key,values = data or (None,[self.day.isoformat(),'','','','','',''])
        dialog = W.QDialog(self)
        dialog.setWindowTitle(('체크사항' if check else '일정')+(' 수정' if key else ' 추가'))
        form = W.QFormLayout(dialog)
        title = W.QLineEdit(values[1])
        day = W.QDateEdit(C.QDate.fromString(values[0],'yyyy-MM-dd'))
        day.setDisplayFormat('yyyy-MM-dd')
        day.setCalendarPopup(True)
        form.addRow('날짜',day)
        form.addRow('할 일',title)
        times = [W.QLineEdit(v) for v in values[4:6]]
        if not check:
            for label,field in zip(('시작','종료'),times):
                field.setPlaceholderText('HH:mm')
                form.addRow(label,field)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Save|W.QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)
        def submit():
            start,end = [w.text().strip() for w in times]
            if not title.text().strip() or any(v and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',v) for v in (start,end)) or end and (not start or end<start):
                W.QMessageBox.warning(dialog,'입력 확인','할 일과 시간 범위를 확인하세요.')
                return
            chosen = day.date().toPython()
            if self.persist(key,{0:chosen.isoformat(),1:title.text().strip(),4:start,5:end,6:CHECK if check else '일정'}):
                self.select(chosen)
                dialog.accept()
        buttons.accepted.connect(submit)
        dialog.exec()
