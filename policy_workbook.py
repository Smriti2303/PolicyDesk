"""Render visible Excel worksheet cells into a locally indexable PDF snapshot."""

import re
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from pathlib import PurePosixPath
from struct import error as StructError
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

import pymupdf

from policy_media import open_legacy_workbook, package_format, package_xml


SHEET = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
PACKAGE_REL = '{http://schemas.openxmlformats.org/package/2006/relationships}'
CELL = re.compile(r'([A-Z]{1,3})([1-9][0-9]{0,6})\Z')
BUILTIN_FORMATS = {
    0: 'General', 1: '0', 2: '0.00', 3: '#,##0', 4: '#,##0.00', 9: '0%', 10: '0.00%',
    14: 'mm-dd-yy', 15: 'd-mmm-yy', 16: 'd-mmm', 17: 'mmm-yy',
    18: 'h:mm AM/PM', 19: 'h:mm:ss AM/PM', 20: 'h:mm', 21: 'h:mm:ss', 22: 'm/d/yy h:mm',
    37: '#,##0', 38: '#,##0', 39: '#,##0.00', 40: '#,##0.00', 49: '@',
}
NUMERIC_FORMAT = re.compile(r'([#,]*0|0+)(?:\.([0#]+))?(%)?\Z')
MAX_PAGES = 300
MAX_CELLS = 30_000
MAX_COLUMNS = 32
UNSUPPORTED_NUMBER = '[Unsupported cell number format]'
FORMULA_UNAVAILABLE = '[Formula result unavailable]'
CELL_ERROR = '[Excel cell error]'


def _column_index(letters):
    index = 0
    for letter in letters:
        index = index * 26 + ord(letter) - ord('A') + 1
    return index


def _column_name(index):
    chars = []
    while index:
        index, digit = divmod(index - 1, 26)
        chars.append(chr(ord('A') + digit))
    return ''.join(reversed(chars))


def _visible_worksheets(package, workbook):
    links = package_xml(package, 'xl/_rels/workbook.xml.rels')
    targets = {}
    for item in links.findall(PACKAGE_REL + 'Relationship'):
        if item.get('Type') != REL[1:-1] + '/worksheet' or item.get('TargetMode') == 'External':
            continue
        target = item.get('Target', '')
        path = PurePosixPath(target.lstrip('/') if target.startswith('/') else 'xl/' + target)
        if path.parts[:2] == ('xl', 'worksheets') and len(path.parts) == 3 and path.suffix == '.xml' and '\\' not in target:
            targets[item.get('Id')] = str(path)
    worksheets = []
    for item in workbook.findall(f'{SHEET}sheets/{SHEET}sheet'):
        if item.get('state', 'visible') != 'visible':
            continue
        target = targets.get(item.get(REL + 'id'))
        if not target:
            raise ValueError('A visible worksheet relationship could not be read.')
        name = item.get('name') or 'Worksheet'
        if len(name) > 31:
            raise ValueError('A worksheet name exceeds the Excel limit.')
        worksheets.append((name, target))
    if not 1 <= len(worksheets) <= 64:
        raise ValueError('The workbook must contain between 1 and 64 visible worksheets.')
    return worksheets


def _strings(node):
    return ''.join(part.text or '' for part in [*node.findall(SHEET + 't'), *node.findall(f'{SHEET}r/{SHEET}t')])


def _styles(package):
    if 'xl/styles.xml' not in package.namelist():
        return ['General']
    root = package_xml(package, 'xl/styles.xml')
    custom = {int(item.get('numFmtId')): item.get('formatCode', '')
              for item in root.findall(f'{SHEET}numFmts/{SHEET}numFmt')}
    formats = []
    for style in root.findall(f'{SHEET}cellXfs/{SHEET}xf'):
        number = int(style.get('numFmtId', '0'))
        formats.append(custom.get(number, BUILTIN_FORMATS.get(number, '')))
    return formats or ['General']


