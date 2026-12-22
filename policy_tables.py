"""Read table cells from the same authorized PDFs used for policy citations."""

from functools import lru_cache
from pathlib import Path
import re
from threading import Lock

import numpy as np
import pymupdf


_TABLE_LOCK = Lock()
TABLE_INDEX_VERSION = 3
TABLE_HEADER = re.compile(r'\b(?:cadre|grade|band|entitlement|eligibility|amount|limit|rate|deduction|cost|payment)\b', re.I)
CADRE_TOKEN = re.compile(r'\b([MOSW])\s*[-–]?\s*([0-3])\b', re.I)
OUTSTATION = r'\bout(?:[\s-]+of[\s-]+station|[\s-]*station)\b'
_TABLE_NUMBER = r'\btable\s*(?:(?:no|number)\.?\s*)?[-–—]?\s*(\d{1,3}[a-z]?)\b'
_TABLE_CAPTION = re.compile(_TABLE_NUMBER + r'\s*(?:\(([^)\n]{1,110})\)|[:–—]\s+([^.!?\n]{1,75}))', re.I)
_TABLE_CUE = (r'\b(?:see|refer(?:ring)?(?: to)?|as per|according to|listed in|provided in|shown in|specified in|set out in|'
              r'detailed in|mentioned in|defined in|under|per|of)\s+(?:the\s+)?')
_TABLE_POINTER = re.compile(_TABLE_CUE + _TABLE_NUMBER, re.I)
_CAPTION_REFERENCE = re.compile(_TABLE_CUE + '$', re.I)
GENERIC = {
    'about', 'all', 'also', 'and', 'answer', 'applicable', 'are', 'allowed', 'amount', 'band', 'cadre', 'can',
    'claim', 'could', 'does', 'each', 'eligible', 'employee', 'employees', 'entitlement', 'for', 'from', 'get',
    'give', 'grade', 'have', 'how', 'limit', 'maximum', 'much', 'policy', 'please', 'receive', 'should',
    'that', 'the', 'this', 'under', 'was', 'what', 'which', 'will', 'with', 'would', 'you',
}


def _expand_cells(table, rows):
    """Preserve merged row labels and headings using their PDF coordinates."""
    geometry = [row.cells for row in table.rows]
    expanded = [list(row) for row in rows]
    for index, cells in enumerate(geometry):
        bounds = [cell for cell in cells if cell]
        if not bounds:
            continue
        middle = (min(cell[1] for cell in bounds) + min(cell[3] for cell in bounds)) / 2
        for column, cell in enumerate(cells):
            if cell is not None:
                continue
            for earlier in range(index - 1, -1, -1):
                parent = geometry[earlier][column]
                if parent:
                    if parent[1] < middle < parent[3]:
                        expanded[index][column] = rows[earlier][column]
                    break
    # Use the narrowest observed cell in each column to locate it inside a horizontal span.
    columns = [min((cell for cell in cells if cell), key=lambda box: box[2] - box[0], default=None)
               for cells in zip(*geometry)]
    for index, cells in enumerate(geometry):
        if sum(bool(value) for value in rows[index]) <= 1:
            continue  # A single title cell still represents a section heading.
        for column, bounds in enumerate(columns):
            if cells[column] is not None or expanded[index][column] or bounds is None:
                continue
            middle = (bounds[0] + bounds[2]) / 2
            parent = next((i for i, box in enumerate(cells) if box and box[0] < middle < box[2]), None)
            if parent is not None:
                expanded[index][column] = rows[index][parent]
    return tuple(tuple(row) for row in expanded)


def _native_tables(page):
    def readable(table):
        rows = tuple(tuple(' '.join((cell or '').split()) for cell in row) for row in table.extract())
        if (len(rows) < 2 or not any(rows[0]) or 'confidential' in rows[0][0].casefold()
                or rows[0][0].casefold().startswith('details to be filled')):
            return ()
        return _expand_cells(table, rows)

    tables = tuple(rows for table in page.find_tables().tables if (rows := readable(table)))
    if tables or not TABLE_HEADER.search(page.get_text()):
        return tables
    # Text-aligned columns can make a table even when the PDF omits borders.
    return tuple(rows for table in page.find_tables(strategy='text', min_words_horizontal=2).tables
                 if (rows := readable(table)) and len(rows) >= 3
                 and sum(bool(TABLE_HEADER.search(cell)) for cell in rows[0]) >= 2)


