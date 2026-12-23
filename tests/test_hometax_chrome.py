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
        self.sort_label = '거래처상호'
        self.periods = {'년':2025,'월':1}
        self.selected_window = False

    def select_window(self):
        self.selected_window = True
        return True

    def read(self, *, login=False):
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
                        'form':['조회','명세서 조회'], 'data':['파일내려받기','확인'],
                        'popup':['엑셀','취소']}[self.state]

    def click(self, name):
        assert self.find(name)
        self.actions.append(name)
        if name == '명세서 조회':
            self.sort_label = '거래처상호'
        if name == '확인':
            assert self.sort_confirmation()
        if name == '엑셀':
            kind = self.choices['side']+self.choices['type'][2:]
            workbook(self.folder/(kind+'.xlsx'), kind)
        self.state = {'나의 메뉴':'menu', '합계표 조회':'form', '조회':'form', '명세서 조회':'data', '확인':'data',
                      '파일내려받기':'popup', '엑셀':'popup', '취소':'form'}[name]

    def partner_sort(self):
        return (self, self.sort_label) if self.state == 'data' else (None, None)

    def choose_registration(self):
        assert self.state == 'data' and self.choices['side'] == '매입'
        self.sort_label = '거래처등록번호'
        self.actions.append(self.sort_label)

    def sort_confirmation(self):
        return self.state == 'data' and self.sort_label == '거래처등록번호'

    def confirm_download(self, check):
        pytest.fail('Download has already started. Do not click a confirmation.')

    def selected(self, name):
        return name in self.choices.values()

    def radio(self, name):
        self.choices['type' if name.startswith('전자') else 'period' if name=='월별' else 'side'] = name

    def period(self, unit):
        return None, self.periods[unit]

    def choose(self, unit, number):
        self.periods[unit] = number


def test_signed_in_home_to_four_validated_moves(tmp_path, monkeypatch):
    folder = tmp_path/'Downloads'
    folder.mkdir()
    previous = folder/'매입명세서목록(1~1).xlsx'
    previous.write_bytes(b'keep')
    contents = {}
    class ChromeNames(Screen):
        def click(self, name):
            super().click(name)
            if name == '엑셀':
                kind = self.choices['side']+self.choices['type'][2:]
                path = self.folder/(kind+'.xlsx')
                contents[kind] = path.read_bytes()
                # Tax and non-tax reports may reuse the same Chrome download name.
                path.rename(self.folder/(kind[:2]+'명세서목록(1~1) (1).xlsx'))
    screen = ChromeNames(folder)
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    worker = ht.SignedInDownloader(screen,folder,threading.Event(),Mock())
    root = tmp_path/'taxinvoice'
    result = worker.run(root,2026,11)
    assert [r[1] for r in result] == ['저장 완료']*4, result
    assert screen.actions[:2] == ['나의 메뉴','합계표 조회']
    assert screen.actions.count('엑셀') == 4
    for kind in KINDS:
        assert (root/'2026'/'11월'/f'홈택스{kind}.xlsx').read_bytes() == contents[kind]
    assert list(folder.iterdir()) == [previous]
    assert previous.read_bytes() == b'keep'
    result = worker.run(root,2026,11)
    assert [r[1] for r in result] == ['기존 파일 유지']*4
    assert screen.actions.count('엑셀') == 4


@pytest.mark.parametrize('failure',['validation','install','conflict'])
def test_download_retained_when_validation_or_install_fails(tmp_path,monkeypatch,failure):
    import hometax_download as batch
    folder=tmp_path/'Downloads'
    folder.mkdir()
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    first=batch.DOWNLOAD_ORDER[0]
    root=tmp_path/'taxinvoice'
    destination=root/'2026'/'11월'/f'홈택스{first}.xlsx'
    if failure=='validation':
        monkeypatch.setattr(ht,'popup_total',lambda page:2)
    elif failure=='install':
        monkeypatch.setattr(batch,'install_file',Mock(side_effect=OSError()))
    else:
        install=batch.install_file
        def conflict(*args):
            destination.parent.mkdir(parents=True)
            destination.write_bytes(b'existing')
            return install(*args)
        monkeypatch.setattr(batch,'install_file',conflict)
    rows=ht.SignedInDownloader(Screen(folder),folder,threading.Event(),Mock()).run(root,2026,11)
    assert rows[0][1]=='중단'
    ht.verify_report(folder/(first+'.xlsx'),first,first,1,2026,11)
    if failure=='conflict':
        assert destination.read_bytes()==b'existing'
    else:
        assert not destination.exists()


@pytest.mark.parametrize('case',['replaced','different','locked','temporary_lock','changed_during_lock','same_path'])
def test_move_only_removes_exact_original_after_verified_save(tmp_path,monkeypatch,case):
    source=tmp_path/'매출명세서목록(1~1).xls'
    target=tmp_path/'홈택스매출계산서.xls'
    source.write_bytes(b'report')
    original=ht.ChromeOriginal.capture(source)
    target.write_bytes(b'report')
    if case=='replaced':
        source.rename(tmp_path/'other.xls')
        source.write_bytes(b'report')
    elif case=='different':
        target.write_bytes(b'broken')
    elif case=='same_path':
        target=source
    else:
        monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
        unlink=ht.Path.unlink
        attempts=[]
        def locked(path):
            attempts.append(path)
            if case=='changed_during_lock':
                path.write_bytes(b'edited')
                raise PermissionError()
            if len(attempts)<=5 or case=='locked':
                raise PermissionError()
            unlink(path)
        monkeypatch.setattr(ht.Path,'unlink',locked)
    assert original.finish_move(target) == (case=='temporary_lock')
    assert target.exists()
    if case=='temporary_lock':
        assert len(attempts)==6
        assert not source.exists()
    elif case=='changed_during_lock':
        assert len(attempts)==1 and source.read_bytes()==b'edited'
    else:
        assert source.read_bytes()==b'report'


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
    import hometax_desktop as hd
    monkeypatch.setattr(hd.ctypes,'windll',Mock(),raising=False)
    hd.ctypes.windll.user32.GetForegroundWindow.return_value=123
    with pytest.raises(DownloadError,match='여러 개'):
        screen.select_window()


