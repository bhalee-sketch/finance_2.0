"""Read bundled financial statements from SQLite without the original Excel files."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from openpyxl.utils import get_column_letter


DATABASE = Path(__file__).resolve().parent / 'data' / 'statements' / 'statements.sqlite3'


@dataclass(frozen=True)
class StatementSource:
    database: Path
    year: str

    @property
    def parent(self):
        return self.database.parent


def connect(database):
    return sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)


def discover_statements(database=DATABASE):
    database = Path(database)
    if not database.exists():
        return {}
    with closing(connect(database)) as connection:
        return {str(year): StatementSource(database, str(year)) for year, in connection.execute(
            'SELECT fiscal_year FROM workbooks ORDER BY fiscal_year DESC')}


def viewer_statements(settings):
    years = discover_statements()
    years.update(discover_statements(settings / '재무제표.sqlite3'))
    return dict(sorted(years.items(), reverse=True))


def register_statement(path, settings, year, *, allow_replace=False):
    from scripts.import_statement_db import import_workbook
    from statement_exporter import statement_sheet_key
    from zipfile import BadZipFile

    if len(str(year)) != 4 or not str(year).isascii() or not str(year).isdigit() or not 2000 <= int(year) <= 2099:
        raise ValueError('회계연도는 2000년부터 2099년까지 선택할 수 있습니다.')
    if path.suffix.lower() not in ('.xlsx', '.xlsm') or path.name.startswith('~$'):
        raise ValueError('등록할 재무제표 Excel 파일(.xlsx, .xlsm)을 선택하세요.')
    if not allow_replace and str(year) in discover_statements():
        raise ValueError(f'{year}회계연도에 내장 재무제표가 있습니다.')

    def validate(workbook):
        for sheet in workbook.worksheets:
            if statement_sheet_key(sheet.title) and any(
                any(value is not None and value != '' for value in row)
                for row in sheet.iter_rows(min_row=2, values_only=True)
            ):
                return
        raise ValueError('재무제표 시트를 찾을 수 없습니다. 자금계산서(전체), 재무상태표(등록금) 등 조회할 시트의 이름과 데이터 행을 확인하세요.')

    try:
        import_workbook(path, settings / '재무제표.sqlite3', int(year), validate=validate, allow_replace=allow_replace)
    except BadZipFile as exc:
        raise ValueError('Excel 파일을 열 수 없습니다. 파일 형식 또는 암호 설정을 확인하세요.') from exc


def decode(value):
    value = json.loads(value)
    if isinstance(value, dict):
        constructors = {'date': date, 'datetime': datetime, 'time': time}
        return constructors[value['type']].fromisoformat(value['value'])
    return value


def iter_analysis_sheets(source,include):
    """Read cached values in original sheet and cell order without building an Excel workbook."""
    with closing(connect(source.database)) as connection:
        sheets=connection.execute(
            'SELECT s.id,s.name,s.row_count,s.column_count FROM sheets s JOIN workbooks w ON w.id=s.workbook_id '
            'WHERE w.fiscal_year=? ORDER BY s.position',(source.year,)).fetchall()
        for sheet_id,name,height,width in sheets:
            if not include(name):continue
            rows=[[None]*width for _ in range(height)]
            errors={}
            for row,column,value,kind in connection.execute(
                    'SELECT row_number,column_number,cached_value_json,excel_type FROM cells '
                    'WHERE sheet_id=? ORDER BY row_number,column_number',(sheet_id,)):
                if kind=='e':
                    errors[f'{get_column_letter(column)}{row}']='Excel 오류'
                else:
                    rows[row-1][column-1]=decode(value)
            yield name,rows,errors


def read_workbook(source):
    workbook = Workbook()
    workbook.remove(workbook.active)
    try:
        with connect(source.database) as connection:
            sheets = connection.execute(
                'SELECT s.id,s.name,s.row_count,s.column_count,s.merged_ranges_json '
                'FROM sheets s JOIN workbooks w ON w.id=s.workbook_id '
                'WHERE w.fiscal_year=? ORDER BY s.position', (source.year,)).fetchall()
            if not sheets:
                raise ValueError(f'{source.year}년 재무제표가 DB에 없습니다.')
            for sheet_id, name, rows, columns, merged in sheets:
                sheet = workbook.create_sheet(name)
                sheet.cell(rows, columns)  # Retain the original extent, including blank cells.
                for row, column, value, kind, fmt in connection.execute(
                    'SELECT row_number,column_number,cached_value_json,excel_type,number_format '
                    'FROM cells WHERE sheet_id=?', (sheet_id,)):
                    cell = sheet.cell(row, column, decode(value))
                    if kind in ('s', 'e', 'b', 'n'):
                        cell.data_type = kind
                    cell.number_format = fmt
                for bounds in json.loads(merged):
                    sheet.merge_cells(bounds)
        return workbook
    except Exception:
        workbook.close()
        raise


def load_record(source):
    from statement_loader import _read_sheet
    workbook = read_workbook(source)
    try:
        return {'sheets': [_read_sheet(sheet) for sheet in workbook]}
    finally:
        workbook.close()


@contextmanager
def export_source(source):
    """Supply the existing full-year formatter with a temporary DB snapshot."""
    with TemporaryDirectory(prefix='workspace-statement-') as folder:
        path = Path(folder) / f'{source.year}회계연도.xlsx'
        workbook = read_workbook(source)
        try:
            workbook.save(path)
        finally:
            workbook.close()
        yield path
