"""Windows 접근성 API로 사용자가 선택한 Chrome 홈택스 문서만 조작한다."""
import ctypes
from ctypes import wintypes as wt
from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlparse

from hometax_controls import PARTNER_NAMES, PARTNER_NUMBERS, PARTNER_SORTS, control_name, radio_name
from hometax_login import certificate_flags
from hometax_download import HOME, DownloadError, download_dialog, is_hometax

# Windows SDK UIAutomationClient.h
CHILDREN, DESCENDANTS = 2, 4
CONTROL_TYPE, NAME, ENABLED, OFFSCREEN = 30003, 30005, 30010, 30022
BUTTON, COMBO, LINK, ITEM, MENU_ITEM, RADIO, TEXT, DOCUMENT = 50000, 50003, 50005, 50007, 50011, 50013, 50020, 50030
CHECKBOX, EDIT, DATA_ITEM = 50002, 50004, 50029
TAB_LIST, TAB_ITEM, TREE_ITEM = 50018, 50019, 50024
ACTIONS = (BUTTON, LINK, MENU_ITEM, TAB_ITEM, TREE_ITEM)
PATTERNS = {'Invoke':10000, 'Value':10002, 'ExpandCollapse':10005,
            'SelectionItem':10010, 'Toggle':10015, 'LegacyIAccessible':10018}


class MultipleHomeTaxWindows(DownloadError):
    """Wait for the user to focus the intended Chrome window."""


class DocumentPending(DownloadError):
    """Chrome temporarily has no readable document in the selected tab."""


class TabInactive(DownloadError):
    """The original tab is not currently selected or its UIA handle is stale."""


class UnverifiedFrame(DownloadError):
    """An inner document has no verified HomeTax origin."""

    def __init__(self, message, *, reason='unavailable'):
        super().__init__(message)
        self.reason = reason


class DetachedControl(DownloadError):
    """The old control disappeared before any action was dispatched."""


class RegistrationOptionPending(DownloadError):
    """The detail dropdown is known but Chrome has not exposed its options yet."""


def compact(text):
    return re.sub(r'\s+', '', text or '')


def chrome_path():
    """Use the registered browser, without reading or overriding profile preferences."""
    import winreg
    key = r'Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key) as handle:
                value = winreg.QueryValueEx(handle, '')[0]
            path = Path(os.path.expandvars(value.strip('"')))
            if path.is_absolute() and path.name.lower() == 'chrome.exe' and path.is_file():
                return path
        except OSError:
            continue
    for var in ('LOCALAPPDATA', 'ProgramFiles', 'ProgramFiles(x86)'):
        if os.environ.get(var):
            path = Path(os.environ[var])/'Google/Chrome/Application/chrome.exe'
            if path.is_file():
                return path
    raise DownloadError('Chrome 설치 경로를 확인할 수 없습니다. Chrome에서 홈택스를 직접 열어 주세요.')