def test_signed_in_rejects_missing_login_or_cancellation(tmp_path,monkeypatch):
    stop = threading.Event()
    screen = Screen(tmp_path)
    screen.state = 'menu'
    worker = ht.SignedInDownloader(screen,tmp_path,stop,Mock())
    monkeypatch.setattr(ht.time,'monotonic',Mock(side_effect=[0,0,31]))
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
        assert '로그인된 홈택스에서 4종 받기' not in buttons
        assert 'Chrome 새 탭에서 4종 받기' not in buttons
        primary=buttons['홈택스 내려받기']
        assert primary.isDefault()
        primary.click()
        deadline=time.monotonic()+5
        while time.monotonic()<deadline and not primary.isEnabled():
            q.application().processEvents()
            time.sleep(.01)
        assert run.call_args.args[:4] == (tmp_path,2026,11,tmp_path)
        assert run.call_count==1 and callable(run.call_args.kwargs['request_password'])
        password.assert_not_called()
        assert primary.isEnabled()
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


def test_new_tab_only_launches_normal_chrome_with_home_url(monkeypatch):
    import hometax_desktop as hd
    popen = Mock()
    monkeypatch.setattr(hd, 'chrome_path', lambda: 'chrome.exe')
    monkeypatch.setattr(hd.subprocess, 'Popen', popen)
    hd.launch_home()
    popen.assert_called_once_with(['chrome.exe','https://www.hometax.go.kr/'])


def test_attach_only_new_selected_tab_and_stop_on_switch(monkeypatch):
    import hometax_desktop as hd
    screen = ChromeScreen(Mock(),Mock())
    window = Mock(CurrentNativeWindowHandle=7,CurrentName='국세청 홈택스',CurrentIsOffscreen=False)
    old = Mock(CurrentIsSelected=False)
    new = Mock(CurrentIsSelected=True)
    screen.chrome_windows = lambda:[window]
    screen.document = lambda w:True
    screen.pattern = lambda tab, prop:tab
    launch = Mock()
    monkeypatch.setattr(hd,'launch_home',launch)
    screen.browser_tabs = Mock(side_effect=[{1:old},{1:old,2:new}])
    screen.open_home(Mock())
    launch.assert_called_once()
    assert screen.tab is new and screen.main is window
    screen.check_tab()
    new.CurrentIsSelected=False
    old.CurrentIsSelected=True
    with pytest.raises(DownloadError,match='다른 탭'):
        screen.read()
    screen.browser_tabs = lambda w:{1:old}
    with pytest.raises(DownloadError,match='새 홈택스 탭'):
        screen.open_home(Mock(),timeout=0)


def test_new_tab_login_wait_then_run_once(tmp_path,monkeypatch):
    class NewTab(Screen):
        opened=0
        checks=0

        def open_home(self,check):
            self.opened+=1
            check()
            self.selected_window=True

        def select_window(self):
            return False

        def read(self, *, login=False):
            if login:
                self.checks+=1
                if self.checks==1:
                    return None
                if self.checks==2:
                    return Mock(find=Mock(return_value=False),report_titles=set())
            return super().read()

    folder=tmp_path/'downloads'
    folder.mkdir()
    screen=NewTab(folder)
    monkeypatch.setattr(ht.time,'sleep',lambda s:None)
    worker=ht.SignedInDownloader(screen,folder,threading.Event(),Mock())
    results=worker.run(tmp_path/'data',2026,11)
    assert [row[1] for row in results]==['저장 완료']*4, results
    assert screen.opened==1 and screen.checks==3
    assert screen.actions[:2]==['나의 메뉴','합계표 조회']
    worker.run(tmp_path/'data',2026,11)
    assert screen.opened==1


def test_new_tab_login_cancel_prevents_query(tmp_path,monkeypatch):
    stop=threading.Event()
    screen=Mock()
    screen.select_window.return_value=False
    screen.read.return_value=None
    monkeypatch.setattr(ht.time,'sleep',lambda s:stop.set())
    batch=ht.SignedInDownloader(screen,tmp_path,stop,Mock())
    with pytest.raises(DownloadError,match='중단'):
        batch.navigate()
    screen.open_home.assert_called_once()
    screen.select_window.assert_called_once_with()
    screen.click.assert_not_called()


def test_hometax_report_title_and_page_size_from_diagnostic():
    from hometax_desktop import Page, BUTTON, TEXT, RADIO, COMBO
    def item(role,label,selected=False):
        return Mock(CachedControlType=role,CachedName=label,CachedIsEnabled=True,
                    CachedIsOffscreen=False,CurrentAriaProperties='checked='+str(selected).lower())
    screen=Mock()
    screen.pattern.return_value=None
    screen.value=lambda n:n.CachedName
    title=item(TEXT,'전자세금계산서 합계표 조회 (매출)')
    untaxed=item(RADIO,'전자계산서')
    buy=item(RADIO,'매입')
    nodes=[title,untaxed,buy,item(RADIO,'일자별',True),item(RADIO,'월별'),item(RADIO,'분기별'),
           item(BUTTON,'조회'),item(BUTTON,'명세서 조회'),item(BUTTON,'파일내려받기'),
           item(COMBO,'거래처상호'),item(COMBO,'오름차순'),item(COMBO,'10')]
    page=Page(screen,Mock(),nodes)
    assert ht.SignedInDownloader.form(page)
    assert page.selected('전자세금계산서') and page.selected('매출')
    assert not page.selected('전자계산서') and not page.selected('매입')
    assert not page.selected('월별')
    assert page.period('월')==(None,None)
    nodes[6:6]=[item(COMBO,'2026년'),item(COMBO,'12월')]
    page=Page(screen,Mock(),nodes)
    assert page.period('월')[1]==12 and page.period('년')[1]==2026
    buy.CurrentAriaProperties='checked=true'
    assert not page.selected('매출')
    assert not Page(screen,Mock(),nodes[1:]).selected('전자세금계산서')
    assert not Page(screen,Mock(),nodes+[item(TEXT,'전자계산서 합계표 조회 (매입)')]).selected('전자세금계산서')


@pytest.mark.parametrize('caption,expected',[('분류 전자세금계산서','전자세금계산서'),('* 구분 매출','매출'),
                                             ('작성일자 월별','월별')])
def test_report_group_captions(caption,expected):
    from hometax_controls import radio_name
    assert radio_name(expected).fullmatch(caption)


