"""Exercise the Windows accessibility adapter in an isolated Chrome with a local invoice form."""
import base64
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hometax_chrome import SignedInDownloader
from hometax_desktop import desktop
from hometax_download import DownloadError
from verifier import KINDS

HTML = """<!doctype html><meta charset="UTF-8"><title>홈택스 UI test</title>
<button>로그아웃</button>
<button onclick="show('links')">나의 메뉴</button>
<div hidden id="links"><a href="#" onclick="show('report');return false">합계표 조회</a></div>
<section id="report" hidden>
<h2>합계표 조회</h2>
<label><input type="radio" name="tax" value="세금계산서">전자세금계산서</label>
<label><input type="radio" name="tax" value="계산서">전자계산서</label>
<label><input type="radio" name="side" value="매입">매입</label>
<label><input type="radio" name="side" value="매출">매출</label>
<label><input type="radio" name="period">월별</label>
<select id="year"><option>2025년</option><option>2026년</option></select>
<select id="month"><option>1월</option><option>11월</option></select>
<select aria-label="별도 목록"><option>거래처상호</option></select>
<button onclick="query()">조회</button>
<div id="result" hidden>거래기간 : 2026.11.01 ~ 2026.11.30
<button onclick="openDetails()">명세서 조회</button>
<button id="file" onclick="if(ready)show('popup');else resetView()">파일내려받기</button>
<button onclick="resetView()">명세서 출력</button>
<div id="sortBar" hidden>
<select id="sortKey"><option>거래처상호</option><option>거래처등록번호</option></select>
<select><option>오름차순</option></select>
<select><option>10</option></select>
<button onclick="ready=chosen.startsWith('매입') && get('sortKey').selectedIndex===1">확인</button>
</div></div>
<div id="popup" hidden>내려받기 파일 종류 선택 검색 총 건수 : 1
<select><option>1~1</option></select>
<button onclick="save()">엑셀</button><button onclick="resetView()">취소</button></div>
</section>
<script>
const get=id=>document.getElementById(id);
const show=id=>setTimeout(()=>get(id).hidden=false,250);
const files=WORKBOOKS;
let chosen,ready=false;
function query(){
 if(get('year').value!='2026년'||get('month').value!='11월'||!document.querySelector('[name=period]:checked')) return;
 chosen=document.querySelector('[name=side]:checked').value+document.querySelector('[name=tax]:checked').value;
 ready=false;
 get('sortKey').selectedIndex=0;
 show('result');
}
function openDetails(){
 ready=chosen.startsWith('매출');
 get('sortBar').hidden=false;
}
function save(){
 const a=document.createElement('a');
 a.download=chosen+'.xlsx';
 a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(files[chosen]), c=>c.charCodeAt(0))]));
 a.click();
}
function resetView(){for(const id of ['popup','sortBar','result'])get(id).hidden=true;}
</script>"""


def workbook(kind):
    wb = Workbook()
    sheet = wb.active
    sheet['A1'] = kind
    sheet['A2'] = '거래기간 : 2026.11.01 ~ 2026.11.30'
    sheet['B9'], sheet['C9'], sheet['E9'] = '등록번호', '상호', '공급가액'
    if '세금' in kind:
        sheet['F9'], sheet['G9'] = '세액', '합계'
    sheet.append([None, '0000000000', '테스트', None, 100, 10, 110])
    buffer = io.BytesIO()
    wb.save(buffer)
    wb.close()
    return base64.b64encode(buffer.getvalue()).decode()


def fixture(folder):
    page = folder/'test.html'
    html = HTML
    if sys.platform == 'win32':
        # Test radios where the visible label has no HTML "for" association.
        html = html.replace('<label><input type="radio" name="tax" value="세금계산서">전자세금계산서</label>',
                            '<input type="radio" name="tax" value="세금계산서" checked><span>전자세금계산서</span>')
    page.write_text(html.replace('WORKBOOKS', json.dumps({k:workbook(k) for k in KINDS})), encoding='utf-8')
    return page


