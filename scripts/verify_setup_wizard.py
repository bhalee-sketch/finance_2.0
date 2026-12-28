"""Windows release checks for in-app preparation and older clients' automatic handoff."""
import ctypes
from contextlib import contextmanager
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from in_app_update import prepare_update, restart_command
from patch_files import file_manifest
from release_update import atomic_json, current_state, release_path


@contextmanager
def previous_instance():
    with subprocess.Popen([sys.executable, __file__, '--previous-instance'],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as previous:
        try:
            assert previous.stdout.readline().strip() == b'ready'
            yield previous
        finally:
            previous.stdin.close()


def verify_restart(root, previous, base, version):
    # Exercise the real launcher with a live handoff PID, without running Setup.
    command = restart_command(root, version)
    command[-1] = str(previous.pid)
    launcher = subprocess.Popen(command, cwd=root, env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1'))
    try:
        time.sleep(2)
        assert launcher.poll() is None and current_state(root)['current'] == base
        previous.stdin.close()
        assert previous.wait(timeout=10) == 0
        assert launcher.wait(timeout=90) == 0
        assert current_state(root) == {'current':version, 'previous':base}
        assert not (root/'pending.json').exists()
        print('In-app restart and ready marker verified:', base, '->', version, flush=True)
    finally:
        if launcher.poll() is None:
            launcher.terminate()
            launcher.wait(timeout=10)
        # Only close the application started from this disposable test directory.
        app = release_path(root, version)/'WorkSpaceApp.exe'
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                        "$p = Get-Process WorkSpaceApp -ErrorAction SilentlyContinue | "
                        "Where-Object { $_.Path -eq $env:TEST_APP_PATH }; "
                        "if (!$p) { exit 1 }; foreach ($app in $p) { $app.Kill(); if (!$app.WaitForExit(20000)) { exit 2 } }"],
                       env=dict(os.environ, TEST_APP_PATH=str(app)), check=True, timeout=30)


def verify_setup(installer, folder):
    payload = Path(os.environ['WORKSPACE_PAYLOAD'])
    version = current_state(payload)['current']
    base = current_state(folder)['current']
    expected = file_manifest(release_path(payload, version))
    # Keep the old process and its application mutex alive throughout preparation.
    with TemporaryDirectory(dir=folder.parent, prefix='test update ') as directory, previous_instance() as previous:
        root = Path(directory)
        if base == version:  # Full package test following a fresh install.
            base = '0.0.0'
            release_path(root, base).mkdir(parents=True)
        else:
            import shutil
            shutil.copytree(release_path(folder, base), release_path(root, base), copy_function=os.link)
        os.link(payload/'WorkSpace.exe', root/'WorkSpace.exe')
        atomic_json(root/'current.json', {'current': base})
        prepare_update(root, base, version, installer)
        assert file_manifest(release_path(root, version)) == expected
        assert current_state(root)['current'] == base
        assert previous.poll() is None
        verify_restart(root, previous, base, version)
    with previous_instance() as previous:
        verify_legacy_update(installer, folder, previous, version)


def verify_legacy_update(installer, folder, previous, version):
    # 3.5.22 and earlier use /AUTORESTART. No wizard buttons can be required.
    command = subprocess.list2cmdline([installer, '/AUTORESTART=1', f'/WAITPID={previous.pid}'])
    process = subprocess.Popen(command + ' /D=' + str(folder), executable=str(installer))
    try:
        time.sleep(2)
        assert process.poll() is None, 'Setup did not wait for the previous process.'
        previous.stdin.close()
        assert previous.wait(timeout=10) == 0
        if process.wait(timeout=150) != 0:
            raise RuntimeError('Automatic update failed.')
        deadline = time.monotonic() + 70
        while time.monotonic() < deadline:
            if current_state(folder)['current'] == version:
                return
            time.sleep(.2)
        raise RuntimeError('The launcher did not activate the update.')
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


if __name__ == '__main__':
    if sys.argv[1:] == ['--previous-instance']:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        if not kernel.CreateMutexW(None, False, r'Local\WorkSpaceRunning'):
            raise ctypes.WinError(ctypes.get_last_error())
        print('ready', flush=True)
        sys.stdin.buffer.read(1)
    else:
        verify_setup(Path(sys.argv[1]), Path(sys.argv[2]))