class CertificateScreen(Screen):
    def __init__(self, folder):
        super().__init__(folder)
        self.state='login'
        self.row=object()
        self.submits=0
        self.confirmations=0
        self.pending=None

    def open_home(self, check):
        check()
        self.selected_window=True

    def read(self, *, login=False):
        return super().read()

    def find(self,name,radio=False):
        if self.state in ('login','cert-tab','launch','cert','selected'):
            return name=={'login':'로그인','cert-tab':'공동·금융인증','launch':'공동·금융인증서'}.get(self.state)
        return super().find(name,radio)

    def click(self,name):
        if name in ('로그인','공동·금융인증','공동·금융인증서'):
            assert self.find(name)
            self.actions.append(name)
            self.state={'로그인':'cert-tab','공동·금융인증':'launch','공동·금융인증서':'cert'}[name]
        elif name=='엑셀':
            assert self.state=='popup' and self.pending is None
            self.pending=self.choices['side']+self.choices['type'][2:]
            self.actions.append(name)
        else:
            super().click(name)

    def confirm_download(self, check):
        check()
        assert self.pending
        self.confirmations+=1
        workbook(self.folder/(self.pending+'.xlsx'),self.pending)
        self.pending=None
        return True

    def certificate_row(self):
        return self.row if self.state=='cert' else None

    def select_certificate(self,row):
        assert row is self.row
        self.state='selected'

    def certificate_form(self,row):
        return self.state=='selected' and row is self.row

    def submit_certificate(self,row,secret,check):
        check()
        assert self.certificate_form(row)
        assert secret.take()=='test-only'
        self.submits+=1
        self.state='home'


def test_login_confirm_and_save_four_month_files(tmp_path,monkeypatch):
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    folder=tmp_path/'Downloads'
    folder.mkdir()
    screen=CertificateScreen(folder)
    secret=OneTimePassword('test-only')
    batch=ht.SignedInDownloader(screen,folder,threading.Event(),Mock(),request_password=lambda:secret)
    rows=batch.run(tmp_path/'settings',2026,11)
    assert [r[1] for r in rows]==['저장 완료']*4,rows
    assert screen.actions[:5]==['로그인','공동·금융인증','공동·금융인증서','나의 메뉴','합계표 조회']
    assert screen.submits==1 and screen.confirmations==4
    assert [r[0] for r in rows]==['매입세금계산서','매출세금계산서','매입계산서','매출계산서']
    assert screen.actions.count('거래처등록번호')==screen.actions.count('확인')==2
    assert screen.actions.count('엑셀')==4
    assert secret.take()==''
    for kind in KINDS:
        assert (tmp_path/'settings'/'2026'/'11월'/f'홈택스{kind}.xlsx').exists()
    batch.run(tmp_path/'settings',2026,11)


def test_active_session_never_requests_secret(tmp_path):
    screen=CertificateScreen(tmp_path)
    screen.state='home'
    prompt=Mock()
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    batch.navigate()
    prompt.assert_not_called()
    assert screen.submits==0
    assert screen.actions==['나의 메뉴','합계표 조회']


def test_secure_keypad_continues_manually_without_password_or_retry(tmp_path,monkeypatch):
    screen=CertificateScreen(tmp_path)
    prompt=Mock()
    def manual(row):
        screen.state='home'
        return False
    screen.certificate_form=manual
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    batch.navigate()
    prompt.assert_not_called()
    assert screen.submits==0 and screen.actions[-1]=='합계표 조회'


def test_provider_errors_do_not_expose_secret_or_retry(tmp_path):
    screen=CertificateScreen(tmp_path)
    def reject(row,secret,check):
        screen.state='home'  # the user finishes directly in Chrome
        raise RuntimeError(secret.take())
    screen.submit_certificate=Mock(side_effect=reject)
    secret=OneTimePassword('private-test-value')
    progress=Mock()
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),progress,request_password=lambda:secret)
    batch.navigate()
    assert secret.take()==''
    assert 'private-test-value' not in str(progress.call_args_list)
    screen.submit_certificate.assert_called_once()


def uia_array(*nodes):
    result=Mock(Length=len(nodes))
    result.GetElement.side_effect=nodes.__getitem__
    return result


@pytest.mark.parametrize('case',['valid','dialog-focus','text-focus','short-origin','cancel-focus',
                                  'security','multiple','other-host','web-copy','other-window','wrong-doc','stopped'])
def test_only_expected_native_file_confirm(case):
    from hometax_desktop import BUTTON, TEXT, DOCUMENT
    screen=ChromeScreen(Mock(),Mock())
    screen.api.CompareElements.side_effect=lambda a,b:a is b
    screen.invoke=Mock()
    window=screen.window=Mock(CurrentProcessId=7)
    doc=Mock(CurrentControlType=DOCUMENT)
    screen.document=Mock(return_value=doc if case!='wrong-doc' else Mock())
    screen.value=Mock(return_value='https://hometax.go.kr/websquare/websquare.html')
    def node(role,label):
        return Mock(CurrentName=label,CurrentControlType=role,CurrentIsOffscreen=False,
                    CurrentIsEnabled=True,CurrentProcessId=7)
    ok,cancel=node(BUTTON,'확인'),node(BUTTON,'취소')
    msg=node(TEXT,'파일을 받으시겠습니까?' if case!='security' else '보안 해제 후 파일을 받으시겠습니까?')
    dlg=node(50032,('other.org' if case=='other-host' else 'hometax.go.kr')+' 내용:')
    dlg.CurrentAriaRole='alertdialog'
    dlg.FindAll.return_value=uia_array(msg,ok,cancel,*([node(TEXT,'추가 동의')] if case=='multiple' else []))
    if case=='short-origin':
        screen.value.return_value='https://www.hometax.go.kr/'
        dlg.CurrentName='hometax.go.kr 내용'
    parents={ok:dlg,msg:dlg,cancel:dlg,dlg:doc if case=='web-copy' else None if case=='other-window' else window}
    screen.api.RawViewWalker.GetParentElement.side_effect=parents.get
    screen.api.GetFocusedElement.return_value={'dialog-focus':dlg,'text-focus':msg,'cancel-focus':cancel}.get(case,ok)
    accept=case in ('valid','dialog-focus','text-focus','short-origin')
    if case=='stopped':
        with pytest.raises(DownloadError):
            screen.confirm_download(doc,Mock(side_effect=DownloadError('중단')))
    else:
        assert screen.confirm_download(doc,Mock()) is accept
    assert screen.invoke.call_count==int(accept)
    if accept:screen.invoke.assert_called_once_with(ok)


