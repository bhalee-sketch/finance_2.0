"""Download, verify and prepare updates in the app before one controlled restart."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import qt_ui as tk
from release_update import GITHUB_HOSTS, MAX_ARCHIVE, SETUP_API, UpdateError, install_root, latest_setup, release_metadata
from version_status import version_status
from background_read import BackgroundRead
from in_app_update import prepare_update, restart_command


def check_on_start(root):
    if getattr(root, '_update_check_started', False):
        return
    root._update_check_started = True
    from app_profile import beta_label, source_label
    from app_version import current_version

    current = current_version()
    folder = install_root()
    status = version_status(root)
    if source_label():
        status.set(source_label() + ' · 소스 테스트 · EXE 자동 업데이트 제외')
    elif beta_label():
        status.set(beta_label() + ' · 별도 테스트 설치본 · 자동 업데이트 제외')
    elif current is None:
        status.set('현재 버전 정보를 확인할 수 없습니다.')
    elif folder is None or not getattr(sys, 'frozen', False):
        status.set(f'현재 {current} · 소스 실행')
    else:
        try:
            channel = release_metadata(Path(sys.executable).parent).get('update_channel')
        except (OSError, ValueError, KeyError):
            channel = None
        if os.environ.pop('WORKSPACE_ACTIVATING', ''):
            status.set(f'현재 {current}')
        elif channel == 'manual':
            status.set(f'현재 {current} · 설치 파일로 업데이트')
        else:
            check_for_setup(root, folder, current, status)


def check_for_setup(root, folder, current, status):
    from PySide6 import QtNetwork as N
    from ui_theme import dark_titlebar

    dialog = tk.Toplevel(root, show_on_create=False)
    dialog.title('업데이트 확인')
    dialog.transient(root)
    dialog._q.setWindowFlags(tk.C.Qt.WindowType.Dialog | tk.C.Qt.WindowType.WindowCloseButtonHint)
    dark_titlebar(dialog)

    layout = tk.W.QVBoxLayout(dialog._container())
    layout.setContentsMargins(24, 18, 24, 18)
    layout.setSpacing(12)
    layout.addStretch()
    notice = tk.StringVar(value='최신 버전을 확인하고 있습니다…')
    status.set(f'현재 {current} · 최신 버전 확인 중…')
    message = tk.ttk.Label(dialog, textvariable=notice, wraplength=380)
    message._q.setAlignment(tk.C.Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(message._q)
    progress = tk.ttk.Progressbar(dialog)
    layout.addWidget(progress._q)
    actions = tk.W.QHBoxLayout()
    actions.setSpacing(8)
    actions.addStretch()
    full = tk.ttk.Button(dialog, text='전체 업데이트')
    later = tk.ttk.Button(dialog, text='닫기', command=dialog.destroy)
    update = tk.ttk.Button(dialog, text='업데이트 하기', style='Primary.TButton', state='disabled')
    for button in (full, later, update):
        actions.addWidget(button._q)
    actions.addStretch()
    layout.addLayout(actions)
    layout.addStretch()

    # Measure the widest state before hiding the optional action.
    for control in (message, progress, full, later, update):
        control._q.show()
    dialog.update_idletasks()
    required = layout.sizeHint()
    center = root._q.mapToGlobal(root._q.rect().center())
    screen = (tk.application().screenAt(center) or root._q.screen()).availableGeometry()
    launcher = getattr(root, '_launcher', None)
    if launcher and (launcher.compact or launcher.floating):
        center = screen.center()
    dialog._q.resize(min(screen.width(), required.width()),
                     min(screen.height(), max(136, required.height() + message._q.fontMetrics().height())))
    full._q.hide()
    dialog.grab_set()
    frame = dialog._q.frameGeometry()
    frame.moveCenter(center)
    x = max(screen.left(), min(frame.left(), screen.right() - frame.width() + 1))
    y = max(screen.top(), min(frame.top(), screen.bottom() - frame.height() + 1))
    dialog._q.move(x, y)

    network = N.QNetworkAccessManager(dialog._q)
    preparation = BackgroundRead(dialog, tk.StringVar())
    active = None
    output = None
    full_setup = None

    def cleanup(*_):
        nonlocal active, output
        reply, active = active, None
        if reply is not None:
            reply.abort()
        if output is not None:
            output.cancelWriting()
            output = None

    def dismiss(_):
        cancelled = active is not None
        cleanup()
        if cancelled:
            status.set(f'현재 {current} · 업데이트 취소됨')
    dialog.bind('<Destroy>', dismiss, add='+')

    def failed(error, retry):
        cleanup()
        progress._q.hide()
        notice.set(str(error))
        status.set(f'현재 {current} · 업데이트 미완료')
        update.configure(text='다시 시도', state='normal', command=retry)
        update._q.show()
        if full_setup is not None:
            full._q.show()
        later.configure(text='닫기')
        later._q.show()

    def request(url, consume, complete, retry):
        nonlocal active
        req = N.QNetworkRequest(tk.C.QUrl(url))
        req.setRawHeader(b'User-Agent', b'WorkSpace-Updater')
        req.setTransferTimeout(30000)
        req.setAttribute(N.QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         N.QNetworkRequest.RedirectPolicy.UserVerifiedRedirectPolicy)
        reply = network.get(req)
        active = reply
        reply.setReadBufferSize(1024 * 1024)

        def redirect(new_url):
            if active is not reply:
                return
            if new_url.scheme() == 'https' and new_url.host() in GITHUB_HOSTS:
                reply.redirectAllowed.emit()
            else:
                failed('지원하지 않는 다운로드 주소입니다.', retry)

        def read():
            if active is reply:
                try:
                    consume(bytes(reply.readAll()))
                except (OSError, ValueError) as error:
                    failed(error, retry)

        def finished():
            nonlocal active
            reply.deleteLater()
            if active is not reply:
                return
            if reply.error() != N.QNetworkReply.NetworkError.NoError:
                failed(reply.errorString(), retry)
                return
            read()
            if active is not reply:
                return
            active = None
            try:
                complete()
            except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
                failed(error, retry)

        reply.redirected.connect(redirect)
        reply.readyRead.connect(read)
        reply.finished.connect(finished)
        return reply

    def read_small(url, limit, done, retry):
        data = bytearray()
        def collect(block):
            if len(data) + len(block) > limit:
                raise UpdateError('업데이트 정보가 너무 큽니다.')
            data.extend(block)
        request(url, collect, lambda: done(bytes(data)), retry)

    def prepare(target, version, retry):
        progress.start()
        notice.set('업데이트를 준비하고 있습니다.\n완료되면 Work Space가 자동으로 다시 시작됩니다.')
        status.set(f'새 버전 {version} · 업데이트 준비 중')

        def restart(_):
            try:
                subprocess.Popen(restart_command(folder, version), cwd=folder,
                                 env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1'))
            except OSError as error:
                failed(error, retry)
                return
            status.set('새 버전으로 다시 시작합니다.')
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            root.destroy()

        def not_ready(error):
            failed(f'기존 버전을 유지합니다. {error}', retry)

        preparation.run(lambda: prepare_update(folder, current, version, target),
                        restart, not_ready, show_dialog=False)

    def download(setup):
        nonlocal output
        version, url = setup
        filename = url.rsplit('/', 1)[-1]
        full._q.hide()
        update.configure(state='disabled')
        update._q.hide()
        later._q.hide()
        dialog.title('Work Space 업데이트')
        notice.set(f'{version} 업데이트를 내려받고 있습니다…')
        status.set(f'새 버전 {version} · 다운로드 중')
        progress._q.show()
        progress.start()
        target = folder / 'downloads' / filename
        retry = lambda: download(setup)
        try:
            target.parent.mkdir(exist_ok=True)
            output = tk.C.QSaveFile(str(target))
            if not output.open(tk.C.QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(output.errorString())
        except OSError as error:
            failed(error, retry)
            return
        digest = hashlib.sha256()
        received = 0

        def write(block):
            nonlocal received
            received += len(block)
            if received > MAX_ARCHIVE:
                raise UpdateError('설치 파일 크기 제한을 초과했습니다.')
            if output.write(block) != len(block):
                raise OSError(output.errorString())
            digest.update(block)

        def verify(data):
            nonlocal output
            fields = data.decode('ascii').split()
            if (len(fields) != 2 or fields[1] != filename or not re.fullmatch('[0-9a-f]{64}', fields[0])
                    or not received or digest.hexdigest() != fields[0]):
                raise UpdateError('설치 파일 검증에 실패했습니다. 다시 다운로드해 주세요.')
            if not output.commit():
                raise OSError(output.errorString())
            output = None
            prepare(target, version, retry)

        def downloaded():
            notice.set('다운로드 완료 · 업데이트 파일 확인 중…')
            read_small(url + '.sha256', 512, verify, retry)

        reply = request(url, write, downloaded, retry)
        def show_progress(count, total):
            if active is not reply:
                return
            if total > 0:
                progress._q.setRange(0, 100)
                progress._q.setValue(min(100, count * 100 // total))
            amount = f'{min(100, count * 100 // total)}%' if total > 0 else f'{count / (1024**2):,.1f} MB'
            notice.set(f'{version} 업데이트 다운로드 중  ·  {amount}\n완료되면 자동으로 다시 시작됩니다.')
        reply.downloadProgress.connect(show_progress)

    def checked(data):
        nonlocal full_setup
        releases = json.loads(data)
        setup = latest_setup(current, releases)
        progress._q.hide()
        if setup:
            method = '전체 업데이트'
            if '/WorkSpace-Patch-' in setup[1]:
                method = '변경 파일만 받기'
                full_setup = latest_setup(current, releases, prefer_patch=False)
                full.configure(command=lambda: download(full_setup))
            notice.set(f'현재 {current} → 새 버전 {setup[0]}  ·  {method}\n업데이트 후 자동으로 다시 시작됩니다.')
            status.set(f'새 버전 {setup[0]} · 업데이트 가능')
            update.configure(text='업데이트 하기', state='normal', command=lambda: download(setup))
            later.configure(text='나중에')
        else:
            notice.set('현재 최신 버전을 사용하고 있습니다.')
            status.set(f'현재 {current} · 최신 버전입니다.')
            dialog.after(500, dialog.destroy)

    def check():
        update.configure(state='disabled')
        notice.set('최신 버전을 확인하고 있습니다…')
        progress._q.show()
        progress.start()
        read_small(SETUP_API + '/releases?per_page=30', 2 * 1024 * 1024, checked, check)

    check()
