"""Home workspace: independently selectable financial scope and work calendar."""

from PySide6 import QtWidgets as W

from dashboard_calendar import CalendarPanel
from dashboard_finance import (FUND_NAMES, Period, SCOPE_NAMES, difference, load_dashboard,
                               won, year_end)
from dashboard_widgets import BalanceChart, DataTable, Trend, background
from dashboard_loans import remaining_principals
from loan_manager import active_loan_archive


class Card(W.QGroupBox):
    def __init__(self,title,detail=None):
        super().__init__(title)
        self.setObjectName("DashboardCard")
        self.setMinimumWidth(0)
        self.body = W.QVBoxLayout(self)
        self.body.setContentsMargins(6, 4, 6, 4)
        self.body.setSpacing(3)
        line = W.QHBoxLayout()
        self.body.addLayout(line)
        self.basis = W.QLabel()
        self.basis.setWordWrap(True)
        line.addWidget(self.basis,1)
        if detail:
            self.more = W.QPushButton('상세')
            self.more.setAccessibleName(title+' 상세보기')
            self.more.clicked.connect(detail)
            line.addWidget(self.more)
        self.note = W.QLabel()
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)

    def content(self,widget):
        self.body.insertWidget(1,widget,1)


class Dashboard(W.QScrollArea):
    def __init__(self,settings,open_loans):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(W.QFrame.Shape.NoFrame)
        self.data = None
        self.scope = '전체'
        self.open_loans = open_loans
        self.loan_storage = settings/'loan-sources.zip'
        self.loan_signature = None
        self.loan_request = 0
        self.principals = {}
        self.loan_state = '조회 중…'
        self.mode = None
        panel = W.QWidget()
        self.setWidget(panel)
        layout = W.QVBoxLayout(panel)
        head = W.QHBoxLayout()
        title = W.QLabel('재무회계 대시보드')
        title.setObjectName('DashboardTitle')
        title.setStyleSheet('font-weight:700; font-size:16pt;')
        head.addWidget(title)
        head.addStretch()
        head.addWidget(W.QLabel('회계 구분'))
        self.selector = W.QComboBox()
        for key,name in SCOPE_NAMES.items():
            self.selector.addItem(name,key)
        head.addWidget(self.selector)
        layout.addLayout(head)
        self.status = W.QLabel('재무제표 조회 중…')
        self.status.setWordWrap(True)
        head.insertWidget(1, self.status)
        self.cards = W.QGridLayout()
        layout.addLayout(self.cards)
        self.cash = Card('자금계산서 총액',lambda:self.detail('자금계산서'))
        self.balance = Card('재무상태표',lambda:self.detail('재무상태표'))
        self.operation = Card('운영계산서',lambda:self.detail('운영계산서'))
        self.fund = Card('임의기금',lambda:self.detail('임의기금'))
        self.trends = {}
        for key, card, labels in [('cash', self.cash, ['자금계산서 총액']),
                                  ('operation', self.operation, ['운영수익', '운영비용']),
                                  ('fund', self.fund, FUND_NAMES)]:
            chart = Trend(labels)
            card.content(chart)
            self.trends[key] = chart
        self.t_chart = BalanceChart()
        self.balance.content(self.t_chart)
        self.loan = Card('차입금 잔액')
        self.loan_amount = W.QPushButton('조회 중…')
        self.loan_amount.setStyleSheet('font-weight:700; font-size:13pt;')
        self.loan_amount.clicked.connect(self.show_loans)
        self.loan.body.itemAt(0).layout().insertWidget(0, self.loan_amount)
        self.loan_amount.setObjectName("DashboardLoanAmount")
        self.right = W.QWidget()
        stack = W.QVBoxLayout(self.right)
        stack.setContentsMargins(0,0,0,0)
        stack.addWidget(self.fund,1)
        stack.addWidget(self.loan)
        self.planner = CalendarPanel(settings/'업무 기록.sqlite3')
        layout.addWidget(self.planner,1)
        self.selector.currentIndexChanged.connect(self.filter_changed)
        self.arrange()
        self.set_finance_enabled(False)
        self.render_loan()
        background(self,load_dashboard,self.loaded,self.failed)

    def set_finance_enabled(self,enabled):
        for card in (self.cash,self.balance,self.operation,self.fund):
            card.more.setEnabled(enabled)


    def failed(self,error):
        self.set_finance_enabled(False)
        self.status.setText(f'재무제표 조회 실패 · {error}')
        self.refresh_loans()
        for chart in self.trends.values():
            chart.set_rows([], '조회 실패')

    def loaded(self,data):
        self.data = data
        self.render()
        self.refresh_loans()

    def filter_changed(self):
        self.scope = self.selector.currentData()
        if self.data is not None:
            self.render()
        self.render_loan()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'planner'):
            self.arrange()

    def arrange(self):
        width = self.viewport().width()
        mode = 4 if width>=1310 else 2 if width>=945 else 1
        if mode==self.mode:
            return
        self.mode = mode
        for i,card in enumerate((self.cash,self.balance,self.operation,self.right)):
            self.cards.addWidget(card,i//mode,i%mode)
        for i in range(4):
            stretch = (3, 4, 3, 4)[i] if mode == 4 else int(i < mode)
            self.cards.setColumnStretch(i, stretch)
        self.planner.arrange(width<770)

    def render(self):
        years = self.data.years
        self.set_finance_enabled(bool(years))
        if not years:
            self.status.setText('재무제표 자료 없음')
            for chart in self.trends.values():
                chart.set_rows([])
            return
        scope = SCOPE_NAMES[self.scope]
        latest = self.data.periods.get((years[-1], self.scope), Period())
        status = '최근 연도 미확정' if any('미확정' in issue for issue in latest.errors.values()) else '확정결산'
        self.status.setText(f'최근 5개년 · {status} · {scope}')
        series = {k:[] for k in self.trends}
        notes = {k:[] for k in self.trends}
        for year in years:
            p = self.data.periods.get((year,self.scope),Period())
            delta = difference(*p.cash)
            values = {'cash':(p.cash[0] if delta==0 else None,), 'operation':p.operation,
                      'fund':p.balance.fund_amounts if p.balance else (None,) * len(FUND_NAMES)}
            for key,kind in [('cash','자금계산서'),('operation','운영계산서'),('fund','재무상태표')]:
                series[key].append((year,values[key]))
                if kind in p.errors:
                    notes[key].append(f'{year} 확인 필요 · {p.errors[kind]}')
                elif key=='cash' and delta not in (None,0):
                    notes[key].append(f'{year} 확인 필요 · 차이 {won(delta)}')
                elif all(v is None for v in values[key]) or (key != 'fund' and None in values[key]):
                    notes[key].append(f'{year} 자료 없음')
        for key,card in [('cash',self.cash),('operation',self.operation),('fund',self.fund)]:
            self.trends[key].set_rows(series[key])
            card.basis.setText(f'최근 5개년 · {scope} · 억 원')
            card.note.setText('\n'.join(notes[key]))
            card.note.setVisible(bool(notes[key]))
        year,b = self.data.latest_balance(self.scope)
        self.balance.more.setEnabled(b is not None)
        if b is None:
            self.balance.basis.setText('자료 없음')
            self.t_chart.set_balance(None)
            self.balance.note.clear()
            return
        self.balance.basis.setText(f'{year_end(year)} · {scope}\n단위: 백만원')
        self.t_chart.set_balance(b)
        notes = [f'{label} {won(diff)}' for label,diff in b.checks.items() if diff!=0]
        text = '확인 필요 · '+' / '.join(notes) if notes else '원 단위 합계 일치'
        if b.rounding_note:
            text += '\n백만원 반올림으로 항목 합과 표시 총계에 차이가 있습니다.'
        self.balance.note.setText(text)

    def refresh_loans(self):
        archive = active_loan_archive(self.loan_storage)
        try:
            stat = archive.stat()
            signature = (archive, stat.st_mtime_ns, stat.st_size, id(self.data))
        except OSError:
            signature = (archive, None, id(self.data))
        if signature == self.loan_signature:
            return
        self.loan_signature = signature
        self.loan_request += 1
        request = self.loan_request
        self.principals = {}
        self.loan_state = '조회 중…'
        self.render_loan()
        data, storage = self.data, self.loan_storage

        def done(amounts):
            if request == self.loan_request:
                self.principals = amounts
                self.loan_state = ''
                self.render_loan()

        def failed(error):
            if request == self.loan_request:
                self.loan_signature = None
                self.loan_state = '조회 실패'
                self.render_loan()
                self.loan_amount.setToolTip(str(error))
        background(self, lambda: remaining_principals(data, storage), done, failed)

    def render_loan(self):
        value = self.principals.get(self.scope)
        self.loan_amount.setText(self.loan_state or won(value))
        self.loan_amount.setEnabled(not self.loan_state)
        self.loan.basis.setText(f'차입금관리 남은 원금 · {SCOPE_NAMES[self.scope]}')
        unknown = not self.loan_state and value is None
        self.loan.note.setText('원자료의 회계 구분 확인 필요' if unknown else '')
        self.loan.note.setVisible(unknown)
        self.loan_amount.setToolTip('등록 원자료에 반영된 총 원금에서 상환 원금을 차감합니다.')

    def show_loans(self):
        year, _ = self.data.latest_balance(self.scope) if self.data else (None, None)
        self.open_loans(self.data, year, self.scope, self.principals.get(self.scope))

    def detail(self,kind):
        dlg = W.QDialog(self)
        dlg.setWindowTitle(f'{kind} 상세 · {SCOPE_NAMES[self.scope]}')
        layout = W.QVBoxLayout(dlg)
        grid = DataTable()
        years = self.data.years
        if kind=='재무상태표':
            year,b = self.data.latest_balance(self.scope)
            if not b:
                return
            basis = f'{year_end(year)} 기준 · 재무상태표({self.scope}) 당기'
            rows = [(section,' / '.join(path),won(v)) for section,path,v in b.accounts]
            rows.extend([('자산','자산총계',won(b.left_total)),('부채와기본금','부채 및 기본금 총계',won(b.right_total))])
            grid.populate(['구분','계정과목','금액'],rows)
        else:
            basis = f'최근 5개년 · {SCOPE_NAMES[self.scope]}'
            rows = []
            for y in years:
                p = self.data.periods.get((y,self.scope),Period())
                if kind=='자금계산서':
                    diff = difference(*p.cash)
                    rows.append((y,won(p.cash[0]),won(p.cash[1]),won(diff),'자료 없음' if diff is None else '일치' if diff==0 else '확인 필요'))
                elif kind=='운영계산서':
                    rows.append((y,*(won(v) for v in p.operation)))
                else:
                    amounts = p.balance.fund_amounts if p.balance else (None,) * len(FUND_NAMES)
                    rows.append((y, *(won(v) for v in amounts), won(p.balance.fund if p.balance else None)))
            headers = {'자금계산서':['연도','자금수입총계','자금지출총계','차이','검증'],
                       '운영계산서':['연도','운영수익 총계','운영비용 총계'],'임의기금':['연도', *FUND_NAMES, '임의기금 합계']}
            grid.populate(headers[kind], rows)
        layout.addWidget(W.QLabel(basis+' · 단위: 원'))
        layout.addWidget(grid)
        dlg.resize(min(self.window().width(),850),min(self.window().height(),540))
        dlg.exec()