@pytest.mark.parametrize('case',['valid','other-owner','expired','duplicate','changed','unselected','unprotected','readonly'])
def test_desktop_certificate_identity_and_protected_input(case):
    from hometax_desktop import Page, DATA_ITEM, DOCUMENT, BUTTON, EDIT
    from hometax_login import OWNER, EXPIRY
    screen=Mock()
    screen.api.CompareElements.side_effect=lambda a,b:a is b
    screen.condition=lambda *roles:roles
    doc=Mock(CurrentControlType=DOCUMENT)
    owner='다른기관' if case=='other-owner' else OWNER
    date='2025-07-02' if case=='expired' else EXPIRY
    def row():
        title=f'{owner} (기관) {date}'
        node=Mock(CachedName=title,CurrentName=title,CachedControlType=DATA_ITEM,CurrentControlType=DATA_ITEM,
                  CachedIsOffscreen=False,CurrentAriaProperties='')
        node.FindAll.return_value=uia_array()
        return node
    original=row()
    field=Mock(CurrentIsPassword=case!='unprotected',CurrentIsEnabled=True,CurrentIsOffscreen=False)
    submit=Mock(CurrentControlType=BUTTON,CurrentIsOffscreen=False,CurrentName='확인',CurrentIsEnabled=True)
    value=Mock(CurrentIsReadOnly=case=='readonly')
    parent=Mock(CurrentControlType=50026,CurrentName='')
    parent.FindAll.side_effect=lambda scope,types:uia_array(field if EDIT in types else submit)
    screen.api.RawViewWalker.GetParentElement.side_effect={original:parent,parent:doc}.get
    patterns={'SelectionItem':Mock(CurrentIsSelected=case!='unselected'),'Value':value}
    screen.pattern.side_effect=lambda node,name:patterns.get(name)
    page=Page(screen,doc,[original,row()] if case=='duplicate' else [original])
    secret=OneTimePassword('test-only')
    if case=='valid':
        page.submit_certificate(original,secret,Mock())
        value.SetValue.assert_called_once_with('test-only')
        screen.invoke.assert_called_once_with(submit)
    else:
        with pytest.raises(DownloadError):
            page.submit_certificate(row() if case=='changed' else original,secret,Mock())
        value.SetValue.assert_not_called()
        screen.invoke.assert_not_called()


def test_main_download_requests_secret_on_ui_thread_and_uses_default_folder(tmp_path,monkeypatch):
    import time
    import qt_ui as q
    import hometax_ui
    prompted=[]
    received=[]
    def password(window):
        prompted.append(threading.current_thread())
        return OneTimePassword('test-only')
    def download(root,y,m,folder,stop,progress,*,request_password):
        assert not prompted
        secret=request_password()
        received.append((len(prompted),folder,secret.take()=='test-only',threading.current_thread()))
        return [(k,'저장 완료','') for k in KINDS]
    directory=Mock()
    monkeypatch.setattr(hometax_ui.filedialog,'askdirectory',directory)
    monkeypatch.setattr(hometax_ui,'ask_certificate_password',password)
    monkeypatch.setattr(hometax_ui,'download_signed_in',download)
    monkeypatch.setattr(hometax_ui,'downloads_folder',lambda:tmp_path)
    root=q.Tk()
    try:
        hometax_ui.open_hometax(root,tmp_path,'2026',11,lambda w,x,y:w.geometry(f'{x}x{y}'),Mock())
        window=next(w for w in root.children.values() if isinstance(w,q.Toplevel))
        button=next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='홈택스 내려받기')
        button.click()
        deadline=time.monotonic()+5
        while time.monotonic()<deadline and not button.isEnabled():
            q.application().processEvents()
            time.sleep(.01)
        assert button.isEnabled()
        assert prompted==[threading.current_thread()]
        assert received[0][:3]==(1,tmp_path,True)
        assert received[0][3]!=threading.current_thread()
        directory.assert_not_called()
    finally:
        root.destroy()


def test_cancel_password_after_certificate_selection_stops_before_submission(tmp_path, monkeypatch):
    import time
    import qt_ui as q
    import hometax_ui
    prompt=Mock(return_value=None)
    screen=CertificateScreen(tmp_path)
    def download(root,y,m,folder,stop,progress,*,request_password):
        return ht.SignedInDownloader(screen,folder,stop,progress,request_password=request_password).run(root,y,m)
    monkeypatch.setattr(hometax_ui,'ask_certificate_password',prompt)
    monkeypatch.setattr(hometax_ui,'download_signed_in',download)
    root=q.Tk()
    try:
        hometax_ui.open_hometax(root,tmp_path,'2026',11,lambda w,x,y:w.geometry(f'{x}x{y}'),Mock())
        window=next(w for w in root.children.values() if isinstance(w,q.Toplevel))
        button=next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='홈택스 내려받기')
        button.click()
        deadline=time.monotonic()+5
        while time.monotonic()<deadline and not button.isEnabled():
            q.application().processEvents()
            time.sleep(.01)
        prompt.assert_called_once_with(window)
        assert button.isEnabled()
        assert screen.actions==['로그인','공동·금융인증','공동·금융인증서']
        assert screen.state=='selected' and screen.submits==0
    finally:
        root.destroy()


