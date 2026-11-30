"""Small native Qt views shared by the financial dashboard and loan workspace."""
from concurrent.futures import Future
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from threading import Thread

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from dashboard_finance import millions, won


def background(owner, read, done, failed):
    """Only deliver a completed snapshot while its owning widget still exists."""
    future = Future()
    def work():
        try:
            future.set_result(read())
        except Exception as exc:
            future.set_exception(exc)
    timer = C.QTimer(owner)
    def receive():
        if not future.done():
            return
        timer.stop()
        timer.deleteLater()
        try:
            value = future.result()
            done(value)
        except Exception as exc:
            failed(exc)
    timer.timeout.connect(receive)
    timer.start(35)
    Thread(target=work,daemon=True).start()


class DataTable(W.QTableWidget):
    def __init__(self):
        super().__init__()
        self.verticalHeader().hide()
        self.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setMinimumSize(0,64)
        self.setHorizontalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)

    def populate(self,headers,rows):
        self.clear()
        self.setColumnCount(len(headers))
        self.setRowCount(len(rows))
        self.setHorizontalHeaderLabels(headers)
        for i,row in enumerate(rows):
            for j,value in enumerate(row):
                text = str(value if value is not None else '미등록')
                item = W.QTableWidgetItem(text)
                item.setToolTip(text)
                if text.endswith('원') or text.replace(',','').lstrip('-').isdigit():
                    item.setTextAlignment(C.Qt.AlignmentFlag.AlignRight|C.Qt.AlignmentFlag.AlignVCenter)
                self.setItem(i,j,item)
        self.resizeColumnsToContents()
        self.resizeRowsToContents()


class HoverChart(W.QWidget):
    def __init__(self):
        super().__init__()
        self.regions = []
        self.setMouseTracking(True)
        self.setSizePolicy(W.QSizePolicy.Policy.Expanding, W.QSizePolicy.Policy.Expanding)

    def event(self, event):
        if event.type() == C.QEvent.Type.ToolTip:
            for rect, tip in self.regions:
                if rect.contains(event.pos()):
                    W.QToolTip.showText(event.globalPos(), tip, self)
                    return True
            W.QToolTip.hideText()
        return super().event(event)