def serve_fixture(folder):
    page = fixture(folder)
    files = {f'/{i}.xlsx':base64.b64decode(workbook(kind)) for i,kind in enumerate(KINDS)}
    html = page.read_text(encoding='utf-8')
    start = html.index(' const a=document.createElement(')
    end = html.index('function resetView()',start)
    html = html[:start]+' location.href="/"+Object.keys(files).indexOf(chosen)+".xlsx"; }'+html[end:]
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/':
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                data = html.encode()
            elif self.path in files:
                self.server.requested.append(self.path)
                self.send_response(200)
                self.send_header('Content-Disposition','attachment; filename="report'+self.path[1:]+'"')
                self.send_header('Content-Type','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                data = files[self.path]
            else:
                self.send_error(404)
                return
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    server = ThreadingHTTPServer(('127.0.0.1', 0),Handler)
    server.requested = []
    server.files = files
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def check_windows(folder):
    chrome = Path(os.environ['ProgramFiles'])/'Google/Chrome/Application/chrome.exe'
    downloads = folder/'downloads'
    downloads.mkdir()
    server = serve_fixture(folder)
    url = f'http://127.0.0.1:{server.server_port}/'
    profile = folder/'test-profile'
    config = profile/'Default'/'Preferences'
    config.parent.mkdir(parents=True)
    # Model a user who approved multiple files from this one test origin.
    # Only the disposable profile knows this randomly assigned loopback port.
    config.write_text(json.dumps({
        'download': {'default_directory':str(downloads),'prompt_for_download':False},
        'profile': {'content_settings': {'exceptions': {'automatic_downloads': {
            url.rstrip('/')+',*': {'setting':1}
        }}}}
    }))
    def open_test_tab():
        # Send only the local fixture URL to the same isolated Chrome profile.
        subprocess.run([str(chrome), '--user-data-dir='+str(profile),url],timeout=15)

    proc = subprocess.Popen([str(chrome), '--no-first-run', '--no-default-browser-check',
                             '--user-data-dir='+str(profile),url])
    try:
        # Only this temporary local fixture can be selected, never a real Chrome tab.
        with patch('hometax_desktop.is_hometax', lambda address:address==url), desktop() as screen:
            deadline = time.monotonic()+20
            while True:
                try:
                    if screen.select_window():
                        break
                    raise DownloadError('Chrome 창 대기')
                except DownloadError:
                    if time.monotonic()>=deadline:
                        raise
                    time.sleep(.4)
            original_window = screen.main.CurrentNativeWindowHandle
            existing = set(screen.browser_tabs(screen.main))
            assert existing, 'Chrome native tab strip not found'
            def no_password():
                raise AssertionError('A signed-in session must not prompt for a password')
            batch = SignedInDownloader(screen, downloads, threading.Event(), print, request_password=no_password)
            batch.navigate()
            assert set(screen.browser_tabs(screen.main)) == existing
            # Simulate an inactive HomeTax tab. Chrome still has a session in the new tab.
            batch = SignedInDownloader(screen, downloads, threading.Event(), print, request_password=no_password)
            with patch.object(screen, 'select_window', return_value=False), patch('hometax_desktop.launch_home', open_test_tab):
                batch.navigate()
            assert screen.main.CurrentNativeWindowHandle == original_window
            assert set(screen.browser_tabs(screen.main)) > existing
            form = batch.wait(lambda p:p.selected('전자세금계산서'), 'initial selection not recognized', 5)
            form.radio('전자계산서')
            batch.wait(lambda p:p.selected('전자계산서'), 'selection did not change', 5)
            def report_failure(folder, exc):
                raise exc
            batch.save_diagnostic = report_failure
            from hometax_chrome import receive
            from functools import partial
            with patch('hometax_chrome.receive', partial(receive, timeout=15)):
                results = batch.run(folder/'settings',2026,11)
            for kind, state, message in results:
                if state != '저장 완료':
                    info = next((folder/'settings').rglob('화면진단.json'), None)
                    detail = json.loads(info.read_text(encoding='utf-8')) if info else {}
                    raise RuntimeError(f'{kind}: {state} {message} {detail}')
                assert Path(message) == folder/'settings'/'2026'/'11월'/f'홈택스{kind}.xlsx'
                assert Path(message).read_bytes() == server.files[f'/{KINDS.index(kind)}.xlsx']
            assert not list(downloads.glob('*.xlsx'))
            assert server.requested == ['/0.xlsx','/2.xlsx','/1.xlsx','/3.xlsx'], server.requested
            print('HomeTax Chrome UIA: 4/4')
    except Exception as exc:
        import traceback
        detail = ' | '.join(traceback.format_exc().splitlines()[-10:])
        info = (server.requested, [file.suffix for file in downloads.iterdir()])
        raise RuntimeError('UIA check: '+detail+' Requests and downloads: '+repr(info)) from exc
    finally:
        server.shutdown()
        server.server_close()
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        check_windows(Path(directory).resolve())