@pytest.mark.parametrize('direct',[True,False])
def test_signed_in_waits_during_refresh_without_repeating_actions(tmp_path,monkeypatch,direct):
    class RefreshingScreen(Screen):
        pending=False
        def read(self, *, login=False):
            if self.pending:
                self.pending=False
                raise ht.DocumentPending('화면 갱신')
            return super().read()

        def find(self,name,radio=False):
            if self.state=='form' and name=='파일내려받기':
                return direct
            return super().find(name,radio)

        def click(self,name):
            super().click(name)
            self.pending=name in ('조회','명세서 조회','파일내려받기','엑셀')

    folder=tmp_path/'downloads'
    folder.mkdir()
    screen=RefreshingScreen(folder)
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    batch=ht.SignedInDownloader(screen,folder,threading.Event(),Mock())
    rows=batch.run(tmp_path/'data',2026,11)
    assert [r[1] for r in rows]==['저장 완료']*4,rows
    assert [row[0] for row in rows]==['매입세금계산서','매출세금계산서','매입계산서','매출계산서']
    purchase=['조회','명세서 조회','거래처등록번호','확인','파일내려받기','엑셀','취소']
    sale=['조회','명세서 조회','파일내려받기','엑셀','취소']
    assert screen.actions[2:]==(purchase+sale)*2
    for action in ('조회','파일내려받기','엑셀'):
        assert screen.actions.count(action)==4


def test_signed_in_binds_tab_and_only_retries_transient_missing_document(monkeypatch):
    import hometax_desktop as hd
    screen=ChromeScreen(Mock(),Mock())
    window=Mock(CurrentName='홈택스',CurrentIsOffscreen=False,CurrentNativeWindowHandle=42)
    tab=Mock(CurrentIsSelected=True)
    doc=Mock(CurrentIsOffscreen=False)
    doc.FindAllBuildCache.return_value=uia_array()
    window.FindFirst.return_value=doc
    screen.chrome_windows=lambda:[window]
    screen.browser_tabs=lambda w:{1:tab}
    screen.pattern=lambda node,name:node
    screen.value=Mock(return_value=HOME)
    monkeypatch.setattr(hd.ctypes,'windll',Mock(),raising=False)
    hd.ctypes.windll.user32.GetForegroundWindow.return_value=42
    screen.select_window()
    assert screen.tab is tab
    window.FindFirst.return_value=None
    with pytest.raises(ht.DocumentPending):
        screen.read()
    window.FindFirst.return_value=doc
    assert screen.read().doc is doc
    screen.value.return_value='https://example.org/'
    with pytest.raises(DownloadError,match='주소') as exc:
        screen.read()
    assert not isinstance(exc.value,ht.DocumentPending)
    screen.value.return_value=HOME
    tab.CurrentIsSelected=False
    with pytest.raises(DownloadError,match='다른 탭'):
        screen.read()


def test_nested_login_control_requires_verified_parent_and_stricter_secret_check():
    from hometax_desktop import DOCUMENT, BUTTON
    screen=ChromeScreen(Mock(),Mock())
    screen.api.CompareElements.side_effect=lambda a,b:a is b
    root=Mock(CurrentControlType=DOCUMENT)
    frame=Mock(CurrentControlType=DOCUMENT)
    button=Mock(CurrentControlType=BUTTON)
    screen.document=lambda w:root
    screen.value=Mock(return_value='about:blank')
    parents={button:frame,frame:root}
    screen.api.RawViewWalker.GetParentElement.side_effect=parents.get
    screen.guard(root,button,navigation=True)
    with pytest.raises(DownloadError,match='주소'):
        screen.guard(root,button)
    parents[frame]=None
    with pytest.raises(ht.DetachedControl):
        screen.guard(root,button,navigation=True)
    parents[frame]=root
    screen.value.return_value='https://hometax.go.kr.example.org/'
    with pytest.raises(DownloadError,match='주소'):
        screen.guard(root,button,navigation=True)


def test_login_refresh_before_click_and_early_failure_clear_password(tmp_path):
    class DetachedLogin(CertificateScreen):
        missing=True
        def click(self,name):
            if name=='로그인' and self.missing:
                self.missing=False
                raise ht.DetachedControl('화면 전환')
            super().click(name)
    screen=DetachedLogin(tmp_path)
    secret=OneTimePassword('test-only')
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=lambda:secret)
    batch.navigate()
    assert screen.actions.count('로그인')==1 and screen.submits==1
    assert secret.take()==''
    screen.select_window=Mock(return_value=False)
    screen.open_home=Mock(side_effect=DownloadError('열기 실패'))
    prompt=Mock()
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    with pytest.raises(DownloadError,match='열기 실패'):
        batch.navigate()
    prompt.assert_not_called()


@pytest.mark.parametrize('new_tab',[True,False])
def test_diagnostic_identifies_flow_without_recording_certificate_or_page(tmp_path,new_tab):
    import json
    batch=ht.SignedInDownloader(Mock(),tmp_path,threading.Event(),Mock())
    batch.mode='새 탭' if new_tab else '기존 탭'
    batch.stage='로그인 대기' if new_tab else '매입세금계산서 파일내려받기'
    if new_tab:
        batch.login_stage='지정 공동인증서 선택'
    batch.last_page=Mock(text='private-page-data',combos=[(None,'private-value')])
    batch.last_page.matches.return_value=[]
    path=batch.save_diagnostic(tmp_path,DownloadError('private-message'))
    data=path.read_text(encoding='utf-8')
    info=json.loads(data)
    assert info['mode']==batch.mode
    assert info.get('login_stage')==batch.login_stage
    assert 'private-' not in data


def test_registration_sort_uses_only_detail_dropdown_and_matching_confirm():
    from hometax_desktop import Page, COMBO, BUTTON
    def item(role,label):
        return Mock(CachedControlType=role,CachedName=label,CachedIsEnabled=True,
                    CachedIsOffscreen=False,CurrentName=label)
    screen=Mock()
    screen.value=lambda n:n.CachedName
    doc=Mock()
    sort=item(COMBO,'거래처 상호')
    option=Mock(CurrentName='거래처 등록번호')
    sort.FindAll.return_value=uia_array(Mock(CurrentName='거래처상호'),option)
    selection=Mock()
    screen.pattern=lambda n,name:selection if n is option and name=='SelectionItem' else None
    confirm=item(BUTTON,'확인')
    nodes=[item(COMBO,'2026'),item(COMBO,'11'),item(BUTTON,'명세서 조회'),
           item(BUTTON,'파일내려받기'),sort,item(COMBO,'오름차순'),item(COMBO,'10'),confirm]
    page=Page(screen,doc,nodes)
    assert page.sort_confirmation() is None
    page.choose_registration()
    selection.Select.assert_called_once()
    sort.CachedName='거래처 등록번호'
    page=Page(screen,doc,nodes)
    page.choose_registration()
    selection.Select.assert_called_once()
    assert page.sort_confirmation() is confirm
    page.click('확인')
    screen.invoke.assert_called_once_with(confirm)
    assert Page(screen,doc,[confirm]+nodes[:-1]).sort_confirmation() is None
    with pytest.raises(DownloadError,match='여러 개'):
        Page(screen,doc,nodes+[item(BUTTON,'확인')]).sort_confirmation()
    unrelated=item(COMBO,'거래처상호')
    assert Page(screen,doc,[unrelated]+nodes).partner_sort()[0] is sort
    assert Page(screen,doc,nodes+[unrelated]).partner_sort()[0] is sort
    with pytest.raises(DownloadError,match='여러 개'):
        Page(screen,doc,nodes[:-1]+[unrelated,confirm]).choose_registration()


