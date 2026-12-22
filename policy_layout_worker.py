"""Isolated local Docling and EasyOCR worker for policy page layout."""

import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

import cv2
import easyocr
import numpy as np
import pymupdf
import tiktoken
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import EasyOcrOptions, PdfPipelineOptions, TableFormerMode
from docling.document_converter import DocumentConverter, PdfFormatOption
from policy_diagrams import GRAPH_VALUE, labeled_bar_values, significant_images
from policy_raster_arrows import chart_colors, color_layers, raster_flowchart_edges


@lru_cache(maxsize=1)
def converter():
    options = PdfPipelineOptions(do_ocr=True, do_table_structure=True, enable_remote_services=False)
    options.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=4)
    options.ocr_options = EasyOcrOptions(lang=['en'], use_gpu=False)
    options.table_structure_options.mode = TableFormerMode.ACCURATE
    options.table_structure_options.do_cell_matching = True
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


@lru_cache(maxsize=1)
def reader():
    import torch

    torch.set_num_threads(min(4, os.cpu_count() or 1))
    return easyocr.Reader(['en'], gpu=False, verbose=False)


@lru_cache(maxsize=1)
def tokenizer():
    return tiktoken.get_encoding('cl100k_base')


def token_windows(lines, size=753, overlap=107):
    encoding = tokenizer()
    tokens = encoding.encode('\n'.join(lines), disallowed_special=())
    windows = []
    for start in range(0, len(tokens), size - overlap):
        end = min(start + size, len(tokens))
        windows.append(encoding.decode(tokens[start:end], errors='ignore').strip())
        if end == len(tokens):
            break
    return windows


def image_layout(page, *, arrows_only=False):
    labels = []
    edges = []
    graphs = []
    for region in significant_images(page)[:5]:
        scale = min(3.0, 1700 / max(region.width, region.height))
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=region * page.rotation_matrix,
                                 colorspace=pymupdf.csRGB, alpha=False)
        data = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3).copy()
        colors = chart_colors(data)
        detected = reader().readtext(data, detail=1, paragraph=False, batch_size=1, workers=0)
        edges.extend(raster_flowchart_edges(colors, detected))
        ocr_labels = [(pymupdf.Rect(min(x for x, _ in corners), min(y for _, y in corners),
                                    max(x for x, _ in corners), max(y for _, y in corners)),
                       ' '.join(text.split()), confidence)
                      for corners, text, confidence in detected if text.strip() and confidence >= .45]
        words = [(box, text) for box, text, confidence in ocr_labels
                 if confidence >= (.85 if GRAPH_VALUE.fullmatch(text) else .70)]
        if words:
            sizes = sorted(box.height for box, _ in words)
            for layer in colors[0] if colors else color_layers(data):
                contours, _ = cv2.findContours(layer, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                boxes = []
                for contour in contours:
                    x, y, width, height = cv2.boundingRect(contour)
                    if 15 <= width <= data.shape[1] / 4 and height >= 12 and cv2.contourArea(contour) >= .94 * width * height:
                        boxes.append(pymupdf.Rect(x, y, x + width, y + height))
                graphs.extend(labeled_bar_values(boxes, words, sizes[len(sizes) // 2],
                                                  title_words=[(box, text) for box, text, _ in ocr_labels]))
        ordered = sorted(detected, key=lambda item: (round(min(point[1] for point in item[0]) / 16), item[0][0][0]))
        labels.extend(' '.join(text.split()) for _, text, confidence in ordered
                      if confidence >= .45 and re.search(r'\w{2,}', text))
    return {'raster_edges': list(dict.fromkeys(edges)), 'raster_checked': True,
            'raster_graphs': list(dict.fromkeys(graphs)),
            **({} if arrows_only else {'labels': list(dict.fromkeys(labels))})}


def table_rows(item):
    data = item.data
    rows = [[''] * data.num_cols for _ in range(data.num_rows)]
    for cell in data.table_cells:
        value = ' '.join(cell.text.split())
        for row in range(max(0, cell.start_row_offset_idx), min(data.num_rows, cell.end_row_offset_idx)):
            for column in range(max(0, cell.start_col_offset_idx), min(data.num_cols, cell.end_col_offset_idx)):
                if column == cell.start_col_offset_idx or cell.column_header:
                    rows[row][column] = value
    return rows


def extract_page(path, page, number, *, parse, arrows_only=False):
    if arrows_only:
        return image_layout(page, arrows_only=True)
    lines = []
    tables = []
    if parse:
        detected = converter().convert(path, page_range=(number, number), raises_on_error=False).document
        for item, _ in detected.iterate_items():
            if getattr(item, 'data', None) is not None and getattr(item.data, 'table_cells', None):
                rows = table_rows(item)
                if len(rows) >= 2 and any(sum(bool(field) for field in row) >= 2 for row in rows):
                    tables.append(rows)
                continue
            text = ' '.join(getattr(item, 'text', '').split())
            if text and getattr(item, 'prov', None):
                lines.append(text)
    return {'text': token_windows(list(dict.fromkeys(lines))), 'tables': tables, **image_layout(page)}


def run(request):
    if request.get('warmup'):
        # A synthetic page initializes the layout model without opening a company PDF.
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            file = Path(directory) / 'layout-check.pdf'
            with pymupdf.open() as pdf:
                pdf.new_page(width=360, height=230).insert_text((35, 66), 'PolicyDesk layout test', fontsize=18)
                pdf.save(file)
            converter().convert(file)
        reader()
        tokenizer()
        return {'ready': True}
    path = Path(request['path'])
    parse = set(request.get('parse', request['pages']))
    arrows_only = set(request.get('arrows_only', ()))
    pages = {}
    errors = []
    with pymupdf.open(path) as pdf:
        for number in request['pages']:
            try:
                pages[number] = extract_page(path, pdf[number - 1], number, parse=number in parse,
                                             arrows_only=number in arrows_only)
            except Exception as error:
                errors.append([number, type(error).__name__])
    return {'pages': pages, 'errors': errors}


if __name__ == '__main__':
    if sys.argv[1:] == ['--prepare']:
        run({'warmup': True})
        (Path(sys.executable).resolve().parents[1] / '.ready').touch()
        print('Local Docling, EasyOCR and the token splitter are ready.')
        raise SystemExit(0)
    for line in sys.stdin:
        try:
            # Keep package progress messages out of the response channel.
            from contextlib import redirect_stdout

            with redirect_stdout(sys.stderr):
                result = run(json.loads(line))
            print(json.dumps(result, ensure_ascii=True), flush=True)
        except Exception as error:
            print(json.dumps({'error': type(error).__name__}), flush=True)