def _format_number(value, code, date_1904):
    number = Decimal(value)
    if not number.is_finite() or abs(number.adjusted()) > 308:
        return UNSUPPORTED_NUMBER
    if code.casefold() in {'general', '@'}:
        return value
    code = code.partition(';')[0].replace('\\', '').replace('"', '').strip()
    if not code:
        return UNSUPPORTED_NUMBER
    if re.fullmatch(r'[dmyhsap/ :.\-]+', code, re.I) and re.search(r'[dyhms]', code, re.I):
        date_part = bool(re.search(r'[dy]', code, re.I)) or 'h' not in code.casefold()
        clock_part = bool(re.search(r'[hs]', code, re.I))
        if (date_part and not date_1904 and int(number) == 60) or not 0 <= number < 2_958_000:
            return UNSUPPORTED_NUMBER
        if date_part:
            origin = datetime(1904, 1, 1) if date_1904 else datetime(1899, 12, 31 if number < 60 else 30)
            date = origin + timedelta(days=float(number))
            return date.isoformat(sep=' ', timespec='seconds') if clock_part else date.date().isoformat()
        seconds = int((number % 1 * 86400).quantize(1, rounding=ROUND_HALF_UP)) % 86400
        hour, remainder = divmod(seconds, 3600)
        minute, second = divmod(remainder, 60)
        return f'{hour:02d}:{minute:02d}:{second:02d}'

    currency = ''
    if tagged := re.match(r'^\[\$([^]-]{1,12})(?:-[^]]+)?\]\s*', code):
        currency, code = tagged[1], code[tagged.end():]
    elif symbol := re.match(r'^(₹|\$|€|£|INR|USD|Rs\.?)\s*', code, flags=re.I):
        currency, code = symbol[1], code[symbol.end():]
    match = NUMERIC_FORMAT.fullmatch(code)
    if not match:
        return UNSUPPORTED_NUMBER
    whole, fraction, percent = match.groups()
    if len(fraction or '') > 12 or number.adjusted() > 15:
        return UNSUPPORTED_NUMBER
    decimals = len(fraction or '')
    shown = (abs(number) * (100 if percent else 1)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    text = format(shown, f'{"," if "," in whole else ""}.{decimals}f')
    if len(whole) > 1 and set(whole) == {'0'}:
        integer, dot, tail = text.partition('.')
        text = integer.zfill(len(whole)) + dot + tail
    return ('-' if number < 0 else '') + (currency + ' ' if currency else '') + text + (percent or '')


def _cell_value(cell, shared, styles, date_1904):
    kind = cell.get('t', 'n')
    value = cell.findtext(SHEET + 'v')
    if kind == 'inlineStr':
        inline = cell.find(SHEET + 'is')
        return _strings(inline) if inline is not None else ''
    if value is None or value == '':
        return FORMULA_UNAVAILABLE if cell.find(SHEET + 'f') is not None else ''
    if kind == 's':
        index = int(value)
        if not 0 <= index < len(shared):
            raise ValueError('The workbook has an invalid shared string index.')
        return shared[index]
    if kind == 'b':
        return {'0': 'FALSE', '1': 'TRUE'}[value]
    if kind == 'e':
        return CELL_ERROR
    if kind in {'str', 'd'}:
        return value
    index = int(cell.get('s', '0'))
    if kind != 'n' or not 0 <= index < len(styles):
        raise ValueError('The workbook contains an unsupported cell type or style.')
    return _format_number(value, styles[index], date_1904)


def _xlsx_merged_ranges(sheet):
    for merge in sheet.findall(f'{SHEET}mergeCells/{SHEET}mergeCell'):
        start, separator, end = merge.get('ref', '').partition(':')
        first, last = CELL.fullmatch(start), CELL.fullmatch(end if separator else start)
        if not first or not last:
            raise ValueError('The workbook has an invalid merged cell range.')
        yield int(first[2]), int(last[2]), _column_index(first[1]), _column_index(last[1])


def _expand_merged_cells(ranges, rows, columns, cell_budget):
    """Carry the displayed merged value to the visible cells it covers."""
    anchors = {number: values.copy() for number, values in rows}
    row_numbers = list(anchors)
    expanded = set()
    for top, bottom, left, right in ranges:
        if not (1 <= left <= right <= 16_384 and 1 <= top <= bottom <= 1_048_576):
            raise ValueError('A merged range is outside Excel limits.')
        value = anchors.get(top, {}).get(left)
        if not value:
            continue
        covered = [column for column in columns if left <= column <= right]
        for number, row in rows[bisect_left(row_numbers, top):bisect_right(row_numbers, bottom)]:
            for column in covered:
                if (number, column) in expanded or row.get(column, value) != value:
                    raise ValueError('The workbook has overlapping merged values.')
                expanded.add((number, column))
                if column not in row:
                    cell_budget -= 1
                    if cell_budget < 0:
                        raise ValueError('The workbook exceeds the supported cell count.')
                    row[column] = value
    return cell_budget


def _worksheet_rows(sheet, shared, styles, date_1904, cell_budget):
    hidden_columns = set()
    previous_end = 0
    for column in sheet.findall(f'{SHEET}cols/{SHEET}col'):
        start, end = int(column.get('min')), int(column.get('max'))
        if not previous_end < start <= end <= 16_384:
            raise ValueError('A workbook contains invalid or overlapping worksheet columns.')
        if column.get('hidden') in {'1', 'true'}:
            hidden_columns.update(range(start, end + 1))
        previous_end = end
    rows = []
    columns = set()
    row_number = 0
    usable_count = 0
    for row in sheet.findall(f'{SHEET}sheetData/{SHEET}row'):
        previous, row_number = row_number, int(row.get('r', str(row_number + 1)))
        if not previous < row_number <= 1_048_576:
            raise ValueError('The workbook has invalid or out-of-order rows.')
        if row.get('hidden') in {'1', 'true'}:
            continue
        values = {}
        column_number = 0
        for cell in row.findall(SHEET + 'c'):
            column = column_number + 1
            if reference := cell.get('r'):
                match = CELL.fullmatch(reference)
                if not match or int(match[2]) != row_number:
                    raise ValueError('The workbook has an invalid cell reference.')
                column = _column_index(match[1])
            if not column_number < column <= 16_384:
                raise ValueError('The workbook has invalid or out-of-order cells.')
            column_number = column
            if column in hidden_columns:
                continue
            value = _cell_value(cell, shared, styles, date_1904).strip()
            if value:
                cell_budget -= 1
                if cell_budget < 0 or len(value) > 4096:
                    raise ValueError('The workbook exceeds the supported cell count or text size.')
                values[column] = value
                usable_count += value not in {UNSUPPORTED_NUMBER, FORMULA_UNAVAILABLE, CELL_ERROR}
        if values:
            rows.append((row_number, values))
            columns.update(values)
    if not rows:
        return [], [], cell_budget, 0
    visible = [col for col in range(min(columns), max(columns) + 1) if col not in hidden_columns]
    if len(visible) > MAX_COLUMNS:
        raise ValueError(f'A worksheet has more than {MAX_COLUMNS} visible columns.')
    cell_budget = _expand_merged_cells(_xlsx_merged_ranges(sheet), rows, visible, cell_budget)
    return rows, visible, cell_budget, usable_count


def _markup(page_number, sheet_name, rows, columns, header):
    start, end = rows[0][0], rows[-1][0]
    caption = f'Table {page_number} (Worksheet {sheet_name}, rows {start}–{end})'
    cells = []
    for _, row in ([header] if header else []) + rows:
        cells.append('<tr>' + ''.join(
            '<td>' + escape(row.get(column, '')).replace('\n', '<br/>') + '</td>' for column in columns
        ) + '</tr>')
    width = f'{_column_name(columns[0])}–{_column_name(columns[-1])}'
    return (f'<p>Workbook snapshot · Visible cells · Columns {width}</p><h3>{escape(caption)}</h3>'
            '<table>' + ''.join(cells) + '</table>')


def _draw_worksheet(output, name, rows, columns):
    css = ('body {font-size: 10pt;} table {border-collapse: collapse; width: 100%;} '
           'td {border: 0.7pt solid #777; padding: 3pt; min-width: 45pt;} h3 {margin: 3pt 0;}')
    width = max(612, 84 + 90 * len(columns))
    offset = 0
    # A row of text labels can serve as a repeated header for later rendered pages.
    first_values = tuple(rows[0][1].values())
    header = rows[0] if len(first_values) >= 2 and all(re.search(r'[^\W\d_]', v) for v in first_values) else None
    while offset < len(rows):
        if len(output) >= MAX_PAGES:
            raise ValueError(f'The workbook snapshot exceeds {MAX_PAGES} PDF pages.')
        count = min(22, len(rows) - offset)
        page = output.new_page(width=width, height=792)
        while count:
            html = _markup(page.number + 1, name, rows[offset:offset + count], columns, header if offset else None)
            height, _scale = page.insert_htmlbox(page.rect + (40, 40, -40, -40), html, css=css, scale_low=.8)
            if height >= 0:
                break
            count //= 2
        if not count:
            raise ValueError('A worksheet row could not fit in a readable PDF snapshot.')
        offset += count


def render_xlsx_snapshot(source, destination):
    """Index stored worksheet cell values without executing formulas or fetching resources."""
    try:
        with ZipFile(source) as package, pymupdf.open() as output:
            if package_format(package) != 'xlsx':
                raise ValueError('Expected an unencrypted, macro-free .xlsx workbook.')
            workbook = package_xml(package, 'xl/workbook.xml')
            setting = workbook.find(SHEET + 'workbookPr')
            date_1904 = setting is not None and setting.get('date1904') in {'1', 'true'}
            shared = []
            if 'xl/sharedStrings.xml' in package.namelist():
                shared = [_strings(item) for item in package_xml(package, 'xl/sharedStrings.xml').findall(SHEET + 'si')]
            styles = _styles(package)
            budget, usable = MAX_CELLS, 0
            for name, target in _visible_worksheets(package, workbook):
                rows, columns, budget, count = _worksheet_rows(
                    package_xml(package, target), shared, styles, date_1904, budget,
                )
                if rows:
                    _draw_worksheet(output, name, rows, columns)
                usable += count
            if not usable:
                raise ValueError('The workbook has no readable stored values on visible worksheets.')
            output.xref_set_key(-1, 'ID', 'null')
            output.save(destination, garbage=4, deflate=True, no_new_id=True)
    except (BadZipFile, ET.ParseError, IndexError, KeyError, TypeError, UnicodeError,
            RuntimeError, ArithmeticError, NotImplementedError) as error:
        raise ValueError('The workbook could not be rendered.') from error


def _legacy_worksheet_rows(sheet, book, xlrd, cell_budget):
    hidden_columns = {index + 1 for index, info in sheet.colinfo_map.items() if info.hidden}
    rows = []
    columns = set()
    usable = 0
    for index in range(sheet.nrows):
        if (row_info := sheet.rowinfo_map.get(index)) and row_info.hidden:
            continue
        values = {}
        for offset, kind in enumerate(sheet.row_types(index)):
            column = offset + 1
            if column in hidden_columns or kind in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
                continue
            cell = sheet.cell(index, offset)
            if kind in {xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE}:
                style = book.xf_list[cell.xf_index]
                code = book.format_map[style.format_key].format_str
                value = _format_number(format(cell.value, '.15g'), code, bool(book.datemode))
            elif kind == xlrd.XL_CELL_BOOLEAN:
                value = 'TRUE' if cell.value else 'FALSE'
            elif kind == xlrd.XL_CELL_ERROR:
                value = CELL_ERROR
            else:
                value = cell.value.strip()
            if value:
                cell_budget -= 1
                if cell_budget < 0 or len(value) > 4096:
                    raise ValueError('The workbook exceeds the supported cell count or text size.')
                values[column] = value
                usable += value not in {UNSUPPORTED_NUMBER, CELL_ERROR}
        if values:
            rows.append((index + 1, values))
            columns.update(values)
    if not rows:
        return [], [], cell_budget, 0
    visible = [column for column in range(min(columns), max(columns) + 1) if column not in hidden_columns]
    if len(visible) > MAX_COLUMNS:
        raise ValueError(f'A worksheet has more than {MAX_COLUMNS} visible columns.')
    merged = ((top + 1, bottom, left + 1, right) for top, bottom, left, right in sheet.merged_cells)
    cell_budget = _expand_merged_cells(merged, rows, visible, cell_budget)
    return rows, visible, cell_budget, usable


def render_xls_snapshot(source, destination):
    """Index visible stored Excel values without using Office, formulas, macros or links."""
    with open_legacy_workbook(source) as book, pymupdf.open() as output:
        import xlrd

        budget, usable = MAX_CELLS, 0
        try:
            for index in range(book.nsheets):
                sheet = book.sheet_by_index(index)
                if sheet.visibility == 0:
                    rows, columns, budget, count = _legacy_worksheet_rows(sheet, book, xlrd, budget)
                    if rows:
                        _draw_worksheet(output, sheet.name, rows, columns)
                    usable += count
                book.unload_sheet(index)
        except (xlrd.XLRDError, StructError, ArithmeticError, IndexError, KeyError, RuntimeError,
                TypeError, AttributeError) as error:
            raise ValueError('The legacy workbook could not be rendered.') from error
        if not usable:
            raise ValueError('The workbook has no readable stored values on visible worksheets.')
        output.xref_set_key(-1, 'ID', 'null')
        output.save(destination, garbage=4, deflate=True, no_new_id=True)