def test_registration_choice_uses_selected_text_in_six_combo_layout():
    from hometax_desktop import Page, COMBO, BUTTON
    def item(role,label):
        return Mock(CachedControlType=role,CachedName=label,CachedIsEnabled=True,CachedIsOffscreen=False)
    screen=Mock()
    key=item(COMBO,'정렬기준')
    screen.value=lambda n:'01' if n is key else n.CachedName
    name=Mock(CurrentName='거래처상호')
    number=Mock(CurrentName='거래처등록번호')
    key.FindAll.return_value=uia_array(name,number)
    patterns={name:Mock(CurrentIsSelected=True),number:Mock(CurrentIsSelected=False)}
    screen.pattern=lambda n,pattern:patterns[n] if pattern=='SelectionItem' else None
    confirm=item(BUTTON,'확인')
    nodes=[item(COMBO,'2026'),item(COMBO,'11'),item(COMBO,'거래처상호'),
           item(BUTTON,'명세서 조회'),item(BUTTON,'파일내려받기'),item(BUTTON,'명세서 출력'),
           key,item(COMBO,'오름차순'),item(COMBO,'10'),confirm]
    page=Page(screen,Mock(),nodes)
    assert len(page.combos)==6 and page.partner_sort()==(key,'거래처상호')
    page.choose_registration()
    patterns[number].Select.assert_called_once()
    assert page.sort_confirmation() is None
    patterns[name].CurrentIsSelected=False
    patterns[number].CurrentIsSelected=True
    assert page.sort_confirmation() is confirm
    patterns[number].CurrentIsSelected=False
    key.CachedName='거래처등록번호'
    assert page.sort_confirmation() is None


@pytest.mark.parametrize('reason',[ht.DetachedControl,ht.RegistrationOptionPending])
def test_sort_retry_reacquires_dropdown_without_resubmitting(tmp_path,monkeypatch,reason):
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    screen=Screen(tmp_path)
    screen.state='data'
    screen.choices={'side':'매입'}
    screen.selected_window=True
    stale=Mock()
    stale.partner_sort.return_value=(Mock(),'거래처상호')
    stale.choose_registration.side_effect=reason('화면 전환')
    screen.read=Mock(side_effect=[stale,screen,screen,screen])
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock())
    batch.sort_purchases('매입계산서')
    assert screen.actions==['거래처등록번호','확인']


def test_missing_registration_options_diagnosed_without_exposing_values(tmp_path,monkeypatch):
    import json
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    screen=Mock(combos=[(None,'private-value')])
    screen.read.return_value=screen
    screen.partner_sort.return_value=(Mock(),'거래처상호')
    screen.choose_registration.side_effect=ht.RegistrationOptionPending('private-message')
    screen.matches.return_value=[]
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock())
    with pytest.raises(DownloadError,match='거래처등록번호') as error:
        batch.sort_purchases('매입세금계산서')
    assert screen.choose_registration.call_count==3
    screen.click.assert_not_called()
    data=batch.save_diagnostic(tmp_path,error.value).read_text(encoding='utf-8')
    assert json.loads(data)['partner_sort']=='options_missing'
    assert 'private-' not in data


def test_missing_registration_choice_stops_before_file_request(tmp_path,monkeypatch):
    screen=Screen(tmp_path)
    screen.choose_registration=Mock(side_effect=DownloadError('거래처등록번호 없음'))
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    rows=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock()).run(tmp_path/'settings',2026,11)
    assert [r[1] for r in rows]==['중단','미실행','미실행','미실행']
    assert '거래처등록번호' in rows[0][2]
    assert screen.actions[-1]=='명세서 조회'
    assert '파일내려받기' not in screen.actions


@pytest.mark.parametrize('existing',[True, False])
def test_auto_session_restoration_prevents_transient_password_prompt(tmp_path,monkeypatch,existing):
    screen=CertificateScreen(tmp_path)
    screen.select_window=Mock(return_value=existing)
    screen.open_home=Mock()
    screen.selected_window=True
    before=screen.read
    def restoring(*,login=False):
        if login and screen.state=='login':
            first=Mock(report_titles=set())
            first.find.side_effect=lambda name:name=='로그인'
            screen.state='home'
            return first
        return before(login=login)
    screen.read=restoring
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    prompt=Mock()
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    batch.navigate()
    assert screen.open_home.call_count==int(not existing)
    assert screen.actions==['나의 메뉴','합계표 조회']
    prompt.assert_not_called()


def test_existing_report_without_logout_button_can_resume(tmp_path):
    screen=Screen(tmp_path)
    screen.state='form'
    screen.report_titles={('전자세금계산서','매출')}
    prompt=Mock()
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    batch.navigate()
    assert screen.actions==[]
    prompt.assert_not_called()


def test_document_fallback_without_native_tab_stops_on_document_change(monkeypatch):
    import hometax_desktop as hd
    screen=ChromeScreen(Mock(),Mock())
    window=Mock(CurrentNativeWindowHandle=41,CurrentIsOffscreen=False,CurrentName='합계표 조회')
    screen.chrome_windows=lambda:[window]
    screen.browser_tabs=lambda w:{}
    monkeypatch.setattr(hd.ctypes,'windll',Mock(),raising=False)
    screen.value=Mock(return_value=HOME)
    doc=Mock(CurrentIsOffscreen=False)
    window.FindFirst.return_value=doc
    screen.api.CompareElements.side_effect=lambda a,b:a is b
    assert screen.select_window()
    assert screen.pinned_document is doc
    screen.check_tab()
    window.FindFirst.return_value=Mock(CurrentIsOffscreen=False)
    with pytest.raises(DownloadError,match='문서가 변경'):
        screen.check_tab()


