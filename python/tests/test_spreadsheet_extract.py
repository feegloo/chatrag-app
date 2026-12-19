import csv
import io
from datetime import datetime
from unittest.mock import patch

from openpyxl import Workbook

from shared.extractors import extract_spreadsheet


def test_xlsx_preserves_sheets_unicode_empty_cells_and_csv_escaping(tmp_path):
    path = tmp_path / 'table.xlsx'
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Łódź'
    sheet.append(['Name', 'Value', 'Note'])
    sheet.append(['Żółć, "text"', 42, None])
    sheet.append(['Second', None, 'Line 1\nLine 2'])
    other = workbook.create_sheet('Dates')
    other.append(['Date'])
    other.append([datetime(2026, 12, 19)])
    workbook.save(path)
    workbook.close()
    text = extract_spreadsheet(path)
    assert '# Sheet: Łódź' in text
    first = text.split('# Sheet: Łódź\n\n', 1)[1].split('\n\n# Sheet:', 1)[0]
    assert list(csv.reader(io.StringIO(first))) == [
        ['Name', 'Value', 'Note'], ['Żółć, "text"', '42', ''], ['Second', '', 'Line 1\nLine 2'],
    ]
    assert '# Sheet: Dates' in text
    assert '2026-12-19' in text


def test_xlsx_does_not_import_pandas(tmp_path):
    path = tmp_path / 'empty.xlsx'
    workbook = Workbook()
    workbook.save(path)
    workbook.close()
    import builtins
    original_import = builtins.__import__

    def without_pandas(name, *args, **kwargs):
        if name == 'pandas' or name.startswith('pandas.'):
            raise AssertionError('The indexer must not need pandas')
        return original_import(name, *args, **kwargs)

    with patch('builtins.__import__', side_effect=without_pandas):
        assert '# Sheet: Sheet' in extract_spreadsheet(path)


def test_legacy_xls_preserves_dates_boolean_values_and_multiple_sheets(tmp_path):
    import xlwt

    path = tmp_path / 'legacy.xls'
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet('Arkusz')
    for column, value in enumerate(['Name', 'Value', 'Date', 'Enabled']):
        sheet.write(0, column, value)
    sheet.write(1, 0, 'Łódź, Polska')
    sheet.write(1, 1, 42)
    sheet.write(1, 2, datetime(2026, 12, 19), xlwt.easyxf(num_format_str='YYYY-MM-DD'))
    sheet.write(1, 3, True)
    workbook.add_sheet('Empty')
    workbook.save(str(path))
    text = extract_spreadsheet(path)
    assert '# Sheet: Arkusz' in text
    assert '"Łódź, Polska",42.0,2026-12-19 00:00:00,True' in text
    assert '# Sheet: Empty' in text
