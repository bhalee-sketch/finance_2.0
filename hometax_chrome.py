"""사용자가 이미 로그인한 Chrome에서 합계표 4종 받기. 브라우저 설정은 변경하지 않는다."""
import os
from pathlib import Path
import re
import shutil
import time
from contextlib import closing
from itertools import islice

from hometax_download import DownloadBatch, DownloadError, period_visible, validate_excel
from hometax_desktop import compact, desktop
from verifier import excel_rows

EXCEL = {'.xls', '.xlsx', '.xlsm'}
POPUP = '내려받기파일종류선택'


def downloads_folder():
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
                path, _ = winreg.QueryValueEx(key, '{374DE290-123F-4565-9164-39C4925E467B}')
                return Path(os.path.expandvars(path))
        except OSError:
            pass
    return Path.home()/'Downloads'


def snapshot(folder):
    return {p for p in folder.iterdir() if p.suffix.lower() in EXCEL | {'.crdownload'}}


def receive(folder, before, staging, kind, check, timeout=100):
    deadline = time.monotonic()+timeout
    previous = None
    while time.monotonic() < deadline:
        check()
        new = snapshot(folder) - before
        files = [p for p in new if p.suffix.lower() in EXCEL]
        if len(files) > 1:
            raise DownloadError('새 Excel 파일이 여러 개입니다. 다른 내려받기를 마치고 다시 시도하세요.')
        if len(new) == len(files) == 1:
            source = files[0]
            if source.is_symlink() or not source.is_file():
                raise DownloadError('일반 파일이 아닌 다운로드는 사용할 수 없습니다.')
            stat = source.stat()
            signature = (source, stat.st_size, stat.st_mtime_ns, stat.st_ino)
            if stat.st_size and previous == signature:
                target = staging/(kind + source.suffix.lower())
                with source.open('rb') as src, target.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
                stat = source.stat()
                if (signature != (source, stat.st_size, stat.st_mtime_ns, stat.st_ino)
                        or snapshot(folder)-before != {source}):
                    raise DownloadError('다운로드 파일이 변경되었습니다. Chrome에서 파일을 확인하세요.')
                return target, source.stem
            previous = signature
        else:
            previous = None
        time.sleep(.4)
    raise DownloadError('새 파일을 확인하지 못했습니다. Chrome 다운로드 폴더와 저장 확인창을 확인하세요.')


def verify_report(path, original_name, kind, total, year, month):
    if validate_excel(path, kind) != total:
        raise DownloadError('Excel 명세 행 수와 홈택스 검색 건수가 다릅니다.')
    with closing(excel_rows(path, 1)) as rows:
        heading = compact(' '.join(str(cell or '') for row in islice(rows, 8) for cell in row))
        headers = next(rows)
    if '세금' not in kind and len(headers)>5 and '세액' in compact(str(headers[5])):
        raise DownloadError('계산서에 세액 열이 있습니다. 자료 종류를 확인하세요.')
    title = compact(original_name) + heading
    side = kind[:2]
    sides = {s for s in ('매입','매출') if s in title}
    if sides != {side}:
        raise DownloadError('파일명 또는 머리글에서 매입·매출 구분을 확인할 수 없습니다.')
    if ('세금' in kind and '전자계산서' in title) or ('세금' not in kind and '세금계산서' in title):
        raise DownloadError('내려받은 계산서 종류가 조회 조건과 다릅니다.')
    if '거래기간' in heading and not period_visible(heading, year, month):
        raise DownloadError('파일의 거래기간을 확인할 수 없습니다.')


def popup_total(page):
    text = compact(page.text)
    count = re.search(r'검색총건수[:：]?([\d,]+)', text)
    if not count:
        raise DownloadError('다운로드 대상 건수를 확인할 수 없습니다.')
    total = int(count[1].replace(',', ''))
    if not total:
        raise DownloadError('조회 결과가 0건입니다. 검증 파일을 만들지 않았습니다.')
    ranges = [int(m[1].replace(',', '')) for _, label in page.combos
              if (m := re.fullmatch(r'1[~～-]([\d,]+)', label))]
    if ranges != [total]:
        raise DownloadError('다운로드 범위가 전체 건수와 다릅니다. 분할 자료는 직접 확인하세요.')
    return total