def launch_home():
    # A URL-only launch is forwarded by Chrome to its last active normal window.
    try:
        subprocess.Popen([str(chrome_path()), HOME])
    except OSError as exc:
        raise DownloadError('Chrome 새 탭을 열지 못했습니다. Chrome 설치 상태를 확인하세요.') from exc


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
        self.tab = None
        self.tab_id = None
        self.pinned_document = None
        self.discovery = {}
        self.cache = api.CreateCacheRequest()
        for prop in (CONTROL_TYPE, NAME, ENABLED, OFFSCREEN):
            self.cache.AddProperty(prop)
        self.document_type = self.condition(DOCUMENT)
        self.controls = self.condition(*ACTIONS, COMBO, RADIO, TEXT)
        self.login_controls = self.condition(*ACTIONS, COMBO, RADIO, TEXT, DATA_ITEM, ITEM)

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
        for name in ('Value', 'LegacyIAccessible'):
            provider = self.pattern(node, name)
            if provider:
                value = provider.CurrentValue
                if value:
                    return value
        return ''

    def document(self, window, *, wait_for_load=False):
        doc = window.FindFirst(DESCENDANTS, self.document_type)
        address = self.value(doc) if doc and not doc.CurrentIsOffscreen else ''
        if wait_for_load and self.tab is not None and address in ('', 'about:blank'):
            raise DocumentPending('홈택스 화면 갱신을 기다리는 중입니다.')
        return doc if is_hometax(address) else None

    def chrome_windows(self):
        windows = self.api.GetRootElement().FindAll(CHILDREN, self.api.CreatePropertyCondition(30012, 'Chrome_WidgetWin_1'))
        for window in elements(windows):
            if chrome_process(window.CurrentProcessId):
                yield window

    def browser_tabs(self, window):
        # Restrict the search to Chrome's own tab strip, never tabs inside a web page.
        strips = window.FindAll(DESCENDANTS, self.condition(TAB_LIST))
        tabs = {}
        for strip in elements(strips):
            parent = strip
            while parent and not self.api.CompareElements(parent, window):
                if parent.CurrentControlType == DOCUMENT:
                    break
                parent = self.api.RawViewWalker.GetParentElement(parent)
            if parent and self.api.CompareElements(parent, window):
                items = strip.FindAll(DESCENDANTS, self.condition(TAB_ITEM))
                tabs.update((tuple(t.GetRuntimeId()), t) for t in elements(items))
        return tabs

    def tab_selected(self, tab):
        selection = self.pattern(tab, 'SelectionItem')
        if selection:
            return bool(selection.CurrentIsSelected)
        legacy = self.pattern(tab, 'LegacyIAccessible')
        return bool(legacy and legacy.CurrentState & 2)  # STATE_SYSTEM_SELECTED

    def bind(self, window, doc, tab, tab_id=None):
        self.main = self.window = window
        self.tab = tab
        self.tab_id = tab_id
        # Some Chrome builds expose a verified Document but no native tab strip.
        # In that case require this exact document on every subsequent read/action.
        self.pinned_document = None if tab is not None else doc
        self.discovery['binding'] = 'tab' if tab is not None else 'document'

    def open_home(self, check, timeout=40):
        """Only bind a newly selected tab that has loaded a trusted HomeTax document."""
        check()
        before = {}
        previous_docs = {}
        for window in self.chrome_windows():
            handle = window.CurrentNativeWindowHandle
            before[handle] = set(self.browser_tabs(window))
            previous_docs[handle] = self.document(window)
        check()
        launch_home()
        deadline = time.monotonic()+timeout
        while True:
            check()
            found = []
            for window in self.chrome_windows():
                if window.CurrentIsOffscreen:
                    continue
                doc = self.document(window)
                if not doc:
                    continue
                handle = window.CurrentNativeWindowHandle
                previous = before.get(handle, set())
                tabs = self.browser_tabs(window)
                added = tabs.keys() - previous
                selected = [key for key in added if self.tab_selected(tabs[key])]
                if len(tabs) > len(previous) and selected:
                    found.extend((window, doc, tabs[key], key) for key in selected)
                elif (not previous_docs.get(handle) and not any(self.tab_selected(t) for t in tabs.values())
                      and (not tabs or len(added) == 1)):
                    # The visible document changed to HomeTax after launch, but
                    # Chrome did not expose an active tab. Pin the document.
                    found.append((window, doc, None))
            if len(found) > 1:
                raise DownloadError('새 홈택스 탭이 여러 개입니다. 작업할 탭 하나만 선택해 주세요.')
            if found:
                self.bind(*found[0])
                return
            if time.monotonic() >= deadline:
                raise DownloadError('새 홈택스 탭을 확인하지 못했습니다. 홈택스 탭을 선택하고 ‘홈택스 내려받기’를 다시 눌러 주세요.')
            time.sleep(.3)

    def check_tab(self):
        if self.pinned_document is not None:
            current = self.document(self.main)
            if current and self.api.CompareElements(self.pinned_document, current):
                return
            raise DownloadError('홈택스 문서가 변경되었습니다. 대상 탭에서 다시 시작하세요.')
        if self.tab is not None:
            try:
                if self.tab_selected(self.tab):
                    return
            except Exception as exc:
                if not isinstance(exc, OSError) and not hasattr(exc, 'hresult'):
                    raise
            raise TabInactive('홈택스 탭을 닫았거나 다른 탭으로 전환했습니다. 작업을 중단합니다.')

    def select_window(self):
        windows = [w for w in self.chrome_windows() if not w.CurrentIsOffscreen]
        found = [(w, doc) for w in windows if (doc := self.document(w))]
        self.discovery.update(chrome_windows=len(windows), hometax_windows=len(found))
        if not found:
            return False
        if len(found) > 1:
            foreground = ctypes.windll.user32.GetForegroundWindow
            foreground.restype = wt.HWND
            handle = foreground()
            found = [(w, doc) for w, doc in found if w.CurrentNativeWindowHandle == handle]
            if len(found) != 1:
                raise MultipleHomeTaxWindows('홈택스 창이 여러 개입니다. 받을 창을 맨 앞으로 가져오세요.')
        window, doc = found[0]
        tabs = self.browser_tabs(window)
        selected = [key for key, tab in tabs.items() if self.tab_selected(tab)]
        self.discovery.update(tabs=len(tabs), selected_tabs=len(selected))
        if len(selected) > 1:
            raise DownloadError('선택된 Chrome 탭이 여러 개입니다. 대상 탭을 확인하세요.')
        key = selected[0] if selected else None
        self.bind(window, doc, tabs.get(key), key)
        ctypes.windll.user32.SetForegroundWindow(wt.HWND(window.CurrentNativeWindowHandle))
        return True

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

    def read(self, *, login=False):
        try:
            self.check_tab()
        except TabInactive:
            if not login or self.tab_id is None:
                raise
            # During login Chrome may rebuild the accessibility tree. Never
            # follow a different tab, even when it also shows HomeTax.
            tab = self.browser_tabs(self.main).get(self.tab_id)
            if tab is None or not self.tab_selected(tab):
                raise
            self.tab = tab
            self.check_tab()
        self.window = self.active_window()
        doc = self.document(self.window, wait_for_load=not login)
        if not doc:
            if login:
                return None  # wait through manual login redirects without interacting
            raise DownloadError('선택한 탭에서 홈택스 주소를 확인할 수 없습니다.')
        nodes = doc.FindAllBuildCache(DESCENDANTS, self.login_controls if login else self.controls, self.cache)
        return Page(self, doc, list(elements(nodes)))

    def guard(self, doc, node, *, navigation=False):
        self.check_tab()
        current = self.document(self.window)
        if not current or not self.api.CompareElements(doc, current):
            raise DownloadError('홈택스 화면이 변경되어 중단했습니다.')
        parent = node
        for _ in range(100):
            if not parent:
                break
            if self.api.CompareElements(doc, parent):
                return
            if parent.CurrentControlType == DOCUMENT:
                address = self.value(parent)
                # Only navigate inherited helper frames when the full parent
                # chain leads back to this exact HomeTax document. Password
                # entry still requires explicit HTTPS origins throughout.
                inherited = navigation and address in ('about:blank', 'about:srcdoc')
                if not inherited and not is_hometax(address):
                    # Keep only the category for diagnostics, never the URL.
                    reason = ('unavailable' if not address else
                              'embedded' if address in ('about:blank', 'about:srcdoc') else 'other_origin')
                    raise UnverifiedFrame('내부 화면의 홈택스 주소를 확인할 수 없습니다.', reason=reason)
            parent = self.api.RawViewWalker.GetParentElement(parent)
        raise DetachedControl('홈택스 문서에서 선택한 항목이 사라졌습니다.')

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

    def confirm_download(self, doc, check):
        """Only Chrome's native file confirmation for the document that requested Excel."""
        self.check_tab()
        focus = self.api.GetFocusedElement()
        if (not focus or focus.CurrentProcessId != self.window.CurrentProcessId
                or focus.CurrentIsOffscreen or not focus.CurrentIsEnabled):
            return False
        current = self.document(self.window)
        if not current or not self.api.CompareElements(current, doc):
            return False
        address = self.value(current)
        if not is_hometax(address):
            return False
        host = urlparse(address).hostname
        # Chrome may omit the www prefix, protocol, or trailing colon.
        titles = {prefix+name+suffix for name in (host, host.removeprefix('www.'))
                  for prefix in ('', 'https://')
                  for suffix in ('내용', '내용:', '내용：', 'says', 'says:')}
        # The browser can focus the alert itself or a text node instead of OK.
        # Verify ancestry all the way to this window before reading any buttons.
        node = focus
        dialog = None
        for _ in range(30):
            if not node or node.CurrentControlType == DOCUMENT:
                return False
            if self.api.CompareElements(node, self.window):
                break
            if (dialog is None and node.CurrentControlType not in (TEXT, BUTTON)
                    and (compact(node.CurrentName) in titles
                         or node.CurrentAriaRole in ('dialog', 'alertdialog'))):
                dialog = node
            if (dialog is not None and node.CurrentClassName in ('Chrome_WidgetWin_0', 'Chrome_WidgetWin_1')
                    and node.CurrentNativeWindowHandle and node.CurrentProcessId == self.window.CurrentProcessId):
                owner = ctypes.windll.user32.GetWindow
                owner.restype = wt.HWND
                if owner(wt.HWND(node.CurrentNativeWindowHandle), 4) == self.window.CurrentNativeWindowHandle:
                    break
            node = self.api.RawViewWalker.GetParentElement(node)
        else:
            return False
        if not dialog:
            return False
        children = dialog.FindAll(DESCENDANTS, self.condition(TEXT, BUTTON, EDIT, CHECKBOX))
        visible = [n for n in elements(children) if not n.CurrentIsOffscreen]
        if any(n.CurrentControlType in (EDIT, CHECKBOX) for n in visible):
            return False
        buttons = [n for n in visible if n.CurrentControlType == BUTTON]
        labels = [compact(n.CurrentName) for n in visible if n.CurrentControlType == TEXT and n.CurrentName]
        if compact(dialog.CurrentName) not in titles and not titles.intersection(labels):
            return False
        messages = [label for label in labels if label not in titles]
        if len(messages) != 1 or not download_dialog('confirm', messages[0]):
            return False
        ok = [b for b in buttons if b.CurrentName in ('확인', 'OK') and b.CurrentIsEnabled]
        if (len(buttons) != 2 or len(ok) != 1 or not any(b.CurrentName in ('취소', 'Cancel') for b in buttons)
                or ok[0].CurrentProcessId != self.window.CurrentProcessId):
            return False
        if focus.CurrentControlType == BUTTON and not self.api.CompareElements(focus, ok[0]):
            return False
        check()
        self.check_tab()
        latest = self.document(self.window)
        if (not latest or not self.api.CompareElements(latest, doc) or self.value(latest) != address
                or not self.api.CompareElements(focus, self.api.GetFocusedElement())):
            return False
        self.invoke(ok[0])
        return True


