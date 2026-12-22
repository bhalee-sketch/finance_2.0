import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

from hometax_download import DOWNLOAD_ORDER, DownloadError
from hometax_save import export_paths, export_verified


def test_personal_copies_preserve_workbooks_and_prevent_overwrite(tmp_path):
    month=tmp_path/'2026'/'11월'
    month.mkdir(parents=True)
    other=tmp_path/'내 파일'
    other.mkdir()
    names={kind:f'11월_{kind}' for kind in DOWNLOAD_ORDER}
    paths=export_paths(other,names,month)
    rows=[]
    for i,kind in enumerate(DOWNLOAD_ORDER):
        path=month/('홈택스'+kind+('.xls' if i%2 else '.xlsx'))
        path.write_bytes(kind.encode())
        rows.append((kind,'기존 파일 유지' if i%2 else '저장 완료',str(path)))
    stop=threading.Event()
    results=export_verified(rows,paths,stop)
    for i,(kind,state,detail) in enumerate(results):
        source=Path(rows[i][2])
        assert Path(detail)==other/(names[kind]+source.suffix)
        assert Path(detail).read_bytes()==source.read_bytes()==kind.encode()
    assert export_verified(rows,paths,stop)==results
    occupied=Path(results[0][2])
    occupied.write_bytes(b'keep')
    retry=export_verified(rows,paths,stop)
    assert retry[0][1]=='추가 저장 중단' and occupied.read_bytes()==b'keep'
    assert retry[1:]==results[1:]


@pytest.mark.parametrize('name',['', 'a/b', '..', 'NUL', 'a:b', 'x*', '매출세금계산서.xlsx', 'a\\b'])
def test_invalid_or_duplicate_name_rejected(tmp_path,name):
    names={kind:kind for kind in DOWNLOAD_ORDER}
    names[DOWNLOAD_ORDER[0]]=name
    with pytest.raises(DownloadError):
        export_paths(tmp_path,names,tmp_path/'11월')


def test_month_folder_protected_and_failed_reports_not_copied(tmp_path):
    names={kind:kind for kind in DOWNLOAD_ORDER}
    with pytest.raises(DownloadError,match='월 폴더'):
        export_paths(tmp_path,names,tmp_path)
    rows=[(DOWNLOAD_ORDER[0],'중단','다운로드 실패')]
    assert export_verified(rows,{},threading.Event())==rows


def test_save_settings_dialog(tmp_path,monkeypatch):
    import qt_ui as q
    import hometax_ui
    root=q.Tk()
    try:
        monkeypatch.setattr(hometax_ui.filedialog,'askdirectory',Mock(return_value=str(tmp_path)))
        def interact(dialog):
            q.application().processEvents()
            buttons={b.text():b for b in dialog._q.findChildren(q.W.QPushButton)}
            buttons['폴더 선택'].click()
            edits=[e for e in dialog._q.findChildren(q.W.QLineEdit) if not e.isReadOnly()]
            assert len(edits)==4
            for i,e in enumerate(edits):
                e.setText(f'파일{i}')
            buttons['적용'].click()
        monkeypatch.setattr(root,'wait_window',interact)
        options=hometax_ui.choose_save_options(root,tmp_path/'11월',None,lambda w,x,y:w.geometry(f'{x}x{y}'))
        assert options==(str(tmp_path),{k:f'파일{i}' for i,k in enumerate(DOWNLOAD_ORDER)})
    finally:
        root.destroy()