class SignedInDownloader(DownloadBatch):
    def __init__(self, screen, folder, stop, progress):
        super().__init__(stop, progress)
        self.screen = screen
        self.folder = Path(folder)
        self.started = False

    def wait(self, condition, hint, timeout=20):
        deadline = time.monotonic() + timeout
        while True:
            self.check()
            page = self.screen.read()
            if condition(page):
                self.check()
                return page
            if time.monotonic() >= deadline:
                raise DownloadError(hint)
            time.sleep(.25)

    def navigate(self):
        if not self.started:
            self.step('로그인된 홈택스 확인')
            self.screen.select_window()
            page = self.wait(lambda p:p.find('로그아웃'), '홈택스 로그인과 대상 사업자를 확인하세요.', 6)
            if not page.find('월별', True):
                for name in ('나의 메뉴','합계표 조회'):
                    self.step(name)
                    page = self.wait(lambda p:p.find(name), '홈택스에서 나의 메뉴 → 합계표 조회를 열고 다시 시도하세요.')
                    page.click(name)
            self.started = True
        self.wait(lambda p:p.find('월별', True) and p.find('조회') and POPUP not in compact(p.text),
                  '홈택스 합계표 조회 화면을 확인하세요.')

    def download_one(self, year, month, kind, staging):
        self.navigate()
        labels = ('전자세금계산서' if '세금' in kind else '전자계산서', kind[:2], '월별')
        self.step(kind+' 조회 조건 설정')
        for label in labels:
            hint = label+' 선택을 확인해 주세요.'
            page = self.wait(lambda p:p.find(label, True), hint)
            if not page.selected(label):
                page.radio(label)
                self.wait(lambda p:p.selected(label), hint)
        for unit, number in (('년', year), ('월', month)):
            self.check()
            self.screen.read().choose(unit, number)
            self.wait(lambda p:p.period(unit)[1] == number, f'{number}{unit}을 선택할 수 없습니다.')
        def matches(page):
            return (all(page.selected(label) for label in labels) and page.period('년')[1] == year
                    and page.period('월')[1] == month)
        self.step(kind+' 조회')
        self.wait(matches, '조회 조건을 확인하세요.').click('조회')
        self.step(kind+' 거래기간 확인')
        page = self.wait(lambda p:p.find('명세서 조회') and period_visible(p.text, year, month) and matches(p),
                         '선택한 거래기간과 명세서 조회 버튼을 확인할 수 없습니다.', 30)
        page.click('명세서 조회')
        self.step(kind+' 명세서 조회')
        self.wait(lambda p:p.find('파일내려받기'), '파일내려받기 버튼을 확인하세요.').click('파일내려받기')
        page = self.wait(lambda p:POPUP in compact(p.text) and p.find('엑셀'),
                         '파일 종류 선택 창을 확인하세요.')
        total = popup_total(page)
        self.step(kind+' 엑셀 받기 · Chrome 확인창이 뜨면 직접 확인하세요')
        before = snapshot(self.folder)
        if any(p.suffix.lower()=='.crdownload' for p in before):
            raise DownloadError('진행 중인 Chrome 다운로드를 마친 뒤 다시 시도하세요.')
        self.check()
        page.click('엑셀')
        target, original_name = receive(self.folder, before, staging, kind, self.check)
        self.step(kind+' 자료 검증')
        verify_report(target, original_name, kind, total, year, month)
        return target

    def close_download_popup(self):
        page = self.screen.read()
        if POPUP in compact(page.text) and page.find('엑셀'):
            page.click('취소')


def download_signed_in(root, year, month, folder, stop, progress):
    if not Path(folder).is_dir():
        raise DownloadError('Chrome에 설정된 다운로드 폴더를 선택하세요.')
    with desktop() as screen:
        return SignedInDownloader(screen, folder, stop, progress).run(root, year, month)
