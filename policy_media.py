"""Identify supported policy documents and normalize bounded image attachments."""

import os
import re
from contextlib import contextmanager
from struct import error as StructError
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

import pymupdf

from policy_word import _image_size


MIB = 1024 * 1024
OLE_SIGNATURE = bytes.fromhex('d0cf11e0a1b11ae1')
CONTENT_TYPES = '{http://schemas.openxmlformats.org/package/2006/content-types}'
OOXML_TYPES = {
    ('/word/document.xml', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'): 'docx',
    ('/xl/workbook.xml', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'): 'xlsx',
}


def package_xml(package, part):
    if package.getinfo(part).file_size > 8 * MIB:
        raise ValueError('A document XML part exceeds the supported size.')
    text = package.read(part).decode('utf-8-sig')
    if re.search(r'<!\s*(?:doctype|entity)\b', text, flags=re.I):
        raise ValueError('Document XML contains a document type or entity declaration.')
    return ET.fromstring(text)


def package_format(package):
    entries = package.infolist()
    if (len(entries) > 2048 or len({item.filename for item in entries}) != len(entries)
            or sum(item.file_size for item in entries) > 64 * MIB
            or any(item.flag_bits & 1 or item.filename.casefold().endswith('/vbaproject.bin') for item in entries)):
        raise ValueError('The Office archive is too large, ambiguous, encrypted, or contains macros.')
    overrides = package_xml(package, '[Content_Types].xml').findall(CONTENT_TYPES + 'Override')
    formats = [OOXML_TYPES[key] for item in overrides
               if (key := (item.get('PartName'), item.get('ContentType'))) in OOXML_TYPES]
    return formats[0] if len(formats) == 1 else None


@contextmanager
def open_legacy_workbook(path):
    """Open a bounded Excel workbook without launching Office or evaluating formulas."""
    try:
        import xlrd
        from xlrd.compdoc import CompDocError
    except ImportError as error:
        raise ValueError('The legacy Excel reader is unavailable.') from error

    with open(path, 'rb') as source:
        if source.read(len(OLE_SIGNATURE)) != OLE_SIGNATURE:
            raise ValueError('Expected a legacy Excel workbook in an OLE container.')
        source.seek(0)
        contents = source.read(25 * MIB + 1)
        if len(contents) > 25 * MIB:
            raise ValueError('The legacy workbook exceeds the supported file size.')
    with open(os.devnull, 'w', encoding='utf-8') as log:
        try:
            book = xlrd.open_workbook(file_contents=contents, logfile=log,
                                      on_demand=True, formatting_info=True, ragged_rows=True)
        except (xlrd.XLRDError, CompDocError, StructError, AttributeError, IndexError, KeyError,
                RuntimeError, TypeError, ValueError) as error:
            raise ValueError('The legacy Excel workbook could not be read.') from error
        with book:
            if not 1 <= book.nsheets <= 64:
                raise ValueError('The workbook must contain between 1 and 64 worksheets.')
            yield book


def document_format(path):
    """Inspect file bytes and the Office manifest independently of the provided name."""
    with open(path, 'rb') as source:
        prefix = source.read(8)
    if prefix.startswith(b'%PDF-'):
        return 'pdf'
    if prefix == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if prefix.startswith(b'\xff\xd8\xff'):
        return 'jpeg'
    if prefix == OLE_SIGNATURE:
        try:
            with open_legacy_workbook(path):
                return 'xls'
        except (OSError, ValueError):
            return None
    if prefix.startswith(b'PK\x03\x04'):
        try:
            with ZipFile(path) as package:
                return package_format(package)
        except (BadZipFile, ET.ParseError, KeyError, UnicodeError, RuntimeError, ValueError, NotImplementedError):
            return None
    return None


def render_policy_image(source, destination):
    """Make a deterministic one-page snapshot for the existing OCR and PDF previews."""
    with open(source, 'rb') as image:
        data = image.read(25 * MIB + 1)
    kind, width, height = _image_size(data)
    if len(data) > 25 * MIB or not kind or not (0 < width * height <= 16_000_000) or max(width, height) > 8192:
        raise ValueError('The PNG or JPEG attachment is damaged or exceeds the supported dimensions.')
    # A 200 dpi OCR render reuses the original pixel dimensions.
    try:
        with pymupdf.open() as output:
            page = output.new_page(width=width * .36, height=height * .36)
            page.insert_image(page.rect, stream=data)
            output.xref_set_key(-1, 'ID', 'null')
            output.save(destination, garbage=4, deflate=True, no_new_id=True)
    except RuntimeError as error:
        raise ValueError('The PNG or JPEG attachment could not be opened.') from error