def test_ambiguous_windows_resolve_only_after_user_focus(tmp_path,monkeypatch):
    screen=Screen(tmp_path)
    screen.select_window=Mock(side_effect=[ht.MultipleHomeTaxWindows('여러 개'),True])
    screen.selected_window=True
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    prompt=Mock()
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    batch.navigate()
    assert screen.select_window.call_count==2
    prompt.assert_not_called()


@pytest.mark.parametrize('existing',[True,False])
def test_logged_out_asks_once_only_after_certificate_form_verified(tmp_path,monkeypatch,existing):
    screen=CertificateScreen(tmp_path)
    screen.select_window=Mock(return_value=existing)
    screen.selected_window=existing
    screen.open_home=Mock(wraps=screen.open_home)
    monkeypatch.setattr(ht.time,'sleep',lambda seconds:None)
    secret=OneTimePassword('test-only')
    screen.certificate_form=Mock(wraps=screen.certificate_form)
    def ask():
        assert screen.actions==['로그인','공동·금융인증','공동·금융인증서']
        screen.certificate_form.assert_called_once_with(screen.row)
        assert screen.selected_window
        return secret
    prompt=Mock(side_effect=ask)
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    batch.navigate()
    prompt.assert_called_once_with()
    assert screen.open_home.call_count==int(not existing)
    assert screen.submits==1 and secret.take()==''


class StorageChooser(CertificateScreen):
    def __init__(self, folder):
        super().__init__(folder)
        self.state='storage'
        self.refreshes=0

    def find(self,name,radio=False):
        if self.state=='storage':
            return name=='하드디스크 이동식'
        return super().find(name,radio)

    def click(self,name):
        if name=='하드디스크 이동식':
            self.refreshes+=1
            raise ht.UnverifiedFrame('확인되지 않은 내부 화면')
        return super().click(name)


def test_storage_frame_pending_rechecks_certificate_list_before_manual_fallback(tmp_path, monkeypatch):
    class Loading(StorageChooser):
        def read(self, *, login=False):
            if self.state=='storage' and self.refreshes==2:
                self.state='cert'
            return super().read(login=login)
    monkeypatch.setattr(ht.time,'sleep',lambda _:None)
    secret=OneTimePassword('test-only')
    progress=[]
    screen=Loading(tmp_path)
    worker=ht.SignedInDownloader(screen,tmp_path,threading.Event(),progress.append,request_password=lambda:secret)
    worker.navigate()
    assert screen.refreshes==2 and screen.submits==1
    assert worker.certificate_status=='submitted'
    assert any('지정 공동인증서 선택' in step for step in progress)
    assert any('비밀번호 입력 및 로그인' in step for step in progress)
    assert secret.take()=='' and 'test-only' not in str(progress)
    assert screen.actions==['나의 메뉴','합계표 조회']


def test_unverified_storage_waits_for_manual_login_and_original_tab(tmp_path,monkeypatch):
    monkeypatch.setattr(ht.time,'sleep',lambda _:None)
    prompt=Mock()
    progress=[]
    class Manual(StorageChooser):
        paused=0
        def read(self, *, login=False):
            if self.state=='storage' and any('직접 로그인' in item for item in progress):
                prompt.assert_not_called()
                assert not self.actions
                if self.paused<2:
                    self.paused+=1
                    raise ht.TabInactive('홈택스 탭 미선택')
                self.state='home'
            return super().read(login=login)
    screen=Manual(tmp_path)
    worker=ht.SignedInDownloader(screen,tmp_path,threading.Event(),progress.append,request_password=prompt)
    worker.navigate()
    assert worker.certificate_status=='storage_unverified'
    assert screen.paused==2 and screen.submits==0
    assert screen.actions==['나의 메뉴','합계표 조회']
    assert sum('처음 열었던' in step for step in progress)==1
    prompt.assert_not_called()


def test_login_only_recovers_same_tab_id_and_rechecks_document():
    screen=ChromeScreen(Mock(),Mock())
    window=Mock()
    old=Mock(CurrentIsSelected=False)
    unrelated=Mock(CurrentIsSelected=True)
    restored=Mock(CurrentIsSelected=True)
    doc=Mock(CurrentIsOffscreen=False)
    doc.FindAllBuildCache.return_value=uia_array()
    window.FindFirst.return_value=doc
    screen.bind(window,doc,old,(5,1))
    screen.tab_selected=lambda tab:tab.CurrentIsSelected
    screen.active_window=Mock(return_value=window)
    screen.value=Mock(return_value=HOME)
    screen.browser_tabs=Mock(return_value={(5,2):unrelated})
    with pytest.raises(ht.TabInactive):
        screen.read(login=True)
    screen.active_window.assert_not_called()
    screen.browser_tabs.return_value={(5,1):restored}
    with pytest.raises(ht.TabInactive):
        screen.read()
    screen.value.return_value='https://example.org/'
    assert screen.read(login=True) is None
    doc.FindAllBuildCache.assert_not_called()
    screen.value.return_value=HOME
    assert screen.read(login=True).doc is doc and screen.tab is restored
    screen.browser_tabs.assert_called_with(window)


def test_login_tab_wait_is_bounded_cancellable_and_does_not_apply_to_download(tmp_path,monkeypatch):
    screen=Mock()
    screen.read.side_effect=ht.TabInactive('다른 탭')
    stop=threading.Event()
    worker=ht.SignedInDownloader(screen,tmp_path,stop,Mock())
    with pytest.raises(ht.TabInactive):
        worker.wait(lambda p:True,'대기')
    with pytest.raises(DownloadError,match='처음 열었던'):
        worker.wait(lambda p:True,'대기',timeout=0,login=True)
    monkeypatch.setattr(ht.time,'sleep',lambda _:stop.set())
    with pytest.raises(DownloadError,match='사용자가 중단'):
        worker.wait(lambda p:True,'대기',login=True)


