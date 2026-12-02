"""Resolve an appendix by fiscal year and category, including locally registered workbooks."""
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from scripts.import_statement_db import import_workbook
from statement_database import connect, discover_statements

DATA = Path(__file__).resolve().parent / 'data' / 'appendices'
SOURCES = {'재무상태표': DATA / 'balance.sqlite3', '운영계산서': DATA / 'operation.sqlite3'}


def appendix_sources(kind, settings=None):
    sources = discover_statements(SOURCES[kind])
    if settings is not None:
        sources.update(discover_statements(settings / '부속명세서' / SOURCES[kind].name))
    return sources


def available_years(settings=None):
    return sorted({year for kind in SOURCES for year in appendix_sources(kind, settings)}, reverse=True)


def list_sheets(kind, year='2025', settings=None):
    source = appendix_sources(kind, settings).get(str(year))
    if source is None:
        return []
    with closing(connect(source.database)) as db:
        return [name for name, in db.execute(
            'SELECT s.name FROM sheets s JOIN workbooks w ON w.id=s.workbook_id '
            'WHERE w.fiscal_year=? ORDER BY s.position', (year,))]


def register_appendix(path, settings, year, kind, *, allow_replace=False):
    year = str(year)
    if kind not in SOURCES or len(year) != 4 or not year.isascii() or not year.isdigit() or not 2000 <= int(year) <= 2099:
        raise ValueError('회계연도와 부속명세서 구분을 확인하세요.')
    if path.suffix.lower() not in ('.xlsx', '.xlsm') or path.name.startswith('~$'):
        raise ValueError('부속명세서 Excel 파일(.xlsx, .xlsm)을 선택하세요.')
    if not allow_replace and year in appendix_sources(kind, settings):
        raise ValueError(f'{year}회계연도 {kind} 부속명세서가 이미 있습니다.')

    def validate(book):
        for sheet in book.worksheets:
            for row in sheet.values:
                if sum(value is not None and str(value).strip() != '' for value in row) >= 2:
                    return
        raise ValueError('표를 찾을 수 없습니다. 부속명세서 시트의 열 제목과 내용을 확인하세요.')

    try:
        import_workbook(path, settings / '부속명세서' / SOURCES[kind].name, int(year),
                        validate=validate, allow_replace=allow_replace, retain_original=True)
    except BadZipFile as exc:
        raise ValueError('Excel 파일을 열 수 없습니다. 파일 형식 또는 암호 설정을 확인하세요.') from exc


def original_file(source, kind):
    with closing(connect(source.database)) as db:
        workbook_id, filename, digest = db.execute(
            'SELECT id,filename,sha256 FROM workbooks WHERE fiscal_year=?', (source.year,)).fetchone()
        name = Path(filename).name
        if source.database == SOURCES[kind]:
            path = DATA / 'originals' / name
            if not path.is_file():
                raise FileNotFoundError(path)
            return path
        content, = db.execute('SELECT content FROM original_files WHERE workbook_id=?', (workbook_id,)).fetchone()
    # Excel opens a copy. Edits to that copy do not alter the registered workbook.
    folder = source.database.parent / '열람용' / digest
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    if path.exists() and path.read_bytes() == content:
        return path
    with NamedTemporaryFile(dir=folder, suffix=path.suffix, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        temporary.write_bytes(content)
        if path.exists():  # Keep any edits to a previously opened copy.
            return temporary
        temporary.replace(path)
        return path
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
