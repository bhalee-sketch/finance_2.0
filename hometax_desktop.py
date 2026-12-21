"""Windows 접근성 API로 사용자가 선택한 Chrome 홈택스 문서만 조작한다."""
import ctypes
from ctypes import wintypes as wt
from contextlib import contextmanager
import os
from pathlib import Path
import re

from hometax_download import DownloadError, is_hometax

# Windows SDK UIAutomationClient.h
CHILDREN, DESCENDANTS = 2, 4
CONTROL_TYPE, NAME, ENABLED, OFFSCREEN = 30003, 30005, 30010, 30022
BUTTON, COMBO, LINK, ITEM, MENU_ITEM, RADIO, TEXT, DOCUMENT = 50000, 50003, 50005, 50007, 50011, 50013, 50020, 50030
PATTERNS = {'Invoke':10000, 'Value':10002, 'ExpandCollapse':10005,
            'SelectionItem':10010, 'LegacyIAccessible':10018}


def compact(text):
    return re.sub(r'\s+', '', text or '')


def chrome_process(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    kernel.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD))
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        size = wt.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        return (kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
                and Path(path.value).name.lower() == 'chrome.exe')
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def desktop():
    if os.name != 'nt':
        raise DownloadError('로그인된 홈택스 화면에서 받기는 Windows의 Chrome에서 사용할 수 있습니다.')
    import comtypes
    import comtypes.client as client
    comtypes.CoInitialize()
    try:
        client.gen_dir = None  # frozen application: generate the Windows type library in memory
        uia = client.GetModule('UIAutomationCore.dll')
        api = client.CreateObject('{ff48dba4-60ef-4201-aa87-54103eef594e}', interface=uia.IUIAutomation)
        yield ChromeScreen(api, uia)
    finally:
        comtypes.CoUninitialize()


def elements(array):
    return (array.GetElement(i) for i in range(array.Length))


class ChromeScreen:
    def __init__(self, api, uia):
        self.api, self.uia = api, uia
        self.window = None
        self.main = None
        self.cache = api.CreateCacheRequest()
        for prop in (CONTROL_TYPE, NAME, ENABLED, OFFSCREEN):
            self.cache.AddProperty(prop)
        self.document_type = self.condition(DOCUMENT)
        self.controls = self.condition(BUTTON, LINK, MENU_ITEM, COMBO, RADIO, TEXT)

    def condition(self, *types):
        conditions = [self.api.CreatePropertyCondition(CONTROL_TYPE, t) for t in types]
        result = conditions.pop()
        for condition in conditions:
            result = self.api.CreateOrCondition(result, condition)
        return result

    def pattern(self, node, name):
        unknown = node.GetCurrentPattern(PATTERNS[name])
        if unknown:
            return unknown.QueryInterface(getattr(self.uia, 'IUIAutomation'+name+'Pattern'))

    def value(self, node):
        provider = self.pattern(node, 'Value') or self.pattern(node, 'LegacyIAccessible')
        return provider.CurrentValue if provider else ''

    def document(self, window):
        doc = window.FindFirst(DESCENDANTS, self.document_type)
        if doc and not doc.CurrentIsOffscreen and is_hometax(self.value(doc) or ''):
            return doc
        return None

    def select_window(self):
        windows = self.api.GetRootElement().FindAll(CHILDREN, self.api.CreatePropertyCondition(30012, 'Chrome_WidgetWin_1'))
        found = []
        for window in elements(windows):
            if window.CurrentIsOffscreen or '홈택스' not in compact(window.CurrentName):
                continue
            if chrome_process(window.CurrentProcessId) and self.document(window):
                found.append(window)
        if len(found) > 1:
            raise DownloadError('홈택스가 표시된 Chrome 창이 여러 개입니다. 대상 창 하나만 표시하세요.')
        if not found:
            raise DownloadError('Chrome에서 홈택스에 로그인하고 첫 화면 탭을 선택하세요. 창을 최소화하지 마세요.')
        self.window = self.main = found[0]
        ctypes.windll.user32.SetForegroundWindow(wt.HWND(self.window.CurrentNativeWindowHandle))

    def active_window(self):
        # 별도 팝업을 허용하는 경우에도 선택한 창이 소유한 Chrome 창으로 한정한다.
        user = ctypes.windll.user32
        user.GetWindow.restype = wt.HWND
        user.GetForegroundWindow.restype = wt.HWND
        handle = user.GetForegroundWindow()
        main = self.main.CurrentNativeWindowHandle
        if handle and handle != main and user.GetWindow(wt.HWND(handle), 4) == main:  # GW_OWNER
            popup = self.api.ElementFromHandle(handle)
            if (popup.CurrentProcessId == self.main.CurrentProcessId
                    and popup.CurrentClassName == 'Chrome_WidgetWin_1' and self.document(popup)):
                return popup
        return self.main

    def read(self):
        self.window = self.active_window()
        doc = self.document(self.window)
        if not doc:
            raise DownloadError('홈택스 탭이 변경되었거나 화면을 확인할 수 없습니다.')
        nodes = doc.FindAllBuildCache(DESCENDANTS, self.controls, self.cache)
        return Page(self, doc, list(elements(nodes)))

    def guard(self, doc, node):
        current = self.document(self.window)
        if not current or not self.api.CompareElements(doc, current):
            raise DownloadError('홈택스 화면이 변경되어 중단했습니다.')
        parent = node
        for _ in range(100):
            if not parent:
                break
            if self.api.CompareElements(doc, parent):
                return
            if parent.CurrentControlType == DOCUMENT and not is_hometax(self.value(parent) or ''):
                break
            parent = self.api.RawViewWalker.GetParentElement(parent)
        raise DownloadError('홈택스 문서에 속한 항목인지 확인할 수 없습니다.')

    def invoke(self, node):
        action = self.pattern(node, 'Invoke')
        if action:
            action.Invoke()
            return
        action = self.pattern(node, 'LegacyIAccessible')
        if action:
            action.DoDefaultAction()
            return
        raise DownloadError('Chrome에서 해당 버튼을 직접 눌러 주세요.')