class BalanceChart(HoverChart):
    """Labels share the plot with the proportional bands on both sides of the T."""
    def __init__(self):
        super().__init__()
        self.balance = None
        self.setMinimumSize(245, 210)

    def set_balance(self, balance):
        self.balance = balance
        if balance:
            metrics = self.fontMetrics()
            fields = [*balance.assets, *balance.liabilities, *balance.capital_items]
            text_width = max((metrics.horizontalAdvance(label) + metrics.horizontalAdvance(self.amount(value))
                              for label, value in fields), default=0)
            self.setMinimumWidth(max(245, (text_width + 26) * 2))
            rows = max(len(balance.assets), len(balance.liabilities) + len(balance.capital_items))
            self.setMinimumHeight(max(210, (rows + 5) * (self.fontMetrics().height() + 3) + 6))
        self.regions.clear()
        self.update()

    @staticmethod
    def amount(value):
        return '자료 없음' if value is None else f'{millions(value):,}'

    def paintEvent(self, event):
        p = G.QPainter(self)
        b = self.balance
        self.regions = []
        if b is None:
            p.drawText(self.rect(), C.Qt.AlignmentFlag.AlignCenter, '자료 없음')
            return
        h = p.fontMetrics().height() + 3
        half = self.width() / 2
        ink = self.palette().color(G.QPalette.ColorRole.Text)
        subtotals = [('부채', b.debt), ('기본금', b.equity)]
        stacked = any(p.fontMetrics().horizontalAdvance(f'{label} {self.amount(value)}') + 6 > (half - 6) / 2
                      for label, value in subtotals)
        subtotal_height = h * (2 if stacked else 1)
        foot = self.height() - h * 2 - subtotal_height
        area_top = h + 2
        area_height = foot - area_top - 2

        def bands(items, colors):
            return [(name, value, colors[i % len(colors)]) for i, (name, value) in enumerate(items)]

        assets = bands(b.assets, ['#bccdeb', '#cbdcf0', '#a4bde2'])
        debt = bands(b.liabilities, ['#dbc8e4', '#c3a9cf'])
        capital = bands(b.capital_items, ['#c4c2e9', '#d1c9eb', '#ac9fcc', '#b9b2db'])
        # A net basic fund can contain negative adjustments. Size its envelope by the
        # reported net amount; show the signed components as text within that envelope.
        split = bool(capital) and all(v is not None and v >= 0 for _, v, _ in capital)
        split = split and sum(v for _, v, _ in capital) == b.equity
        equity = capital if split else [('기본금', b.equity, '#c4c2e9')]
        sides = [('자산', assets, b.left_total), ('부채 및 기본금', debt + equity, b.right_total)]
        maximum = max(sum(v for _, v, _ in parts if v is not None and v > 0) for _, parts, _ in sides)
        center = C.Qt.AlignmentFlag.AlignCenter
        for side, (title, parts, total) in enumerate(sides):
            x = side * half + 3
            width = half - 6
            p.setPen(ink)
            p.drawText(C.QRectF(x, 0, width, h), center, title)
            p.fillRect(C.QRectF(x, area_top, width, area_height), self.palette().alternateBase())
            y = area_top
            labels = []
            block_tips = []
            for name, value, shade in parts:
                height = float(value / maximum) * area_height if maximum and value is not None and value > 0 else 0
                block = C.QRectF(x, y, width, height)
                tip = name + '  ' + won(value)
                if height > 0:
                    p.fillRect(block, G.QColor(shade))
                    block_tips.append((block, tip))
                if not split and side == 1 and name == '기본금' and capital:
                    for i, (child, val, _) in enumerate(capital):
                        labels.append((y + height * (i + .5) / len(capital), child, val, shade))
                else:
                    labels.append((y + height / 2, name, value, shade))
                y += height

            # Retain the actual band heights. Move only callouts for thin or zero bands.
            positions = []
            previous = area_top - h / 2
            for anchor, *_ in labels:
                previous = max(previous + h, anchor)
                positions.append(previous)
            limit = area_top + area_height - h / 2
            for i in reversed(range(len(positions))):
                positions[i] = min(positions[i], limit)
                limit = positions[i] - h
            for label_y, (anchor, name, value, shade) in zip(positions, labels):
                box = C.QRectF(x + 8, label_y - h / 2, width - 12, h)
                if abs(label_y - anchor) > 1:
                    p.setPen(G.QColor('#695c80'))
                    p.drawLine(C.QPointF(x + 2, anchor), C.QPointF(x + 8, label_y))
                p.setPen(G.QColor('#29263c'))
                p.drawText(box, C.Qt.AlignmentFlag.AlignLeft | C.Qt.AlignmentFlag.AlignVCenter, name)
                p.drawText(box, C.Qt.AlignmentFlag.AlignRight | C.Qt.AlignmentFlag.AlignVCenter, self.amount(value))
                self.regions.append((box, name + '  ' + won(value)))
            self.regions.extend(block_tips)
            p.setPen(ink)
            if side == 1:
                for i, (label, value) in enumerate(subtotals):
                    subtotal = (C.QRectF(x, foot + i*h, width, h) if stacked else
                                C.QRectF(x + i*width/2, foot, width/2, h))
                    p.drawText(subtotal, center, f'{label} {self.amount(value)}')
                    self.regions.append((subtotal, label + ' 소계  ' + won(value)))
            total_box = C.QRectF(x, foot + subtotal_height, width, h * 2)
            p.drawText(total_box, center, title + ' 총계\n' + self.amount(total))
            self.regions.append((total_box, title + ' 총계  ' + won(total)))
        p.setPen(G.QColor('#a093b9'))
        for y in (area_top - 1, foot):
            p.drawLine(C.QPointF(1, y), C.QPointF(self.width()-1, y))
        p.drawLine(C.QPointF(half, area_top-1), C.QPointF(half, self.height()))


def trend_axis(values):
    """Bounds and readable ticks in hundred-million won, shared by all visible lines."""
    low, high = min(values), max(values)
    if low == high == 0:
        return Decimal(-1), Decimal(1), [Decimal(0)]
    span = high - low
    padding = span * Decimal('.06') if span else max(abs(low) * Decimal('.05'), Decimal('.00000001'))
    bottom = max(0, low - padding) if low >= 0 else low - padding
    top = min(0, high + padding) if high <= 0 else high + padding
    target = (top - bottom) / 3
    power = Decimal(10) ** target.adjusted()
    step = min((power * factor for factor in (1, 2, Decimal('2.5'), 5, 10)),
               key=lambda candidate: abs(candidate - target))
    first = int((bottom / step).to_integral_value(rounding=ROUND_CEILING))
    last = int((top / step).to_integral_value(rounding=ROUND_FLOOR))
    return bottom, top, [step * index for index in range(first, last + 1)]


