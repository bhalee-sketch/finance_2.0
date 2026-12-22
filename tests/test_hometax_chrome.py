from unittest.mock import Mock

import pytest

import threading
from openpyxl import Workbook
import hometax_chrome as ht
from hometax_desktop import ChromeScreen
from verifier import KINDS
from hometax_download import BrowserDownloader, DownloadError, HOME
from hometax_login import CertificateLogin, OneTimePassword
from hometax_window import notice_text


def page(url=HOME, parent=None):
    result = Mock(url=url)
    result.opener.return_value = parent
    result.is_closed.return_value = False
    return result


def test_only_recognized_public_information_can_close():
    assert notice_text('공지 사항')
    assert notice_text('시스템 점검 안내')
    for text in ('확인', '로그인', '공지사항 비밀번호', '이벤트 안내 개인정보 동의', '인증서 오늘 하루 열지 않기',
                 '공지사항 엑셀 다운로드', '공지사항 사업자 선택', '세션 연장 공지사항'):
        assert not notice_text(text)
    downloader = BrowserDownloader(Mock(pages=[]))
    dialog = Mock(type='alert',message='서비스 이용 안내')
    downloader.dialog(dialog,page('https://example.org'))
    dialog.accept.assert_not_called()
    downloader.dialog(dialog,page())
    dialog.accept.assert_called_once()
    dialog.type='confirm'
    downloader.dialog(dialog,page())
    dialog.accept.assert_called_once()
    dialog.dismiss.assert_not_called()


def test_logged_in_does_not_reenter_password():
    downloader = Mock()
    login = CertificateLogin(downloader)
    login.logged_in = Mock(return_value=True)
    secret = OneTimePassword('for-test')
    login.run(secret)
    assert secret.take() == ''
    downloader.click.assert_not_called()


def workbook(path, kind, period='2026.11.01 ~ 2026.11.30'):
    wb = Workbook()
    sheet = wb.active
    sheet['A1'] = kind
    sheet['A2'] = '거래기간 '+period
    sheet['B9'], sheet['C9'], sheet['E9'] = '등록번호', '상호', '공급가액'
    if '세금' in kind:
        sheet['F9'], sheet['G9'] = '세액', '합계'
    sheet.append([None, '0000000000', '테스트', None, 100, 10, 110])
    wb.save(path)
    wb.close()


class Screen:
    def __init__(self, folder):
        self.folder = folder
        self.state = 'home'
        self.actions = []
        self.choices = {}
        self.periods = {'년':2025,'월':1}
        self.selected_window = False

    def select_window(self):
        self.selected_window = True

    def read(self):
        assert self.selected_window
        return self

    @property
    def text(self):
        if self.state == 'popup':
            return '내려받기 파일 종류 선택 검색 총 건수 : 1'
        return '거래 기간 : 2026.11.01 ~ 2026.11.30'

    combos = [(None, '1~1')]

    def find(self, name, radio=False):
        if radio:
            return self.state == 'form'
        return name in {'home':['로그아웃','나의 메뉴'], 'menu':['합계표 조회'],
                        'form':['조회','명세서 조회'], 'data':['파일내려받기'],
                        'popup':['엑셀','취소']}[self.state]

    def click(self, name):
        assert self.find(name)
        self.actions.append(name)
        if name == '엑셀':
            kind = self.choices['side']+self.choices['type'][2:]
            workbook(self.folder/(kind+'.xlsx'), kind)
        self.state = {'나의 메뉴':'menu', '합계표 조회':'form', '조회':'form', '명세서 조회':'data',
                      '파일내려받기':'popup', '엑셀':'popup', '취소':'form'}[name]

    def selected(self, name):
        return name in self.choices.values()

    def radio(self, name):
        self.choices['type' if name.startswith('전자') else 'period' if name=='월별' else 'side'] = name

    def period(self, unit):
        return None, self.periods[unit]

    def choose(self, unit, number):
        self.periods[unit] = number


def test_signed_in_home_to_four_validated_copies(tmp_path, monkeypatch):
    folder = tmp_path/'Downloads'
    folder.mkdir()
    previous = folder/'기존자료.xlsx'
    previous.write_bytes(b'keep')
    screen = Screen(folder)
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    worker = ht.SignedInDownloader(screen,folder,threading.Event(),Mock())
    root = tmp_path/'taxinvoice'
    result = worker.run(root,2026,11)
    assert [r[1] for r in result] == ['저장 완료']*4, result
    assert screen.actions[:2] == ['나의 메뉴','합계표 조회']
    assert screen.actions.count('엑셀') == 4
    for kind in KINDS:
        assert (root/'2026'/'11월'/f'홈택스{kind}.xlsx').read_bytes() == (folder/(kind+'.xlsx')).read_bytes()
    assert previous.read_bytes() == b'keep'
    result = worker.run(root,2026,11)
    assert [r[1] for r in result] == ['기존 파일 유지']*4
    assert screen.actions.count('엑셀') == 4


def test_screen_rejects_untrusted_document_and_ambiguous_windows(monkeypatch):
    screen = ChromeScreen(Mock(), Mock())
    window = Mock(CurrentName='국세청 홈택스',CurrentIsOffscreen=False)
    doc = window.FindFirst.return_value
    doc.CurrentIsOffscreen = False
    screen.value = Mock(return_value='https://hometax.go.kr.example.org/')
    assert screen.document(window) is None
    screen.value.return_value = 'http://hometax.go.kr/'
    assert screen.document(window) is None
    screen.value.return_value = HOME
    assert screen.document(window) == doc
    monkeypatch.setattr('hometax_desktop.chrome_process', lambda pid:True)
    windows = screen.api.GetRootElement.return_value.FindAll.return_value
    windows.Length = 2
    windows.GetElement.return_value = window
    with pytest.raises(DownloadError,match='여러 개'):
        screen.select_window()


