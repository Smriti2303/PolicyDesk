"""Render a bounded Word text, table and image snapshot for the PDF indexer."""

import re
from html import escape
from io import BytesIO
from pathlib import PurePosixPath
from struct import unpack_from
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

import pymupdf


WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
DRAWING = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
PACKAGE_REL = '{http://schemas.openxmlformats.org/package/2006/relationships}'
TYPES = '{http://schemas.openxmlformats.org/package/2006/content-types}'
MAIN_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
MIB = 1024 * 1024
JPEG_FRAME_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _xml(package, part):
    if package.getinfo(part).file_size > 8 * MIB:
        raise ValueError('Word XML exceeds the supported size.')
    data = package.read(part).decode('utf-8-sig')
    if re.search(r'<!\s*(?:doctype|entity)\b', data, flags=re.I):
        raise ValueError('Word XML contains a document type or entity declaration.')
    return ET.fromstring(data)


def _image_targets(package):
    part = 'word/_rels/document.xml.rels'
    if part not in package.namelist():
        return {}
    found = {}
    for link in _xml(package, part).findall(PACKAGE_REL + 'Relationship'):
        if link.get('Type') != REL[1:-1] + '/image' or link.get('TargetMode') == 'External':
            continue
        target = link.get('Target', '')
        path = PurePosixPath(target.lstrip('/') if target.startswith('/') else 'word/' + target)
        if path.parts[:2] == ('word', 'media') and '..' not in path.parts and '\\' not in target:
            found[link.get('Id')] = str(path)
    return found


