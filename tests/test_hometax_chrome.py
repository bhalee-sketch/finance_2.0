from unittest.mock import Mock

import pytest

from hometax_chrome import choose_hometax_tab, connect_current, receive_current_download
from hometax_download import BrowserDownloader, DownloadError, HOME
from hometax_login import CertificateLogin, OneTimePassword
from hometax_window import notice_text


def page(url=HOME, parent=None):
    result = Mock(url=url)
    result.opener.return_value = parent
    result.is_closed.return_value = False
    return result


def test_current_chrome_uses_approved_connection_and_scoped_pages():
    chromium = Mock()
    browser = connect_current(chromium)
    chromium.connect_over_cdp.assert_called_once_with('remote-debugging://chrome', no_defaults=True, timeout=30000)
    unrelated = page('https://hometax.go.kr.example.com/')
    root = page()
    child = page('https://www.hometax.go.kr/notice',root)
    context = Mock(pages=[unrelated,root,child])
    browser.contexts = [context]
    tabs = choose_hometax_tab(browser)
    BrowserDownloader(tabs,shared=True)
    assert tabs.pages == [root,child]
    unrelated.on.assert_not_called()
    context.new_page.assert_not_called()
    root.bring_to_front.assert_called_once()
    child.is_closed.return_value = True
    assert tabs.pages == [root]
    context.pages.append(page())
    with pytest.raises(DownloadError,match='여러 개'):
        choose_hometax_tab(browser)
    context.pages = [unrelated]
    assert choose_hometax_tab(browser).root == context.new_page.return_value


def test_denied_connection_no_fallback_or_sensitive_diagnostic():
    chromium = Mock()
    chromium.connect_over_cdp.side_effect = RuntimeError('private data')
    with pytest.raises(DownloadError,match='연결') as exc:
        connect_current(chromium)
    assert 'private data' not in str(exc.value)
    chromium.launch.assert_not_called()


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


def test_current_download_matches_its_own_frame_and_keeps_original(tmp_path):
    context = Mock(pages=[page()])
    context.new_cdp_session.return_value.send.return_value={'frameTree':{'frame':{'url':HOME,'id':'active'}}}
    session = context.context.browser.new_browser_cdp_session.return_value
    listeners = {}
    session.on.side_effect = lambda name,callback:listeners.update({name:callback})
    downloader = Mock(context=context)
    original = tmp_path/'original.xlsx'
    original.write_bytes(b'report')
    def click(button):
        for frame in ('another-tab','active'):
            listeners['Browser.downloadWillBegin']({'frameId':frame,'guid':frame,'url':'blob:'+HOME+'example'})
            listeners['Browser.downloadProgress']({'guid':frame,'state':'completed','filePath':str(original)})
    downloader.click.side_effect = click
    result = receive_current_download(downloader,Mock(),tmp_path,'매입계산서')
    assert result != original
    assert result.read_bytes() == original.read_bytes() == b'report'
    session.detach.assert_called_once()


def test_denied_ui_connection_clears_password_and_reenables_selection(tmp_path, monkeypatch):
    import time
    import qt_ui as q
    import hometax_ui
    secret = OneTimePassword('test-only')
    monkeypatch.setattr(hometax_ui, 'ask_certificate_password', lambda parent:secret)
    denied = Mock(side_effect=DownloadError('Chrome 연결 거부'))
    monkeypatch.setattr(hometax_ui, 'connect_current', denied)
    root = q.Tk()
    try:
        hometax_ui.open_hometax(root,tmp_path,'2026',11,lambda w,x,y:w.geometry(f'{x}x{y}'),Mock())
        window = next(w for w in root.children.values() if isinstance(w,q.Toplevel))
        mode = window._q.findChild(q.W.QCheckBox)
        assert mode.isChecked()
        login = next(b for b in window._q.findChildren(q.W.QPushButton) if b.text()=='로그인 · 4종 받기')
        login.click()
        deadline = time.monotonic()+10
        while time.monotonic()<deadline and not mode.isEnabled():
            q.application().processEvents()
            time.sleep(.01)
        denied.assert_called_once()
        assert login.isEnabled() and mode.isEnabled()
        assert secret.take()==''
        mode.click()
        assert any(b.text()=='Chrome 열기 · 직접 로그인' for b in window._q.findChildren(q.W.QPushButton))
    finally:
        root.destroy()