def test_signed_in_rejects_missing_login_or_cancellation(tmp_path,monkeypatch):
    stop = threading.Event()
    screen = Screen(tmp_path)
    screen.state = 'menu'
    worker = ht.SignedInDownloader(screen,tmp_path,stop,Mock())
    monkeypatch.setattr(ht.time,'monotonic',Mock(side_effect=[0,30]))
    with pytest.raises(DownloadError,match='로그인'):
        worker.navigate()
    stop.set()
    with pytest.raises(DownloadError,match='중단'):
        worker.navigate()
    assert not screen.actions


def test_ambiguous_files_wrong_side_period_count_and_partial_range(tmp_path):
    first = tmp_path/'report.xlsx'
    workbook(first,'매입세금계산서')
    with pytest.raises(DownloadError,match='매입·매출'):
        ht.verify_report(first,first.stem,'매출세금계산서',1,2026,11)
    with pytest.raises(DownloadError,match='거래기간'):
        ht.verify_report(first,first.stem,'매입세금계산서',1,2026,10)
    with pytest.raises(DownloadError,match='행 수'):
        ht.verify_report(first,first.stem,'매입세금계산서',2,2026,11)
    (tmp_path/'other.xls').touch()
    with pytest.raises(DownloadError,match='여러 개'):
        ht.receive(tmp_path,set(),tmp_path,'매입세금계산서',Mock())
    with pytest.raises(DownloadError,match='범위'):
        ht.popup_total(Mock(text='검색 총 건수 : 1,010',combos=[(None,'1~1,000')]))


def test_ui_separate_button_does_not_request_password_or_launch(tmp_path, monkeypatch):
    import time
    import qt_ui as q
    import hometax_ui
    password = Mock()
    run = Mock(side_effect=DownloadError('로그인 확인'))
    monkeypatch.setattr(hometax_ui, 'ask_certificate_password', password)
    monkeypatch.setattr(hometax_ui, 'download_signed_in', run)
    monkeypatch.setattr(hometax_ui, 'downloads_folder', lambda:tmp_path)
    root = q.Tk()
    try:
        hometax_ui.open_hometax(root,tmp_path,'2026',11,lambda w,x,y:w.geometry(f'{x}x{y}'),Mock())
        window = next(w for w in root.children.values() if isinstance(w,q.Toplevel))
        assert not window._q.findChildren(q.W.QCheckBox)
        buttons = {b.text():b for b in window._q.findChildren(q.W.QPushButton)}
        signed = buttons['로그인된 홈택스에서 4종 받기']
        signed.click()
        deadline = time.monotonic()+5
        while time.monotonic()<deadline and not signed.isEnabled():
            q.application().processEvents()
            time.sleep(.01)
        assert run.call_args.args[:4] == (tmp_path,2026,11,tmp_path)
        password.assert_not_called()
        assert signed.isEnabled() and buttons['Chrome 열기 · 직접 로그인'].isEnabled()
    finally:
        root.destroy()


def test_already_open_menu_and_form_do_not_get_closed(tmp_path):
    class OpenMenu(Screen):
        def find(self, name, radio=False):
            return name=='로그아웃' or super().find(name, radio)
    for state, expected in [('menu',['합계표 조회']),('form',[])]:
        screen=OpenMenu(tmp_path)
        screen.state=state
        ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock()).navigate()
        assert screen.actions==expected


def test_only_unambiguous_menu_items_are_clicked():
    from hometax_desktop import Page, BUTTON, LINK
    def item(label, hidden=False, role=BUTTON):
        return Mock(CachedIsEnabled=True, CachedIsOffscreen=hidden, CachedControlType=role, CachedName=label)
    screen=Mock()
    target=item('합계표 조회',role=LINK)
    nodes=[item('나의 메뉴 열기'), item('합계표 조회', True), target, item('합계표 조회 내역 삭제'),
           item('로그아웃'),item('로그아웃')]
    page=Page(screen,Mock(),nodes)
    assert page.find('로그아웃')
    assert page.find('나의 메뉴') is nodes[0]
    page.click('합계표 조회')
    screen.invoke.assert_called_once_with(target)
    nodes.append(item('전자(세금)계산서 합계표 조회'))
    with pytest.raises(DownloadError, match='여러 개'):
        page.click('합계표 조회')
    screen.invoke.assert_called_once()


@pytest.mark.parametrize('label', ['', '세금계산서', '전자 세금계산서 선택됨', '계산서 구분 : 전자세금계산서'])
def test_radio_with_separate_or_decorated_label(label):
    from hometax_desktop import Page, RADIO, TEXT
    screen=Mock()
    node=Mock(CachedControlType=RADIO,CachedIsEnabled=True,CachedIsOffscreen=False,
              CachedName=label,CurrentLabeledBy=None,CurrentAriaProperties='checked=true;')
    screen.api.ControlViewWalker.GetNextSiblingElement.return_value=Mock(
        CurrentControlType=TEXT,CurrentName='전자세금계산서')
    provider=Mock(CurrentIsSelected=False)
    screen.pattern.side_effect=lambda n,pat:provider if pat=='SelectionItem' else None
    page=Page(screen,Mock(),[node])
    assert page.selected('전자세금계산서')
    assert not page.selected('전자계산서')
    node.CurrentAriaProperties='checked=false'
    assert not page.selected('전자세금계산서')
    page.radio('전자세금계산서')
    provider.Select.assert_called_once()