def _image_size(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n') and len(data) >= 24 and data[12:16] == b'IHDR':
        width, height = unpack_from('>II', data, 16)
        return 'png', width, height
    if data.startswith(b'\xff\xd8\xff'):
        index = 2
        while index + 8 < len(data) and data[index] == 0xFF:
            while index < len(data) and data[index] == 0xFF:
                index += 1
            if index + 7 >= len(data):
                break
            marker = data[index]
            index += 1
            length = int.from_bytes(data[index:index + 2], 'big')
            if length < 2 or index + length > len(data) or marker in (0xDA, 0xD9):
                break
            if marker in JPEG_FRAME_MARKERS and length >= 8:
                height, width = unpack_from('>HH', data, index + 3)
                return 'jpeg', width, height
            index += length
    return '', 0, 0


class WordSnapshot:
    def __init__(self, package):
        self.package = package
        self.archive = pymupdf.Archive()
        self.targets = _image_targets(package)
        self.images = {}
        self.image_pixels = 0

    def image(self, node):
        target = self.targets.get(node.get(REL + 'embed'))
        if target in self.images:
            return self.images[target]
        if not target or len(self.images) >= 100:
            return ''
        matches = self.package.getinfo(target)
        if matches.file_size > 8 * MIB:
            raise ValueError('An embedded Word image exceeds the supported size.')
        data = self.package.read(matches)
        extension, width, height = _image_size(data)
        if not extension:
            return ''
        pixels = width * height
        if not 0 < pixels <= 16_000_000 or self.image_pixels + pixels > 64_000_000:
            raise ValueError('An embedded Word image exceeds the supported dimensions.')
        self.image_pixels += pixels
        name = f'figure-{len(self.images)}.{extension}'
        self.archive.add(data, name)
        display_width = min(width, 460, int(410 * width / height))
        self.images[target] = f'<img src="{name}" width="{max(1, display_width)}pt"/>'
        return self.images[target]

    def paragraph(self, node):
        parts = []
        pending = [node]
        while pending:
            item = pending.pop()
            if item.tag == WORD + 't':
                parts.append(escape(item.text or ''))
            elif item.tag in (WORD + 'br', WORD + 'cr'):
                parts.append('<br/>')
            elif item.tag == WORD + 'tab':
                parts.append(' ')
            elif item.tag == WORD + 'drawing':
                media = ''.join(self.image(blip) for blip in item.iter(DRAWING + 'blip'))
                parts.append(media or '[Embedded Office graphic omitted from this snapshot.]')
            elif item.tag not in (WORD + 'del', WORD + 'moveFrom', WORD + 'pPr'):
                pending.extend(reversed(item))
        style = node.find(f'{WORD}pPr/{WORD}pStyle')
        heading = re.fullmatch(r'Heading([1-6])', style.get(WORD + 'val', ''), flags=re.I) if style is not None else None
        tag = f'h{heading[1]}' if heading else 'p'
        return f'<{tag}>{"".join(parts)}</{tag}>' if parts else ''

    def table(self, node):
        rows = []
        merged = {}
        markup_size = 0
        for number, row in enumerate(node.findall(WORD + 'tr')):
            previous, merged = merged, {}
            column = 0
            cells = []
            tag = 'th' if number == 0 or row.find(f'{WORD}trPr/{WORD}tblHeader') is not None else 'td'
            for cell in row.findall(WORD + 'tc'):
                span = cell.find(f'{WORD}tcPr/{WORD}gridSpan')
                count = int(span.get(WORD + 'val', '1')) if span is not None else 1
                if count < 1 or column + count > 32:
                    raise ValueError('A Word table exceeds the supported number of columns.')
                key = (column, count)
                value = ''.join(self.paragraph(p) for p in cell.findall(WORD + 'p'))
                merge = cell.find(f'{WORD}tcPr/{WORD}vMerge')
                if merge is not None:
                    if merge.get(WORD + 'val') != 'restart' and not value:
                        value = previous.get(key, '')
                    merged[key] = value
                cells.append(f'<{tag} colspan="{count}">{value}</{tag}>')
                column += count
            item = '<tr>' + ''.join(cells) + '</tr>'
            markup_size += len(item)
            if markup_size > 8 * MIB:
                raise ValueError('A Word table exceeds the supported text size.')
            rows.append(item)
        return '<table>' + ''.join(rows) + '</table>' if rows else ''

    def html(self, body):
        blocks = []
        markup_size = 0
        for node in body:
            if node.tag == WORD + 'p':
                block = self.paragraph(node)
            elif node.tag == WORD + 'tbl':
                block = self.table(node)
            else:
                continue
            markup_size += len(block)
            if markup_size > 8 * MIB:
                raise ValueError('The Word document exceeds the supported text size.')
            blocks.append(block)
        if not any(blocks):
            raise ValueError('The Word document has no supported body content.')
        return '<p><em>Word snapshot. Page numbers refer to this rendered copy.</em></p>' + ''.join(blocks)


def render_docx_snapshot(source, destination):
    """Read only allowlisted OOXML parts. Keep resources in memory and render locally."""
    try:
        with ZipFile(source) as package:
            files = package.infolist()
            if (len(files) > 2048 or len({item.filename for item in files}) != len(files)
                    or sum(item.file_size for item in files) > 64 * MIB
                    or any(item.flag_bits & 1 or item.filename.lower() == 'word/vbaproject.bin' for item in files)):
                raise ValueError('The Word archive is too large, ambiguous or encrypted.')
            overrides = _xml(package, '[Content_Types].xml').findall(TYPES + 'Override')
            if not any(item.get('PartName') == '/word/document.xml' and item.get('ContentType') == MAIN_TYPE
                       for item in overrides):
                raise ValueError('Expected a macro-free .docx Word document.')
            body = _xml(package, 'word/document.xml').find(WORD + 'body')
            if body is None:
                raise ValueError('The Word document body is missing.')
            snapshot = WordSnapshot(package)
            html = snapshot.html(body)
            css = ('body {font-size: 10pt;} table {border-collapse: collapse; margin: 6pt 0;} '
                   'th, td {border: 0.7pt solid #777; padding: 3pt;} th {background: #eee;} '
                   'p {margin: 3pt 0;} img {display: inline-block;}')
            story = pymupdf.Story(html=html, user_css=css, archive=snapshot.archive)
            paper = pymupdf.paper_rect('a4')
            content = paper + (44, 44, -44, -44)

            def page(number, _filled):
                if number >= 300:
                    raise ValueError('The Word snapshot exceeds 300 rendered pages.')
                return paper, content, pymupdf.Identity

            with BytesIO() as buffer:
                writer = pymupdf.DocumentWriter(buffer)
                try:
                    story.write(writer, page)
                finally:
                    writer.close()
                with pymupdf.open(stream=buffer.getvalue(), filetype='pdf') as rendered:
                    rendered.xref_set_key(-1, 'ID', 'null')
                    rendered.save(destination, garbage=4, deflate=True, no_new_id=True)
    except (BadZipFile, ET.ParseError, KeyError, UnicodeError, RuntimeError, NotImplementedError) as error:
        raise ValueError('The Word document could not be rendered.') from error
