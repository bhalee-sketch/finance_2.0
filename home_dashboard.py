"""Calendar workspace. Financial reports remain available in their own menus."""
from PySide6 import QtWidgets as W

from dashboard_calendar import CalendarPanel


class Dashboard(W.QScrollArea):
    def __init__(self, settings):
        super().__init__()
        self.setWidgetResizable(True)
        self.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Ignored)
        self.setFrameShape(W.QFrame.Shape.NoFrame)
        self.planner = CalendarPanel(settings / '업무 기록.sqlite3')
        self.planner.layout_grid.setContentsMargins(10, 8, 10, 8)
        self.setWidget(self.planner)
        self.narrow = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.viewport().width() < 800
        if hasattr(self, 'narrow') and self.narrow != narrow:
            self.narrow = narrow
            self.planner.arrange(narrow)
