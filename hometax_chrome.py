"""사용 중인 Chrome 새 탭 또는 로그인된 홈택스에서 합계표 4종 받기."""
import os
import json
from pathlib import Path
import re
import shutil
import time
from contextlib import closing
from dataclasses import dataclass
from itertools import islice

from hometax_controls import PARTNER_NUMBERS
from hometax_download import DownloadBatch, DownloadError, period_visible, validate_excel
from hometax_desktop import (DetachedControl, DocumentPending, MultipleHomeTaxWindows,
                             RegistrationOptionPending, TabInactive, UnverifiedFrame,
                             compact, desktop)
from verifier import excel_rows

EXCEL = {'.xls', '.xlsx', '.xlsm'}
POPUP = '내려받기파일종류선택'


class PasswordCancelled(DownloadError):
    """User cancellation must not enter the manual login wait."""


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


@dataclass(frozen=True)
class ChromeOriginal:
    path: Path
    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int

    @classmethod
    def capture(cls, path):
        if path.is_symlink() or not path.is_file():
            raise DownloadError('일반 파일이 아닌 다운로드는 사용할 수 없습니다.')
        stat = path.stat()
        return cls(path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

    def finish_move(self, target):
        """Only retire the new Chrome file after a byte-for-byte verified monthly save."""
        # Windows may hold the first download open for a few seconds. Recheck
        # both files from scratch on every retry, including after a failed unlink.
        for delay in (0, .25, .5, 1, 1.5, 2):
            if delay:
                time.sleep(delay)
            try:
                if (self != self.capture(self.path) or target.is_symlink()
                        or not target.is_file() or self.path.samefile(target)):
                    return False
                saved = self.capture(target)
                with self.path.open('rb') as src, target.open('rb') as dst:
                    while chunk := src.read(1024 * 1024):
                        if dst.read(len(chunk)) != chunk:
                            return False
                    if dst.read(1):
                        return False
                if saved != self.capture(target) or self != self.capture(self.path):
                    return False
                self.path.unlink()
                return True
            except OSError as exc:
                if isinstance(exc, PermissionError) or getattr(exc, 'winerror', None) in (32, 33):
                    continue
                return False
            except DownloadError:
                return False
        return False


def receive(folder, before, staging, kind, check, timeout=100, *, confirm=None):
    deadline = time.monotonic()+timeout
    confirm_until = time.monotonic()+15
    previous = None
    while time.monotonic() < deadline:
        check()
        new = snapshot(folder) - before
        if new or time.monotonic() >= confirm_until:
            confirm = None
        if confirm:
            try:
                if confirm(check):
                    confirm = None
            except Exception as exc:
                # The user may already have closed the native dialog.
                if getattr(exc, 'hresult', None) not in (-2147220991, -2147417848):
                    raise
                confirm = None
        files = [p for p in new if p.suffix.lower() in EXCEL]
        if len(files) > 1:
            raise DownloadError('새 Excel 파일이 여러 개입니다. 다른 내려받기를 마치고 다시 시도하세요.')
        if len(new) == len(files) == 1:
            source = files[0]
            original = ChromeOriginal.capture(source)
            if original.size and previous == original:
                target = staging/(kind + source.suffix.lower())
                with source.open('rb') as src, target.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
                if (original != ChromeOriginal.capture(source)
                        or snapshot(folder)-before != {source}):
                    raise DownloadError('다운로드 파일이 변경되었습니다. Chrome에서 파일을 확인하세요.')
                return target, original
            previous = original
        else:
            previous = None
        time.sleep(.4)
    raise DownloadError('새 파일을 찾지 못했습니다. Chrome의 파일 수신 확인창과 여러 파일 다운로드 권한, 원본 저장 위치를 확인하세요.')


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
    def __init__(self, screen, folder, stop, progress, *, request_password=None):
        super().__init__(stop, progress)
        self.screen = screen
        self.folder = Path(folder)
        self.mode = '자동 확인'
        self.request_password = request_password
        self.login_stage = None
        self.certificate_status = None
        self.certificate_checks = {}
        self.frame_issue = None
        self.started = False
        self.last_page = None
        self.sort_status = None

    def save_diagnostic(self, folder, error):
        # 단계와 개수, 확인 여부만 기록한다. 인증서 정보나 입력값은 저장하지 않는다.
        try:
            info = {'stage': self.stage, 'error': type(error).__name__,
                    'mode': self.mode}
            discovery = getattr(self.screen, 'discovery', None)
            if isinstance(discovery, dict):
                info['chrome'] = discovery
            if self.login_stage:
                info['login_stage'] = self.login_stage
            if self.certificate_status:
                info['certificate_status'] = self.certificate_status
            if self.certificate_checks:
                info['certificate_checks'] = self.certificate_checks
            if self.frame_issue:
                info['certificate_frame'] = self.frame_issue
            if self.sort_status:
                info['partner_sort'] = self.sort_status
            if self.last_page is not None:
                info['buttons'] = {name: len(self.last_page.matches(name)) for name in
                                   ('로그인', '공동·금융인증', '공동·금융인증서', '로그아웃', '나의 메뉴',
                                    '합계표 조회', '조회', '명세서 조회', '확인', '파일내려받기', '엑셀')}
                info['options'] = {name: len(self.last_page.matches(name, True)) for name in
                                   ('전자세금계산서', '전자계산서', '매입', '매출', '월별')}
                info['combos'] = len(self.last_page.combos)
            target = Path(folder)/'화면진단.json'
            target.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
            return target
        except Exception:
            return None

    def wait(self, condition, hint, timeout=20, *, login=False):
        deadline = time.monotonic()+timeout
        paused = False
        while True:
            self.check()
            try:
                self.last_page = page = self.screen.read(login=True) if login else self.screen.read()
                if paused:
                    self.progress(self.stage+'…')
                    paused = False
                if page is not None and condition(page):
                    self.check()
                    return page
            except TabInactive:
                if not login:
                    raise
                if not paused:
                    self.progress('로그인 대기 중 · 처음 열었던 홈택스 탭으로 돌아오면 계속합니다.')
                    paused = True
                if time.monotonic() >= deadline:
                    raise DownloadError('처음 열었던 홈택스 탭을 다시 확인할 수 없습니다. 해당 탭에서 로그인 후 다시 시도하세요.')
            except DocumentPending:
                if time.monotonic() >= deadline:
                    raise DownloadError('선택한 홈택스 탭의 화면 갱신이 끝나지 않았습니다. '+hint)
            except Exception as exc:
                # 화면 전환 중 사라진 접근성 요소는 읽기만 다시 시도한다.
                if getattr(exc, 'hresult', None) not in (-2147220991, -2147417848):
                    raise
            if time.monotonic() >= deadline:
                raise DownloadError(hint)
            time.sleep(.8 if login else .25)

    @staticmethod
    def form(page):
        # A missing label in the other direction must not block the current report.
        # Each requested option is still verified immediately before submitting.
        return (POPUP not in compact(page.text) and page.find('월별', True)
                and (page.find('매입', True) or page.find('매출', True))
                and page.find('조회'))

    def prepare_certificate(self):
        """Check the certificate and protected field before requesting any password."""
        actions = ('하드디스크 이동식', '공동·금융인증서', '공동·금융인증', '로그인')
        remaining = actions
        refreshed = False
        frame_attempts = 0
        self.certificate_status = 'searching'
        self.step('홈택스 로그인 및 공동인증서 확인')
        while True:
            def ready(page):
                return (page.find('로그아웃') or page.certificate_row() is not None
                        or any(page.find(name) for name in remaining))
            page = self.wait(ready, '로그인 메뉴 또는 지정 인증서를 찾지 못했습니다.', 15, login=True)
            if page.find('로그아웃'):
                return
            row = page.certificate_row()
            try:
                if row is not None:
                    self.certificate_status = 'matched'
                    self.step('지정 공동인증서 선택')
                    page.select_certificate(row)
                    break
                name = next(name for name in remaining if page.find(name))
                if not frame_attempts:
                    self.step(name+' 열기')
                page.click(name)
            except UnverifiedFrame as exc:
                # A guard failed before dispatch. Only re-read while Chrome is
                # still resolving a document, never accept an unrelated origin.
                if exc.reason == 'other_origin' or frame_attempts >= 10:
                    raise
                if not frame_attempts:
                    self.step('인증서 저장 위치 확인 및 지정 공동인증서 찾기')
                self.certificate_status = 'row_unverified' if row is not None else 'storage_unverified'
                frame_attempts += 1
                time.sleep(.8)
                continue
            except DetachedControl:
                if refreshed:
                    raise
                refreshed = True
                continue
            refreshed = False
            remaining = actions[:actions.index(name)]
            if name in ('공동·금융인증서','하드디스크 이동식'):
                self.certificate_status = 'searching'
                self.step('지정 공동인증서 찾기')

        self.certificate_status = 'checking_selection'
        self.step('공동인증서 선택 및 비밀번호 입력칸 확인')
        retries = 0
        def verified(page):
            nonlocal retries
            if page.find('로그아웃'):
                return True
            try:
                return page.certificate_form(row)
            except UnverifiedFrame as exc:
                if exc.reason == 'other_origin' or retries >= 5:
                    raise
                retries += 1
                return False
        page = self.wait(verified, '인증서 선택 또는 비밀번호 입력칸을 확인할 수 없습니다.', 8, login=True)
        if page.find('로그아웃'):
            return
        return row

    def connect(self):
        self.step('열린 Chrome에서 홈택스 확인')
        deadline = time.monotonic()+60
        while True:
            self.check()
            try:
                attached = self.screen.select_window()
                break
            except MultipleHomeTaxWindows as exc:
                if time.monotonic() >= deadline:
                    raise
                if self.stage != str(exc):
                    self.step(str(exc))
                time.sleep(.5)
        self.mode = '기존 탭' if attached else '새 탭'
        if not attached:
            self.step('Chrome 새 탭에서 홈택스 여는 중')
            self.screen.open_home(self.check)

    @staticmethod
    def session_active(page):
        return bool(page.find('로그아웃') or (
            getattr(page, 'report_titles', None) and not page.find('로그인')
            and SignedInDownloader.form(page)))

    def ensure_login(self):
        self.step('홈택스 로그인 상태 확인')
        # Login can appear briefly while HomeTax restores a session. Require
        # a second reading before opening a password dialog. Unknown is not logout.
        logged_out = False
        def known_state(page):
            nonlocal logged_out
            if self.session_active(page):
                return True
            login = any(page.find(label) for label in ('로그인','공동·금융인증','공동·금융인증서','하드디스크 이동식'))
            confirmed = login and logged_out
            logged_out = login
            return confirmed

        page = self.wait(known_state, '로그인 상태를 확인하지 못했습니다. 홈택스 첫 화면을 열어 주세요.',
                         30, login=True)
        if self.session_active(page):
            return
        secret = None
        message = '로그인 확인 중 · 추가 인증이나 사업자 선택이 필요하면 Chrome에서 완료하세요'
        try:
            self.check()
            row = self.prepare_certificate()
            if row is None:  # Chrome completed login while the chooser was loading.
                return
            self.certificate_status = 'ready'
            self.step('인증서 확인 완료 · Work Space에서 비밀번호를 입력하세요')
            secret = self.request_password() if self.request_password else None
            if secret is None:
                raise PasswordCancelled('공동인증서 로그인을 취소했습니다.')
            self.check()
            # The user may have changed tabs or certificates during the prompt.
            # Read the original tab again. submit_certificate rechecks the row,
            # frame and protected edit just before sending the single-use value.
            self.last_page = page = self.screen.read(login=True)
            if page is None:
                raise DownloadError('인증서 창이 변경되었습니다.')
            if self.session_active(page):
                return
            self.certificate_status = 'submitting'
            self.step('지정 공동인증서 비밀번호 입력 및 로그인')
            page.submit_certificate(row, secret, self.check)
            self.certificate_status = 'submitted'
        except PasswordCancelled:
            raise
        except UnverifiedFrame as exc:
            self.check()
            self.login_stage = self.stage
            self.frame_issue = exc.reason
            message = ('Chrome에서 직접 로그인해 주세요. 인증서 창의 출처를 확인할 수 없습니다. '
                       '홈택스에서 인증서를 선택하고 비밀번호 입력 후 확인을 누르면 자동으로 이어집니다. (최대 5분)')
        except TabInactive:
            self.check()
            self.login_stage = self.stage
            message = '처음 열었던 홈택스 탭으로 돌아가 직접 로그인해 주세요. 로그인 후 자동으로 이어집니다. (최대 5분)'
        except DownloadError as exc:
            self.check()
            self.login_stage = self.stage
            message = f'{self.stage} 중 {exc} Chrome에서 직접 로그인하면 이어서 받습니다'
        except Exception:
            # Do not expose UIA arguments or retry a password.
            self.login_stage = self.stage
            message = f'{self.stage} 중 자동 입력이 중단되었습니다. Chrome에서 직접 로그인하면 이어서 받습니다'
        finally:
            if secret is not None:
                secret.clear()
            # Keep the last certificate checks even if a later login poll replaces the page.
            checks = getattr(self.last_page, 'certificate_checks', None)
            if isinstance(checks, dict):
                self.certificate_checks = {k:v for k,v in checks.items() if type(v) in (int,bool)}
        self.step(message)
        self.wait(self.session_active, '로그인 대기 시간이 지났습니다. 로그인 후 다시 시작하세요.',
                  300, login=True)

    def navigate(self):
        if self.started:
            self.wait(self.form, '홈택스 합계표 조회 화면을 확인하세요.')
            return
        self.connect()
        self.ensure_login()
        hint = '홈택스에서 합계표 조회를 직접 열어 주세요. 열리면 자동으로 계속합니다.'
        for name in ('나의 메뉴', '합계표 조회'):
            self.step(name+' 확인 · '+hint)
            page = self.wait(lambda p:self.form(p) or p.find('합계표 조회') or (name=='나의 메뉴' and p.find(name)), hint, 30)
            if self.form(page):
                break
            if name == '나의 메뉴' and page.find('합계표 조회'):
                continue
            self.step(name+' 열기')
            page.click(name)
        self.step('합계표 화면 대기')
        self.wait(self.form, '홈택스에서 합계표 조회 화면을 확인한 뒤 다시 시도하세요.', 30)
        self.started = True

    def sort_purchases(self, kind):
        self.step(kind+' 거래처 정렬 목록 찾기')
        self.sort_status = 'looking_for_dropdown'
        for attempt in range(3):
            page = self.wait(lambda p:p.partner_sort()[0] is not None,
                             '매입 명세의 거래처상호 또는 거래처등록번호 목록을 확인하세요.')
            self.step(kind+' 거래처등록번호 선택')
            self.sort_status = 'selecting_option'
            try:
                page.choose_registration()
                break
            except (DetachedControl, RegistrationOptionPending) as exc:
                # Only retry failures before dispatch. A refreshed detail grid
                # can replace the dropdown while Chrome is opening it.
                self.sort_status = 'detached' if isinstance(exc, DetachedControl) else 'options_missing'
                if attempt == 2:
                    raise DownloadError('명세 정렬 목록의 거래처등록번호를 선택할 수 없습니다.') from exc
                time.sleep(.25)
        self.step(kind+' 거래처등록번호 선택 결과 확인')
        self.sort_status = 'verifying_selection'
        self.wait(lambda p:p.partner_sort()[1] in PARTNER_NUMBERS,
                  '정렬 목록이 거래처등록번호로 변경되지 않았습니다.')
        self.step(kind+' 거래처등록번호 정렬 확인')
        self.sort_status = 'looking_for_confirmation'
        page = self.wait(lambda p:p.sort_confirmation(), '정렬 목록 옆의 확인 버튼을 확인하세요.')
        self.sort_status = 'confirming'
        page.click('확인')
        self.sort_status = None

    def download_one(self, year, month, kind, staging):
        self.navigate()
        labels = ('전자세금계산서' if '세금' in kind else '전자계산서', kind[:2], '월별')
        self.step(kind+' 조회 조건 설정')
        for label in labels:
            self.step(kind+' · '+label+' 선택')
            hint = '화면에서 '+label+' 항목을 찾지 못했습니다.'
            page = self.wait(lambda p:p.find(label, True) or p.selected(label), hint)
            if not page.selected(label):
                page.radio(label)
                self.wait(lambda p:p.selected(label), label+' 선택 상태를 확인할 수 없습니다.')
        for unit, number in (('년', year), ('월', month)):
            self.step(kind+f' · {number}{unit} 선택')
            page = self.wait(lambda p:p.period(unit)[1] is not None, f'{number}{unit} 선택 목록을 확인하세요.')
            page.choose(unit, number)
            self.wait(lambda p:p.period(unit)[1] == number, f'{number}{unit}을 선택할 수 없습니다.')
        def matches(page):
            return (all(page.selected(label) for label in labels) and page.period('년')[1] == year
                    and page.period('월')[1] == month)
        self.step(kind+' 조회')
        self.wait(matches, '조회 조건을 확인하세요.').click('조회')
        self.step(kind+' 거래기간 확인')
        page = self.wait(lambda p:period_visible(p.text, year, month) and matches(p)
                         and p.find('명세서 조회'),
                         '선택한 거래기간과 명세서 조회 버튼을 확인할 수 없습니다.', 30)
        self.step(kind+' 명세서 조회')
        page.click('명세서 조회')
        if kind.startswith('매입'):
            self.sort_purchases(kind)
        self.step(kind+' 파일내려받기 버튼 대기')
        page = self.wait(lambda p:p.find('파일내려받기') and
                         (kind.startswith('매출') or p.partner_sort()[1] in PARTNER_NUMBERS),
                         '명세서 정렬과 파일내려받기 버튼을 확인하세요.')
        self.step(kind+' 파일내려받기')
        page.click('파일내려받기')
        self.step(kind+' 파일 종류 선택 창 대기')
        page = self.wait(lambda p:POPUP in compact(p.text) and p.find('엑셀'),
                         '파일 종류 선택 창을 확인하세요.')
        self.step(kind+' 엑셀 다운로드 범위 확인')
        total = popup_total(page)
        self.step(kind+' 엑셀 받기')
        before = snapshot(self.folder)
        if any(p.suffix.lower()=='.crdownload' for p in before):
            raise DownloadError('진행 중인 Chrome 다운로드를 마친 뒤 다시 시도하세요.')
        self.check()
        page.click('엑셀')
        self.step(kind+' 파일 수신 대기 · 확인창이 남아 있거나 여러 파일 권한 요청이 뜨면 Chrome에서 직접 확인하세요')
        target, original = receive(self.folder, before, staging, kind, self.check,
                                   confirm=page.confirm_download)
        self.step(kind+' 자료 검증')
        verify_report(target, original.path.stem, kind, total, year, month)
        return target, original

    def close_download_popup(self):
        page = self.wait(lambda p:True, '내려받기 창을 확인하세요.', 8)
        if POPUP in compact(page.text) and page.find('엑셀'):
            page.click('취소')


def download_signed_in(root, year, month, folder, stop, progress, *, request_password):
    if not Path(folder).is_dir():
        raise DownloadError('기본 다운로드 폴더가 없습니다. ‘Chrome 원본 위치 변경’에서 Chrome이 파일을 받는 폴더를 지정하세요.')
    with desktop() as screen:
        return SignedInDownloader(screen, folder, stop, progress, request_password=request_password).run(root, year, month)