class Page:
    def __init__(self, screen, doc, nodes):
        self.screen, self.doc = screen, doc
        self.nodes = nodes
        self.text = ' '.join(n.CachedName or '' for n in nodes if n.CachedControlType == TEXT)
        self.combos = [(n, compact(screen.value(n))) for n in nodes
                       if n.CachedControlType == COMBO and n.CachedIsEnabled]

    def find(self, name, radio=False):
        types = (RADIO,) if radio else (BUTTON, LINK, MENU_ITEM)
        labels = {compact(name)}
        if radio:
            labels.add(compact(name)+'선택')
        matches = [n for n in self.nodes if n.CachedControlType in types
                   and n.CachedIsEnabled and compact(n.CachedName) in labels]
        if len(matches) > 1:
            raise DownloadError(f'«{name}» 항목이 여러 개입니다. 조회 화면을 하나만 열어 주세요.')
        return matches[0] if matches else None

    def click(self, name):
        node = self.find(name)
        if not node:
            raise DownloadError(f'«{name}» 버튼을 확인할 수 없습니다.')
        self.screen.guard(self.doc, node)
        self.screen.invoke(node)

    def selected(self, name):
        node = self.find(name, True)
        if not node:
            return False
        selection = self.screen.pattern(node, 'SelectionItem')
        if selection:
            return bool(selection.CurrentIsSelected)
        legacy = self.screen.pattern(node, 'LegacyIAccessible')
        return bool(legacy and legacy.CurrentState & 0x10)  # STATE_SYSTEM_CHECKED

    def radio(self, name):
        node = self.find(name, True)
        self.screen.guard(self.doc, node)
        selection = self.screen.pattern(node, 'SelectionItem')
        if selection:
            selection.Select()
        else:
            self.screen.invoke(node)

    def period(self, unit):
        pattern = r'(\d{4})년?' if unit == '년' else r'(0?[1-9]|1[0-2])월?'
        matches = [(n, int(m[1])) for n, label in self.combos if (m := re.fullmatch(pattern, label))]
        if len(matches) != 1:
            raise DownloadError(f'조회 {unit} 선택 목록이 명확하지 않습니다. 합계표 조회에서 직접 설정해 주세요.')
        return matches[0]

    def choose(self, unit, number):
        node, current = self.period(unit)
        if current == number:
            return
        self.screen.guard(self.doc, node)
        expand = self.screen.pattern(node, 'ExpandCollapse')
        if expand:
            expand.Expand()
        options = node.FindAll(DESCENDANTS, self.screen.condition(ITEM, MENU_ITEM))
        choices = [n for n in elements(options) if compact(n.CurrentName).rstrip(unit).lstrip('0') == str(number)]
        if len(choices) != 1:
            if expand:
                expand.Collapse()
            raise DownloadError(f'Chrome에서 {number}{unit}을 직접 선택한 뒤 다시 시작하세요.')
        option = choices[0]
        self.screen.guard(self.doc, option)
        selection = self.screen.pattern(option, 'SelectionItem')
        if selection:
            selection.Select()
        else:
            self.screen.invoke(option)
        if expand and expand.CurrentExpandCollapseState == 1:
            expand.Collapse()
