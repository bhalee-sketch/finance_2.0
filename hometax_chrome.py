"""Use a Chrome-approved connection, scoped to one HomeTax tab and its popups."""
import shutil
import time
from pathlib import Path

from hometax_download import DownloadError, is_hometax


class HometaxTabs:
    """Expose just the chosen tab and windows it opened to the automation."""
    def __init__(self, context, root):
        self.context = context
        self.root = root
        self._pages = [root]
        self._listeners = []
        self._watch(root)
        for page in context.pages:
            if page is root or not is_hometax(page.url):
                continue
            opener = page.opener()
            while opener is not None and is_hometax(opener.url):
                if opener is root:
                    self._add(page)
                    break
                opener = opener.opener()

    def _watch(self, page):
        page.on('popup', self._add)

    def _add(self, page):
        if page in self._pages or (page.url != 'about:blank' and not is_hometax(page.url)):
            return
        self._pages.append(page)
        self._watch(page)
        for listener in self._listeners:
            listener(page)

    @property
    def pages(self):
        return [page for page in self._pages if not page.is_closed()]

    def on(self, event, listener):
        assert event == 'page'
        self._listeners.append(listener)

    def new_cdp_session(self, page):
        return self.context.new_cdp_session(page)


def connect_current(chromium):
    # Chrome displays its own permission prompt. Never read or copy a profile.
    try:
        return chromium.connect_over_cdp('remote-debugging://chrome', no_defaults=True, timeout=30000)
    except Exception:
        raise DownloadError('현재 Chrome에 연결하지 못했습니다. chrome://inspect/#remote-debugging 에서 '
                            '원격 디버깅을 켜고 연결을 허용하거나, 현재 Chrome 사용을 해제하세요.') from None


def choose_hometax_tab(browser):
    if not browser.contexts:
        raise DownloadError('연결된 Chrome 프로필을 확인할 수 없습니다.')
    context = browser.contexts[0]
    pages = [p for p in context.pages if not p.is_closed() and is_hometax(p.url)]
    roots = [p for p in pages if p.opener() not in pages]
    if len(roots) > 1:
        raise DownloadError('홈택스 탭이 여러 개입니다. 작업할 홈택스 탭 하나만 남기고 다시 연결하세요.')
    root = roots[0] if roots else context.new_page()
    root.bring_to_front()
    return HometaxTabs(context, root)


def _frame_ids(context):
    def trusted(tree):
        frame = tree['frame']
        if is_hometax(frame['url']):
            yield frame['id']
            for child in tree.get('childFrames', ()):
                yield from trusted(child)

    ids = set()
    for page in context.pages:
        if not is_hometax(page.url):
            continue
        session = context.new_cdp_session(page)
        try:
            ids.update(trusted(session.send('Page.getFrameTree')['frameTree']))
        finally:
            session.detach()
    return ids


def receive_current_download(downloader, button, staging, kind):
    """Keep Chrome's download destination. Only copy this HomeTax request's completed file."""
    context = downloader.context
    frames = _frame_ids(context)
    if not frames:
        raise DownloadError('다운로드할 홈택스 화면을 확인하지 못했습니다.')
    session = context.context.browser.new_browser_cdp_session()
    started = set()
    finished = {}

    def begin(event):
        if event['frameId'] in frames and is_hometax(event['url'].removeprefix('blob:')):
            started.add(event['guid'])

    def progress(event):
        if event['guid'] in started and event['state'] in ('completed', 'canceled'):
            finished[event['guid']] = event

    try:
        session.on('Browser.downloadWillBegin', begin)
        session.on('Browser.downloadProgress', progress)
        session.send('Browser.setDownloadBehavior', {'behavior':'default', 'eventsEnabled':True})
        downloader.check()
        downloader.click(button)
        deadline = time.monotonic() + 90
        while not finished:
            if time.monotonic() >= deadline:
                raise DownloadError('Chrome 다운로드 완료를 확인하지 못했습니다. 다운로드 목록과 저장 확인창을 확인하세요.')
            downloader.pause()
        if len(started) != 1:
            raise DownloadError('홈택스 다운로드가 여러 건입니다. 파일을 직접 확인하세요.')
        event = next(iter(finished.values()))
        if event['state'] != 'completed' or not event.get('filePath'):
            raise DownloadError('Chrome에서 저장한 파일 경로를 확인하지 못했습니다. 다운로드 목록을 확인하세요.')
        source = Path(event['filePath'])
        if not source.is_absolute() or source.suffix.lower() not in ('.xls', '.xlsx', '.xlsm') or not source.is_file():
            raise DownloadError('다운로드된 Excel 파일을 확인하지 못했습니다.')
        target = Path(staging) / (kind + source.suffix.lower())
        shutil.copyfile(source, target)
        return target
    finally:
        session.detach()
