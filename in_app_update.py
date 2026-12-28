"""Prepare a verified update while the current version keeps running."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from patch_files import file_manifest, prepare_patch
from release_update import UpdateError, current_state, release_metadata, release_path, version_key


def unpack_update(package, directory):
    # /D is a special NSIS argument. It must be unquoted and last, even with spaces.
    (directory / '.workspace-stage').touch(exist_ok=False)
    command = subprocess.list2cmdline([str(package), '/S', '/PREPARE=1'])
    try:
        result = subprocess.run(command + ' /D=' + str(directory), executable=str(package),
                                cwd=directory, timeout=300)
    except subprocess.TimeoutExpired as exc:
        raise UpdateError('업데이트 준비 시간이 초과되었습니다.') from exc
    if result.returncode:
        raise UpdateError('업데이트 압축을 풀지 못했습니다. 저장 공간을 확인하세요.')


def prepare_update(root, current, version, package):
    """Extract only into a private directory. Activation belongs to the launcher."""
    root, package = Path(root), Path(package)
    if version_key(version) <= version_key(current) or current_state(root)['current'] != current:
        raise UpdateError('실행 중인 버전이 변경되었습니다. 다시 실행해 주세요.')
    if not (root / 'WorkSpace.exe').is_file():
        raise UpdateError('Work Space 실행기를 찾을 수 없습니다.')
    patch = f'WorkSpace-Patch-{current}-to-{version}-x64.exe'
    if package.name not in (patch, f'WorkSpace-Setup-{version}-x64.exe'):
        raise UpdateError('업데이트 대상 파일을 확인하세요.')
    target = release_path(root, version)
    with TemporaryDirectory(prefix='.update-', dir=target.parent) as temporary:
        stage = Path(temporary)
        unpack_update(package, stage)
        if package.name == patch:
            prepare_patch(root, stage, version)
        else:
            candidate = release_path(stage, version)
            if release_metadata(candidate)['version'] != version:
                raise UpdateError('업데이트 대상 버전이 다릅니다.')
            if target.exists():
                if file_manifest(target) != file_manifest(candidate):
                    raise UpdateError('이미 준비된 버전의 파일이 일치하지 않습니다.')
            else:
                candidate.rename(target)
    if current_state(root)['current'] != current:
        raise UpdateError('기존 버전을 다시 확인해 주세요.')


def restart_command(root, version):
    return [str(Path(root) / 'WorkSpace.exe'), '--activate', version, str(os.getpid())]
