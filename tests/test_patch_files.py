import pytest

from patch_files import file_manifest, prepare_patch
from release_update import REPOSITORY, atomic_json, current_state
from scripts.build_patch import build


def install_fixture(root, version, files):
    folder = root / 'versions' / version
    for name, data in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    atomic_json(root / 'current.json', {'current': version})
    atomic_json(folder / 'release.json', {
        'version': version, 'repository': REPOSITORY, 'launcher_protocol': 1, 'platform': 'windows-x64'})
    return folder


def test_patch_only_ships_changes_and_preserves_the_active_install(tmp_path):
    root, full, bundle = (tmp_path / name for name in ('installed', 'full', 'delta'))
    old = install_fixture(root, '3.4.6', {'WorkSpaceApp.exe': b'old exe', 'db/ledger': b'original', 'obsolete': b''})
    new = install_fixture(full, '3.4.7', {'WorkSpaceApp.exe': b'new exe', 'db/ledger': b'original', 'new': b'new'})
    build(root, full, bundle)
    assert set(file_manifest(bundle / 'changed')) == {'WorkSpaceApp.exe', 'new', 'release.json'}
    target = root / 'versions' / '3.4.7'
    (old / 'db/ledger').write_bytes(b'damaged')
    with pytest.raises(ValueError):
        prepare_patch(root, bundle, '3.4.7')
    assert not target.exists() and current_state(root)['current'] == '3.4.6'
    (old / 'db/ledger').write_bytes(b'original')
    prepare_patch(root, bundle, '3.4.7')
    prepare_patch(root, bundle, '3.4.7')
    assert file_manifest(target) == file_manifest(new) and (old / 'obsolete').exists()
    atomic_json(root / 'current.json', {'current': '3.4.5'})
    with pytest.raises(ValueError):
        prepare_patch(root, bundle, '3.4.7')


@pytest.mark.parametrize('patch', [True, False])
def test_verified_in_app_preparation_then_activation_or_rollback(tmp_path, monkeypatch, patch):
    import shutil
    import in_app_update
    from installed_launcher import activate
    from release_update import UpdateError

    root, full, bundle = (tmp_path / name for name in ('installed app', 'full', 'delta'))
    old = install_fixture(root, '3.5.22', {'WorkSpaceApp.exe': b'old', 'db/ledger': b'original'})
    new = install_fixture(full, '3.5.23', {'WorkSpaceApp.exe': b'new', 'db/ledger': b'original'})
    (root/'WorkSpace.exe').write_bytes(b'launcher')
    build(root, full, bundle)
    package = tmp_path / ('WorkSpace-Patch-3.5.22-to-3.5.23-x64.exe' if patch else 'WorkSpace-Setup-3.5.23-x64.exe')

    def unpack(path, directory):
        assert path == package and current_state(root)['current'] == '3.5.22'
        if patch:
            shutil.copytree(bundle, directory, dirs_exist_ok=True)
        else:
            shutil.copytree(new, directory/'versions'/'3.5.23')

    monkeypatch.setattr(in_app_update, 'unpack_update', unpack)
    for _ in range(2):
        in_app_update.prepare_update(root, '3.5.22', '3.5.23', package)
        assert current_state(root) == {'current': '3.5.22'}
        assert file_manifest(root/'versions'/'3.5.23') == file_manifest(new)
        assert (old/'WorkSpaceApp.exe').read_bytes() == b'old'
        assert not list((root/'versions').glob('.update-*'))

    attempts = []
    def start(folder, version):
        assert current_state(folder)['current'] == '3.5.22'
        attempts.append(version)
        return version == '3.5.22'

    with pytest.raises(UpdateError, match='이전 버전으로 복구'):
        activate(root, '3.5.23', start)
    assert attempts == ['3.5.23', '3.5.22']
    assert current_state(root) == {'current': '3.5.22'}
    assert not (root/'pending.json').exists()
    assert activate(root, '3.5.23', lambda *_: True)
    assert current_state(root) == {'current': '3.5.23', 'previous': '3.5.22'}


def test_unpack_is_silent_and_cannot_change_current_version_on_error(tmp_path, monkeypatch):
    import in_app_update
    from release_update import UpdateError
    from types import SimpleNamespace

    root = tmp_path/'Work Space'
    install_fixture(root, '3.5.22', {'WorkSpaceApp.exe': b'old'})
    (root/'WorkSpace.exe').touch()
    def failed(command, *, executable, cwd, timeout):
        assert command.endswith(f' /S /PREPARE=1 /D={cwd}')
        assert cwd.parent == root/'versions' and (cwd/'.workspace-stage').exists()
        assert executable.endswith('WorkSpace-Setup-3.5.23-x64.exe')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(in_app_update.subprocess, 'run', failed)
    with pytest.raises(UpdateError, match='압축'):
        in_app_update.prepare_update(root, '3.5.22', '3.5.23', tmp_path/'WorkSpace-Setup-3.5.23-x64.exe')
    assert current_state(root) == {'current': '3.5.22'}
    assert not (root/'versions'/'3.5.23').exists()
    assert not list((root/'versions').glob('.update-*'))
