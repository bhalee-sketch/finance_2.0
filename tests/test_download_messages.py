"""Check the actual Qt result rows and status after the worker has returned."""
import time
from unittest.mock import Mock

import pytest

import hometax_ui
import qt_ui as q
import school_export_ui as school


def finish(window, ready):
    deadline = time.monotonic() + 5
    while not ready() and time.monotonic() < deadline:
        q.application().processEvents()
        time.sleep(.01)
    assert ready()
    labels = [w.text() for w in window._q.findChildren(q.W.QLabel)]
    model = window._q.findChild(q.W.QTableView).model()
    rows = [tuple(model.index(r, c).data() for c in range(3)) for r in range(model.rowCount())]
    return labels, rows


@pytest.mark.parametrize('failed', [False, True])
def test_school_results(tmp_path, monkeypatch, failed):
    def run(self, folder, kinds):
        paths = []
        for kind in kinds:
            self.progress(kind, '저장 중', '')
            if failed and paths:
                raise school.ExportError('학사 파일 검증 실패')
            paths.append(folder / (kind + '.xls'))
            self.progress(kind, '저장 완료', str(paths[-1]))
        return paths

    monkeypatch.setattr(school, 'WindowsSchool', Mock())
    monkeypatch.setattr(school.ExportRunner, 'run', run)
    root = q.Tk()
    try:
        school.open_school_export(root, tmp_path, '2026', 11, Mock())
        window = next(w for w in root.children.values() if isinstance(w, q.Toplevel))
        labels, rows = finish(window, lambda: not school.RUN_LOCK.locked())
        assert rows[0][1:] == ('저장 완료', '')
        if failed:
            assert '학사 파일 검증 실패' in labels
            assert rows[1][1:] == ('중단', '학사 파일 검증 실패')
        else:
            assert '학사 자료 내려받기 완료' in labels
            assert str(tmp_path) not in str((labels, rows))
    finally:
        root.destroy()


@pytest.mark.parametrize('last', ['저장 완료', '저장 완료·원본 유지', '추가 저장 중단'])
def test_hometax_results(tmp_path, monkeypatch, last):
    results = [(k, '기존 파일 유지' if i == 0 else '저장 완료', str(tmp_path / (k + '.xls')))
               for i, k in enumerate(hometax_ui.DOWNLOAD_ORDER)]
    results[-1] = (results[-1][0], last, '파일명 중복' if '중단' in last else results[-1][2])
    monkeypatch.setattr(hometax_ui, 'download_signed_in', Mock(return_value=results))
    monkeypatch.setattr(hometax_ui.filedialog, 'askdirectory', Mock(return_value=str(tmp_path / 'chrome')))
    root = q.Tk()
    try:
        hometax_ui.open_hometax(root, tmp_path, '2026', 11, Mock(), Mock())
        window = next(w for w in root.children.values() if isinstance(w, q.Toplevel))
        buttons = {b.text(): b for b in window._q.findChildren(q.W.QPushButton)}
        buttons['Chrome 원본 위치 변경'].click()
        button = buttons['홈택스 내려받기']
        button.click()
        labels, rows = finish(window, button.isEnabled)
        assert rows[0][1:] == ('기존 파일 유지', '')
        assert rows[1][1:] == ('저장 완료', '')
        if '중단' in last:
            assert '3/4종 준비됨. 파일명 중복' in labels
            assert rows[-1][2] == '파일명 중복'
        else:
            assert str(tmp_path) not in str((labels, rows))
            if '원본 유지' in last:
                assert any('원본을 정리하지 못했습니다' in text for text in labels)
            else:
                assert '홈택스 자료 내려받기 완료' in labels
    finally:
        root.destroy()