class Page:
    def __init__(self, screen, doc, nodes):
        self.screen, self.doc = screen, doc
        self.nodes = nodes
        self.certificate_checks = {}
        self._names = {}
        self.text = ' '.join(n.CachedName or '' for n in nodes if n.CachedControlType == TEXT)
        self.combos = []
        self.period_boxes = []
        in_form = True
        for node in nodes:
            if (node.CachedControlType in ACTIONS and compact(node.CachedName)
                    in ('명세서조회', '명세서조회하기', '파일내려받기')):
                in_form = False
            if node.CachedControlType == COMBO and node.CachedIsEnabled:
                entry = node, compact(screen.value(node))
                self.combos.append(entry)
                # The page-size dropdown in the detail table often reads "10".
                if in_form:
                    self.period_boxes.append(entry)
        self.report_titles = set(re.findall(
            r'(전자세금계산서|전자계산서)합계표조회[(（](매출|매입)[)）]', compact(self.text)))

    def certificate_row(self):
        """Find one visible certificate row, without matching dates elsewhere on the page."""
        rows = []
        date_cells = 0
        for cell in self.nodes:
            if (cell.CachedControlType not in (TEXT, DATA_ITEM, ITEM, LINK) or cell.CachedIsOffscreen
                    or not certificate_flags(cell.CachedName or '')['expiry_matches']):
                continue
            date_cells += 1
            row = cell
            while row and row.CurrentControlType != DOCUMENT:
                # Chrome can expose both the cells and the enclosing row as DataItems.
                # Never combine the expiry of one certificate with a sibling's owner.
                role = row.CurrentAriaRole
                if role in ('grid', 'table', 'list', 'listbox'):
                    break
                if (role == 'row' or (row.CurrentControlType in (DATA_ITEM, ITEM)
                                      and role not in ('cell', 'gridcell', 'rowheader'))):
                    if any(self.screen.api.CompareElements(r, row) for r in rows):
                        break
                    cells = row.FindAll(DESCENDANTS, self.screen.condition(TEXT, DATA_ITEM, LINK, BUTTON))
                    label = ' '.join([row.CurrentName or ''] + [n.CurrentName or '' for n in elements(cells)])
                    if all(certificate_flags(label).values()):
                        rows.append(row)
                        break
                    if role == 'row':
                        break
                row = self.screen.api.RawViewWalker.GetParentElement(row)
        self.certificate_checks.update(expiry_candidates=date_cells, matching_rows=len(rows))
        if len(rows) > 1:
            raise DownloadError('일치하는 인증서가 여러 개입니다. Chrome에서 직접 선택해 주세요.')
        return rows[0] if rows else None

    def certificate_owner_controls(self, row):
        cells = row.FindAll(DESCENDANTS, self.screen.condition(DATA_ITEM, LINK, BUTTON, RADIO, TEXT))
        return [cell for cell in elements(cells) if not cell.CurrentIsOffscreen
                and certificate_flags(cell.CurrentName or '')['owner_matches']]

    def certificate_selected(self, row):
        for node in [row, *self.certificate_owner_controls(row)]:
            selection = self.screen.pattern(node, 'SelectionItem')
            if selection and selection.CurrentIsSelected:
                return True
            if 'selected=true' in compact(node.CurrentAriaProperties).lower().split(';'):
                return True
            legacy = self.screen.pattern(node, 'LegacyIAccessible')
            if legacy and legacy.CurrentState & 2:  # STATE_SYSTEM_SELECTED
                return True
        return False

    def select_certificate(self, row):
        self.screen.guard(self.doc, row, navigation=True)
        if self.certificate_selected(row):
            return
        selection = self.screen.pattern(row, 'SelectionItem')
        if selection:
            selection.Select()
            return
        # Some certificate tables attach the action to the owner cell only.
        for cell in self.certificate_owner_controls(row):
            action = self.screen.pattern(cell, 'SelectionItem')
            if action:
                self.screen.guard(self.doc, cell, navigation=True)
                action.Select()
                return
            invoke = self.screen.pattern(cell, 'Invoke')
            if invoke:
                self.screen.guard(self.doc, cell, navigation=True)
                invoke.Invoke()
                return
        self.screen.invoke(row)

    def certificate_form(self, expected_row):
        row = self.certificate_row()
        if row is None or not self.screen.api.CompareElements(row, expected_row):
            return None
        # Only use a protected edit and a single confirm in the same certificate
        # container. Never type via the keyboard or copy a secret to the clipboard.
        selected = self.certificate_selected(row)
        self.certificate_checks['selected'] = selected
        if not selected:
            return None
        parent = self.screen.api.RawViewWalker.GetParentElement(row)
        while parent and parent.CurrentControlType != DOCUMENT:
            boundary = (parent.CurrentAriaRole in ('dialog','alertdialog')
                        or compact(parent.CurrentName) == '인증서선택창')
            edits = parent.FindAll(DESCENDANTS, self.screen.condition(EDIT))
            fields = [n for n in elements(edits) if n.CurrentIsPassword and not n.CurrentIsOffscreen]
            self.certificate_checks['protected_fields'] = len(fields)
            if fields:
                if len(fields) != 1 or not fields[0].CurrentIsEnabled:
                    return None
                buttons = parent.FindAll(DESCENDANTS, self.screen.condition(BUTTON, LINK))
                submit = [n for n in elements(buttons) if not n.CurrentIsOffscreen
                          and compact(n.CurrentName) == '확인']
                self.certificate_checks['confirm_buttons'] = len(submit)
                if not submit and not boundary:
                    parent = self.screen.api.RawViewWalker.GetParentElement(parent)
                    continue
                if len(submit) != 1:
                    return None
                field = fields[0]
                for node in (row, field, submit[0]):
                    self.screen.guard(self.doc, node)
                value = self.screen.pattern(field, 'Value')
                self.certificate_checks['writable'] = bool(value and not value.CurrentIsReadOnly)
                if not self.certificate_checks['writable']:
                    return None
                return field, value, submit[0]
            if boundary:
                return None
            parent = self.screen.api.RawViewWalker.GetParentElement(parent)
        return None

    def submit_certificate(self, row, secret, check):
        form = self.certificate_form(row)
        if not form:
            raise DownloadError('지정 인증서 또는 입력 화면이 변경되었습니다.')
        field, value, submit = form
        check()
        self.screen.guard(self.doc, field)
        try:
            value.SetValue(secret.take())
            self.certificate_checks['input_sent'] = True
            check()
            verified = self.certificate_form(row)
            if (not verified or not self.screen.api.CompareElements(field, verified[0])
                    or not self.screen.api.CompareElements(submit, verified[2])):
                raise DownloadError('비밀번호 입력 후 인증서 선택 또는 확인 버튼이 변경되었습니다.')
            check()
            self.screen.guard(self.doc, submit)
            if not submit.CurrentIsEnabled:
                raise DownloadError('인증서 확인 버튼이 비활성 상태입니다.')
            self.screen.invoke(submit)
            self.certificate_checks['confirm_sent'] = True
        except Exception:
            try:
                self.screen.guard(self.doc, field)
                value.SetValue('')
            except Exception:
                pass  # The certificate dialog may already have closed.
            raise

    def option_label(self, node):
        """WebSquare may expose the radio's text in a separate accessibility element."""
        if id(node) in self._names:
            return self._names[id(node)]
        label = compact(node.CachedName).lstrip('*＊')
        if not label or label in ('분류', '작성일자', '구분', '종류', '선택', '조회구분', '조회기간', '계산서종류', '발급종류', '계산서구분'):
            linked = node.CurrentLabeledBy
            if linked and linked.CurrentName:
                label = compact(linked.CurrentName)
            else:
                # Only use the directly following label in the same container.
                sibling = self.screen.api.ControlViewWalker.GetNextSiblingElement(node)
                if sibling and sibling.CurrentControlType == TEXT:
                    label = compact(sibling.CurrentName)
        self._names[id(node)] = label
        return label

    def matches(self, name, radio=False):
        if radio:
            pattern = radio_name(name)
            matches = [n for n in self.nodes if n.CachedControlType == RADIO
                       and pattern.fullmatch(self.option_label(n))]
            if not matches:
                matches = [n for n in self.nodes if n.CachedControlType == TAB_ITEM
                           and pattern.fullmatch(compact(n.CachedName))]
        else:
            pattern = control_name(name)
            matches = [n for n in self.nodes if n.CachedControlType in ACTIONS
                       and n.CachedIsEnabled and pattern.fullmatch(n.CachedName or '')]
        visible = [n for n in matches if not n.CachedIsOffscreen]
        # 접힌 메뉴의 숨은 링크를 실행하지 않는다.
        if name in ('나의 메뉴', '합계표 조회', '로그아웃', '로그인', '공동·금융인증', '공동·금융인증서', '하드디스크 이동식'):
            return visible
        return visible or matches

    def find(self, name, radio=False):
        matches = self.matches(name, radio)
        if name == '로그아웃':
            # 로그인 확인용이며 로그아웃 버튼은 누르지 않는다.
            return bool(matches)
        if len(matches) > 1:
            raise DownloadError(f'«{name}» 항목이 여러 개입니다. 조회 화면을 하나만 열어 주세요.')
        return matches[0] if matches else None

    def click(self, name):
        node = self.find(name)
        if not node:
            raise DownloadError(f'«{name}» 버튼을 확인할 수 없습니다.')
        self.screen.guard(self.doc, node, navigation=True)
        if node.CachedControlType in (TAB_ITEM, TREE_ITEM):
            selection = self.screen.pattern(node, 'SelectionItem')
            if selection:
                selection.Select()
                return
        self.screen.invoke(node)

    def confirm_download(self, check):
        return self.screen.confirm_download(self.doc, check)

    def selected(self, name):
        node = self.find(name, True)
        if not node:
            # Some HomeTax builds expose only the unselected option by name.
            # Require a unique, explicit report title and a non-selected peer.
            peers = {'매출':'매입', '매입':'매출', '전자세금계산서':'전자계산서', '전자계산서':'전자세금계산서'}
            if len(self.report_titles) != 1 or name not in peers or name not in next(iter(self.report_titles)):
                return False
            other = self.find(peers[name], True)
            return bool(other and self.selection_state(other) is False)
        return self.selection_state(node) is True

    def selection_state(self, node):
        selection = self.screen.pattern(node, 'SelectionItem')
        if selection and selection.CurrentIsSelected:
            return True
        toggle = self.screen.pattern(node, 'Toggle')
        if toggle:
            return toggle.CurrentToggleState == 1
        props = node.CurrentAriaProperties or ''
        state = re.search(r'(?:^|;)\s*checked=(true|false)(?:;|$)', props, re.I)
        if state:
            return state[1].lower() == 'true'
        legacy = self.screen.pattern(node, 'LegacyIAccessible')
        if legacy:
            return bool(legacy.CurrentState & 0x10)  # STATE_SYSTEM_CHECKED
        return False if selection else None

    def radio(self, name):
        node = self.find(name, True)
        if not node or not node.CachedIsEnabled:
            raise DownloadError(name+' 항목을 선택할 수 없습니다. 조회 조건을 확인하세요.')
        self.screen.guard(self.doc, node)
        selection = self.screen.pattern(node, 'SelectionItem')
        if selection:
            selection.Select()
        else:
            self.screen.invoke(node)

    def period(self, unit):
        pattern = r'(\d{4})년?' if unit == '년' else r'(0?[1-9]|1[0-2])월?'
        matches = [(n, int(m[1])) for n, label in self.period_boxes if (m := re.fullmatch(pattern, label))]
        if not matches:
            return None, None
        visible = [match for match in matches if not match[0].CachedIsOffscreen]
        matches = visible or matches
        if len(matches) != 1:
            raise DownloadError(f'조회 {unit} 선택 목록이 여러 개입니다. 합계표 조회 하나만 열어 주세요.')
        return matches[0]

    def detail_combos(self):
        """Ignore the query form and unrelated sort controls outside the detail toolbar."""
        # The download button can be disabled until details finish loading.
        anchors = [n for n in self.nodes if n.CachedControlType in ACTIONS
                   and control_name('파일내려받기').fullmatch(n.CachedName or '')]
        visible = [n for n in anchors if not n.CachedIsOffscreen]
        anchors = visible or anchors
        if len(anchors) != 1:
            return []
        active = False
        boxes = []
        values = {id(n): value for n, value in self.combos}
        for node in self.nodes:
            if node is anchors[0]:
                active = True
            elif active:
                if node.CachedControlType in (BUTTON, LINK) and compact(node.CachedName) == '확인':
                    break
                if id(node) in values:
                    boxes.append((node, values[id(node)]))
        return boxes

    def partner_sort(self):
        boxes = self.detail_combos()
        candidates = [(node, label) for node, label in boxes if label in PARTNER_SORTS]
        # Chrome can expose an internal value instead of the rendered text.
        # Only inspect the sort key in the known key / direction / page-size row.
        if (not candidates and len(boxes) == 3 and boxes[1][1] in ('오름차순', '내림차순')
                and re.fullmatch(r'[0-9]+(?:건)?', boxes[2][1])):
            node = boxes[0][0]
            options = node.FindAll(DESCENDANTS, self.screen.condition(ITEM, MENU_ITEM))
            selected, labels = [], []
            for option in elements(options):
                label = compact(option.CurrentName)
                labels.append(label)
                if label in PARTNER_SORTS:
                    selection = self.screen.pattern(option, 'SelectionItem')
                    if selection and selection.CurrentIsSelected:
                        selected.append(label)
            if len(selected) == 1:
                candidates.append((node, selected[0]))
            elif not selected:
                # The accessible name may identify the key, but is never
                # sufficient proof of a successful registration-number sort.
                name = compact(node.CachedName)
                if name in PARTNER_NAMES:
                    candidates.append((node, name))
                elif len(labels) == 2 and set(labels) & PARTNER_NAMES and set(labels) & PARTNER_NUMBERS:
                    # Identify the two-choice control, never infer which option is selected.
                    candidates.append((node, None))
        if len(candidates) > 1:
            raise DownloadError('거래처 정렬 목록이 여러 개입니다. 명세 화면 하나만 열어 주세요.')
        return candidates[0] if candidates else (None, None)

    def choose_registration(self):
        node, label = self.partner_sort()
        if node is None:
            raise DownloadError('거래처 정렬 목록이 없습니다.')
        if label not in PARTNER_NUMBERS:
            self.choose_option(node, PARTNER_NUMBERS.__contains__, '거래처등록번호', registration=True)

    def sort_confirmation(self):
        # The sort bar has direction and page-size combos between the sort key
        # and its Apply button. Never accept an unrelated confirmation dialog.
        node, label = self.partner_sort()
        if label not in PARTNER_NUMBERS:
            return None
        after_sort = False
        for item in self.nodes:
            if item is node:
                after_sort = True
            elif after_sort and item.CachedControlType in (BUTTON, LINK):
                if (item.CachedIsEnabled and compact(item.CachedName) == '확인'
                        and self.find('확인') is item):
                    return item
                break
        return None

    def choose(self, unit, number):
        node, current = self.period(unit)
        if node is None:
            raise DownloadError(f'조회 {unit} 선택 목록이 없습니다.')
        if current == number:
            return
        self.choose_option(node, lambda label:label.rstrip(unit).lstrip('0') == str(number), f'{number}{unit}')

    def choose_option(self, node, matches, description, *, registration=False):
        self.screen.guard(self.doc, node)
        # Chrome can expose the list items even when the select is collapsed.
        # Opening a native picker can replace those nodes asynchronously.
        def choices():
            options = node.FindAll(DESCENDANTS, self.screen.condition(ITEM, MENU_ITEM))
            return [n for n in elements(options) if matches(compact(n.CurrentName))]

        found = choices()
        if not found:
            expand = self.screen.pattern(node, 'ExpandCollapse')
            if expand:
                if expand.CurrentExpandCollapseState == 0:
                    expand.Expand()
                for _ in range(8):
                    time.sleep(.1)
                    found = choices()
                    if found:
                        break
        if registration and not found:
            raise RegistrationOptionPending('거래처등록번호 항목이 아직 표시되지 않았습니다.')
        if len(found) != 1:
            raise DownloadError(f'Chrome에서 {description} 항목을 직접 선택한 뒤 다시 시작하세요.')
        option = found[0]
        self.screen.guard(self.doc, option)
        selection = self.screen.pattern(option, 'SelectionItem')
        if selection:
            selection.Select()
        else:
            self.screen.invoke(option)