class Trend(HoverChart):
    colors = ('#364586', '#9465ae', '#12817b', '#ab6931', '#b14d74')

    def __init__(self, labels):
        super().__init__()
        self.labels = labels
        self.rows = []
        self.empty_text = '조회 중…'
        self.setMinimumSize(175, 225 if len(labels) > 2 else 155)

    def set_rows(self, rows, empty_text='자료 없음'):
        self.rows = rows
        self.empty_text = empty_text
        self.regions.clear()
        self.update()

    def paintEvent(self, event):
        p = G.QPainter(self)
        p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        ink = self.palette().color(G.QPalette.ColorRole.Text)
        center = C.Qt.AlignmentFlag.AlignCenter
        metrics = p.fontMetrics()
        h = metrics.height()
        self.regions = []
        values = [Decimal(v) / 100_000_000 for _, vals in self.rows for v in vals if v is not None]
        if not values:
            p.drawText(self.rect(), center, self.empty_text)
            return

        # Wrap the legend on narrower cards without reducing the plot to a single line.
        value_grid = len(self.labels) > 2
        x = 2
        legends = []
        row = 0
        for j, name in enumerate(self.labels):
            width = metrics.horizontalAdvance(name) + 22
            if x > 2 and x + width > self.width():
                row += 1
                x = 2
            legends.append((x, row, j, name))
            x += width
        legend_rows = len(self.labels) if value_grid else row + 1
        legend_top = self.height() - legend_rows * (h + 2)
        top, bottom = h + 2, legend_top - h - 9
        low, high, ticks = trend_axis(values)
        labels = [format(v.normalize(), ',f') for v in ticks]
        left = max(metrics.horizontalAdvance(label) for label in labels) + 5
        if value_grid:
            left = max(left, max(metrics.horizontalAdvance(name) for name in self.labels) + 12)
        step = (self.width() - left - 2) / len(self.rows)

        def ypos(value):
            return bottom - float((value-low) / (high-low)) * (bottom-top)

        for tick, label in zip(ticks, labels):
            y = ypos(tick)
            p.setPen(G.QColor('#d9d6e4'))
            p.drawLine(C.QPointF(left,y), C.QPointF(self.width()-2,y))
            p.setPen(ink)
            p.drawText(C.QRectF(0,y-h/2,left-3,h), C.Qt.AlignmentFlag.AlignRight | C.Qt.AlignmentFlag.AlignVCenter, label)

        prev = [None] * len(self.labels)
        annotations = []
        for i, (year, amounts) in enumerate(self.rows):
            x = left + (i + .5) * step
            tips = [f'{year}회계연도']
            column = []
            for j, (name, value) in enumerate(zip(self.labels, amounts)):
                tips.append(f'{name}  {won(value)}')
                if value_grid:
                    number = format(value / 100_000_000, ',.1f').removesuffix('.0') if value is not None else '—'
                    cell = C.QRectF(x-step/2, legend_top+j*(h+2), step, h+2)
                    annotations.append((cell, j, number))
                    self.regions.append((cell, f'{year} · {name}  {won(value)}'))
                if value is None:
                    prev[j] = None
                    continue
                scaled = Decimal(value) / 100_000_000
                y = ypos(scaled)
                point = C.QPointF(x, y)
                color = G.QColor(self.colors[j])
                p.setBrush(color)
                p.setPen(G.QPen(color, 2))
                if prev[j] is not None:
                    p.drawLine(prev[j], point)
                p.drawEllipse(point, 2.5, 2.5)
                prev[j] = point
                amount = format(scaled, ',.1f').removesuffix('.0')
                if not value_grid:
                    if metrics.horizontalAdvance(amount) + 4 > step:
                        amount = format(scaled, ',.0f')
                    column.append((y, j, amount))
            # Pack labels within each year in plotted order, including coincident zeroes.
            ceiling = bottom - h
            placed = []
            for y, j, amount in sorted(column, reverse=True):
                label_y = min(y-h-4, ceiling)
                placed.append([label_y, j, amount])
                ceiling = label_y - h
            floor = 0
            for label_y, j, amount in reversed(placed):
                label_y = max(floor, label_y)
                floor = label_y + h
                w = metrics.horizontalAdvance(amount) + 2
                label_x = min(max(0, x-w/2), self.width()-w)
                annotations.append((C.QRectF(label_x,label_y,w,h), j, amount))
            self.regions.append((C.QRectF(x-step/2,0,step,bottom+h+4), '\n'.join(tips)))
            p.setPen(ink)
            p.drawText(C.QRectF(x-step/2,bottom+3,step,h+2), center, str(year))
        for rect, j, amount in annotations:
            color = G.QColor(self.colors[j])
            p.setPen(color)
            p.drawText(rect, center, amount)
        if value_grid:
            legends = [(1, j, j, name) for j, name in enumerate(self.labels)]
        for x, row, j, name in legends:
            y = legend_top + row * (h+2)
            p.fillRect(C.QRectF(x,y+h/2-2,9,3), G.QColor(self.colors[j]))
            p.setPen(ink)
            p.drawText(C.QPointF(x+12,y+metrics.ascent()), name)
