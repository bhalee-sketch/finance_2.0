"""Optional named copies of HomeTax workbooks. Keep the monthly verification inputs intact."""
from pathlib import Path, PureWindowsPath
import re
import shutil

from hometax_download import READY_STATES, DOWNLOAD_ORDER, DownloadError


def export_paths(folder, names, month_folder):
    folder = Path(folder)
    if not folder.is_dir() or not folder.is_absolute():
        raise DownloadError('저장할 폴더를 선택하세요.')
    if folder.resolve() == Path(month_folder).resolve():
        raise DownloadError('검증용 월 폴더에는 4종만 있어야 합니다. 추가 저장할 다른 폴더를 선택하세요.')
    paths = {}
    seen = set()
    for kind in DOWNLOAD_ORDER:
        name = names[kind].strip()
        if Path(name).suffix.lower() in ('.xlsx', '.xlsm', '.xls'):
            name = Path(name).stem
        if (not name or name.endswith(('.', ' ')) or name.startswith('~$')
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
                or PureWindowsPath(name).is_reserved()):
            raise DownloadError(f'{kind} 파일명을 확인하세요. 경로와 특수문자는 사용할 수 없습니다.')
        if name.casefold() in seen:
            raise DownloadError('네 가지 파일명을 서로 다르게 입력하세요.')
        paths[kind] = folder/name
        seen.add(name.casefold())
    return paths


def save_copy(source, base):
    source = Path(source)
    target = base.with_name(base.name+source.suffix.lower())
    # Never replace an existing file, even if another process just created it.
    try:
        with source.open('rb') as incoming, target.open('xb') as output:
            try:
                shutil.copyfileobj(incoming, output)
                output.flush()
            except OSError:
                output.close()
                target.unlink(missing_ok=True)
                raise
    except FileExistsError:
        if (not target.is_symlink() and target.is_file() and target.stat().st_size == source.stat().st_size):
            with source.open('rb') as a, target.open('rb') as b:
                while chunk := a.read(1024*1024):
                    if chunk != b.read(len(chunk)):
                        break
                else:
                    return target
        raise DownloadError(f'{target.name} 파일이 이미 있습니다. 다른 파일명을 입력하세요.') from None
    return target


def export_verified(rows, paths, stop):
    result = []
    for kind, state, detail in rows:
        if state in READY_STATES:
            try:
                if stop.is_set():
                    raise DownloadError('사용자가 중단했습니다.')
                target = save_copy(detail, paths[kind])
                detail = str(target)
            except (DownloadError,OSError) as exc:
                state = '추가 저장 중단·원본 유지' if '원본 유지' in state else '추가 저장 중단'
                detail = f'{kind} 검증용 파일 유지 · {exc}'
        result.append((kind,state,detail))
    return result