def _line_centers(weights, minimum):
    hits = np.flatnonzero(weights >= minimum)
    if not len(hits):
        return []
    runs = np.split(hits, np.flatnonzero(np.diff(hits) > 1) + 1)
    return [int(run[len(run) // 2]) for run in runs]


def _scanned_table(page, ocr, dpi):
    """Recover ruled scan cells from the grid and OCR word coordinates."""
    if not ocr or not page.get_images() or len(page.get_text().strip()) > 120:
        return ()
    pix = page.get_pixmap(dpi=96, colorspace=pymupdf.csGRAY, alpha=False)
    dark = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, :pix.width] < 110
    horizontal = _line_centers(dark.sum(axis=1), pix.width * .32)
    if len(horizontal) < 3:
        return ()
    top, bottom = horizontal[0], horizontal[-1]
    vertical = _line_centers(dark[top:bottom + 1].sum(axis=0), (bottom - top) * .65)
    if not 3 <= len(vertical) <= 18:
        return ()
    horizontal = [y for y in horizontal if sum(
        dark[max(0, y - 2):y + 3, max(0, x - 2):x + 3].any() for x in vertical
    ) >= len(vertical) * .8]
    if not 3 <= len(horizontal) <= 65:
        return ()
    readable = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    pixels = np.frombuffer(readable.samples, dtype=np.uint8).reshape(readable.height, readable.stride).copy()
    scale_x, scale_y = readable.width / pix.width, readable.height / pix.height
    x_bounds = [round(x * scale_x) for x in vertical]
    y_bounds = [round(y * scale_y) for y in horizontal]
    margin = max(3, round(4 * scale_x))
    gap = max(12, dpi // 9)
    # Trim empty space and remove borders while retaining a map to the original cells.
    # Keeping the text close together lets OCR recognize sparse rows as a text block.
    placements = []
    width = y = gap
    for row, (top, bottom) in enumerate(zip(y_bounds, y_bounds[1:])):
        x = gap
        row_height = 0
        for column, (left, right) in enumerate(zip(x_bounds, x_bounds[1:])):
            cell = pixels[top + margin:bottom - margin, left + margin:right - margin]
            ink_y, ink_x = np.nonzero(cell < 110)
            if not len(ink_y):
                continue
            crop = cell[ink_y.min():ink_y.max() + 1, ink_x.min():ink_x.max() + 1]
            height, length = crop.shape
            placements.append((row, column, y, x, crop))
            x += length + gap
            row_height = max(row_height, height)
        width = max(width, x)
        y += row_height + gap
    if not placements:
        return ()
    canvas = np.full((y, width), 255, dtype=np.uint8)
    for _, _, top, left, crop in placements:
        height, length = crop.shape
        canvas[top:top + height, left:left + length] = crop
    canvas[canvas > 110] = 255
    clean = pymupdf.Pixmap(pymupdf.csGRAY, width, y, canvas.tobytes(), False)
    clean.set_dpi(dpi, dpi)
    cells = [[[] for _ in vertical[1:]] for _ in horizontal[1:]]
    for x, y, word in ocr(clean):
        for row, column, top, left, crop in placements:
            height, length = crop.shape
            if top - 3 <= y <= top + height + 3 and left - 3 <= x <= left + length + 3:
                cells[row][column].append(word)
                break
    rows = tuple(tuple(' '.join(cell) for cell in row) for row in cells)
    if sum(bool(cell) for cell in rows[0]) < 2 or not any(sum(bool(cell) for cell in row) >= 2 for row in rows[1:]):
        return ()
    return (rows,)


def extract_document_tables(path, *, ocr=None, dpi=200):
    pages = {}
    with pymupdf.open(path) as document:
        for page in document:
            try:
                with _TABLE_LOCK:
                    tables = _native_tables(page)
                tables = tables or _scanned_table(page, ocr, dpi)
            except (ValueError, RuntimeError):
                continue
            if tables:
                pages[page.number + 1] = tables
    return pages


@lru_cache(maxsize=256)
def _page_tables(path, page, modified):
    with _TABLE_LOCK, pymupdf.open(path) as document:
        if not 1 <= page <= len(document):
            return ()
        return _native_tables(document[page - 1])


def add_policy_tables(passages, paths, terms):
    """Keep lookups bounded. Each table retains the document and page of its source."""
    def relevance(row):
        return len(terms.intersection(row['content'].casefold().split()))

    candidates = [row for row in passages if 'tables' not in row]
    for row in sorted(candidates, key=relevance, reverse=True)[:12]:
        path = paths.get(row['document_id'])
        if not path:
            continue
        try:
            row['tables'] = _page_tables(str(path), row['page'], Path(path).stat().st_mtime_ns)
        except (OSError, ValueError, RuntimeError):
            # Scanned pages and unreadable table geometry still have indexed text.
            continue


def _layered_headers(table):
    header = table[0]
    if not header[0]:
        return header, 1
    label = header[0].casefold()
    end = next((i for i, row in enumerate(table[1:], 1) if not row or row[0].casefold() != label), len(table))
    if not 2 <= end < len(table):
        return header, 1
    paths = [()] * len(header)
    for row in table[:end]:
        previous = ()
        value = ''
        for column, cell in enumerate(row[:len(paths)]):
            parent = paths[column]
            if cell or not parent or parent != previous:
                value = cell
            if value and value not in parent:
                paths[column] = (*parent, value)
            previous = parent
    return tuple(' / '.join(path) for path in paths), end


def numbered_table_captions(content):
    """Return declared table numbers and captions in reading order, without inline references."""
    captions = {}
    for match in _TABLE_CAPTION.finditer(content):
        if _CAPTION_REFERENCE.search(content[max(0, match.start() - 45):match.start()]):
            continue
        description = ' '.join((match[2] or match[3]).split())
        if not re.match(r'(?:refer|see|as per|for details)\b', description, re.I):
            captions.setdefault(match[1].casefold(), description)
    return captions


def referenced_table_numbers(content, question):
    """Score table pointers in clauses related to the question, from one authorized page."""
    subjects = table_terms(question) - GENERIC - {'table', 'company', 'page', 'details'}
    subjects = {term for term in subjects if not CADRE_TOKEN.fullmatch(term)}
    scores = dict.fromkeys(table_numbers_in(question), 100)
    for match in _TABLE_POINTER.finditer(content):
        clause = content[max(0, match.start() - 145):match.end() + 95]
        overlap = subjects & table_terms(clause)
        if overlap:
            table = match[1].casefold()
            scores[table] = max(scores.get(table, 0), len(overlap))
    return scores


def table_numbers_in(text):
    return tuple(dict.fromkeys(match[1].casefold() for match in re.finditer(_TABLE_NUMBER, text, re.I)))


def table_evidence(tables, page_scope='', *, content=''):
    """Make each data row independently searchable with its governing column headings."""
    evidence = []
    captions = numbered_table_captions(content)
    # The stored table order is the page's reading order. On partially extracted
    # pages an omitted table makes ordinal caption assignment ambiguous.
    labels = list(captions.items()) if len(captions) == len(tables) else [None] * len(tables)
    for table, label in zip(tables, labels):
        if len(table) < 2 or not table[0] or not table[1]:
            continue
        section = ''
        header, start = _layered_headers(table)
        populated = [value for value in header if value]
        if len(populated) == 1:
            section = populated[0]
            header = table[1]
            start = 2
        elif start == 1 and table[1][0] in ('', header[0]) and sum(bool(cell) for cell in table[1]) >= 2:
            header = tuple(' / '.join(dict.fromkeys(part for part in (name, subheading) if part))
                           for name, subheading in zip(header, table[1]))
            start = 2
        for row in table[start:]:
            if not row:
                continue
            if sum(bool(value) for value in row) < 2 or all(value in {'', 'Rs.', 'Rs', '₨'} for value in row[1:]):
                continue
            cells = [f'{name or "Column " + str(column)}: {value}' for column, (name, value) in enumerate(
                zip(header, row), 1
            ) if value and value != name]
            if cells:
                caption = f'Table {label[0].upper()} – {label[1]}' if label else ''
                scope = ' / '.join(value for value in (page_scope, caption, section) if value)
                prefix = f'Policy table row ({scope}): ' if scope else 'Policy table row: '
                evidence.append(prefix + ' | '.join(cells))
    return evidence


def table_terms(text):
    normalized = CADRE_TOKEN.sub(r'\1\2', text.casefold())
    normalized = re.sub(OUTSTATION, 'outstation', normalized)
    normalized = re.sub(r'\btravel(?:l?(?:ing|ed)|s)\b', 'travel', normalized)
    words = set(re.findall(r'[^\W_]+', normalized))
    return {word for word in words if len(word) > 2 or CADRE_TOKEN.fullmatch(word)}