@pytest.mark.parametrize('case', ['second','reordered','no-selection','changed','outside','duplicate','untrusted'])
def test_certificate_cells_and_separate_dialog_footer(case):
    from hometax_desktop import Page, DATA_ITEM, DOCUMENT, BUTTON, EDIT
    from hometax_login import OWNER, EXPIRY
    screen=Mock()
    screen.api.CompareElements.side_effect=lambda a,b:a is b
    screen.condition=lambda *roles:roles
    def node(role,name='',aria=''):
        return Mock(CurrentControlType=role,CachedControlType=role,CurrentName=name,CachedName=name,
                    CurrentAriaRole=aria,CurrentAriaProperties='',CachedIsOffscreen=False,
                    CurrentIsOffscreen=False,CurrentIsEnabled=True)
    doc=node(DOCUMENT)
    outer=node(50026)
    dialog=node(50026,'인증서 선택창','dialog')
    body=node(50026)
    submit=node(BUTTON,'확인')
    cancel=node(BUTTON,'취소')
    field=node(EDIT,'인증서 비밀번호 입력')
    field.CurrentIsPassword=True
    value=Mock(CurrentIsReadOnly=False)
    parents={body:dialog,dialog:outer,outer:doc,field:body,submit:dialog}
    screen.api.RawViewWalker.GetParentElement.side_effect=parents.get
    body.FindAll.side_effect=lambda scope,types:uia_array(field) if EDIT in types else uia_array()
    def controls(scope,types):
        if EDIT in types:
            return uia_array(field)
        return uia_array(cancel) if case=='outside' else uia_array(submit,cancel)
    dialog.FindAll.side_effect=controls
    outer.FindAll.side_effect=lambda scope,types:uia_array(field if EDIT in types else submit)
    nodes=[]
    def certificate(owner,date):
        row=node(50026,aria='row')
        label=node(DATA_ITEM,owner,'gridcell')
        expiry=node(DATA_ITEM,date,'gridcell')
        row.FindAll.return_value=uia_array(label,expiry)
        parents.update({label:row,expiry:row,row:body})
        nodes.extend([label,expiry])
        return row,label
    first,personal=certificate('개인(테스트)','2027-01-19')
    personal.CurrentAriaProperties='selected=true'
    target,owner=certificate(OWNER+'(HADO...',EXPIRY)
    certificate(OWNER+'(HAND...','2027-07-15')
    certificate('다른'+OWNER+'(기관)',EXPIRY)
    if case=='duplicate':
        certificate(OWNER,EXPIRY)
    if case=='reordered':
        nodes[:]=nodes[4:]+nodes[:4]
    action=Mock()
    def select():
        personal.CurrentAriaProperties='selected=false'
        if case!='no-selection':
            owner.CurrentAriaProperties='selected=true'
    action.Invoke.side_effect=select
    if case=='changed':
        value.SetValue.side_effect=lambda text:setattr(owner,'CurrentAriaProperties','selected=false')
    if case=='untrusted':
        def guard(doc,node,**kwargs):
            if node is field:
                raise ht.UnverifiedFrame('출처 미확인')
        screen.guard.side_effect=guard
    patterns={(owner,'Invoke'):action,(field,'Value'):value}
    screen.pattern.side_effect=lambda node,name:patterns.get((node,name))
    page=Page(screen,doc,nodes)
    if case=='duplicate':
        with pytest.raises(DownloadError,match='여러 개'):
            page.certificate_row()
        action.Invoke.assert_not_called()
        return
    assert page.certificate_row() is target
    page.select_certificate(target)
    action.Invoke.assert_called_once()
    secret=OneTimePassword('test-only')
    if case in ('second','reordered'):
        page.submit_certificate(target,secret,Mock())
        value.SetValue.assert_called_once_with('test-only')
        screen.invoke.assert_called_once_with(submit)
        assert page.certificate_checks['confirm_sent']
    else:
        with pytest.raises(DownloadError):
            page.submit_certificate(target,secret,Mock())
        screen.invoke.assert_not_called()
        if case=='changed':
            assert [call.args for call in value.SetValue.call_args_list]==[('test-only',),('',)]
        else:
            value.SetValue.assert_not_called()


@pytest.mark.parametrize('reason',['unavailable','embedded','other_origin'])
def test_unverified_password_frame_skips_prompt_and_resumes_all_four(tmp_path,monkeypatch,reason):
    monkeypatch.setattr(ht.time,'sleep',lambda _:None)
    downloads=tmp_path/'Downloads'
    downloads.mkdir()
    prompt=Mock()
    messages=[]
    screen=CertificateScreen(downloads)
    screen.certificate_form=Mock(side_effect=ht.UnverifiedFrame('internal', reason=reason))
    def progress(text):
        messages.append(text)
        if '직접 로그인' in text:
            assert screen.state=='selected'
            prompt.assert_not_called()
            screen.state='home'  # user finished in Chrome
    batch=ht.SignedInDownloader(screen,downloads,threading.Event(),progress,request_password=prompt)
    result=batch.run(tmp_path/'data',2026,11)
    assert batch.frame_issue==reason
    assert screen.certificate_form.call_count==(1 if reason=='other_origin' else 6)
    assert screen.submits==0 and screen.confirmations==4
    assert [r[1] for r in result]==['저장 완료']*4
    assert any('최대 5분' in text for text in messages)
    prompt.assert_not_called()


def test_delayed_certificate_frame_verified_before_requesting_password(tmp_path,monkeypatch):
    monkeypatch.setattr(ht.time,'sleep',lambda _:None)
    screen=CertificateScreen(tmp_path)
    screen.certificate_form=Mock(side_effect=[ht.UnverifiedFrame('loading'),True,True])
    def ask():
        assert screen.certificate_form.call_count==2
        return OneTimePassword('test-only')
    prompt=Mock(side_effect=ask)
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=prompt)
    batch.navigate()
    prompt.assert_called_once()
    assert screen.submits==1 and batch.frame_issue is None


def test_session_completed_during_prompt_discards_password(tmp_path,monkeypatch):
    monkeypatch.setattr(ht.time,'sleep',lambda _:None)
    secret=OneTimePassword('private-test-value')
    screen=CertificateScreen(tmp_path)
    def ask():
        screen.state='home'
        return secret
    batch=ht.SignedInDownloader(screen,tmp_path,threading.Event(),Mock(),request_password=ask)
    batch.navigate()
    assert screen.submits==0 and secret.take()==''
    assert screen.actions[-1]=='합계표 조회'
