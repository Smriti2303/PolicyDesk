"""Build local, page-cited layout evidence without blocking PolicyDesk chat."""

import atexit
import json
import logging
import os
import queue
import re
import subprocess
import threading
from collections import defaultdict, deque
from pathlib import Path

import pymupdf

from policy_diagrams import GRAPH_HEADING, GRAPH_VALUE, VISUAL_HEADING, flowchart_edges, significant_images, vector_graph_values
from policy_guardrails import untrusted_instruction
from policy_tables import GENERIC, TABLE_HEADER, table_terms


LAYOUT_REVISION = 4
PREVIOUS_LAYOUT_REVISION = 2
READABLE_LAYOUT_REVISIONS = (LAYOUT_REVISION, 3, PREVIOUS_LAYOUT_REVISION)
ROOT = Path(__file__).resolve().parent
WORKER_HOME = ROOT / '.layout-venv'
LOG = logging.getLogger('uvicorn.error')
PROCESS_WORDS = re.compile(r'\b(?:approve\w*|satisfactory|reject\w*|forward\w*|submit\w*|escalat\w*)\b', re.I)


def enabled():
    return (WORKER_HOME / '.ready').is_file() and (WORKER_HOME / 'Scripts' / 'python.exe').is_file()


class LocalWorker:
    """Keep the CPU models loaded across documents while the index worker runs."""

    def __init__(self):
        self.process = None
        self.responses = None

    def stop(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                pass
            self.process = None

    def request(self, path, pages, parse, arrows_only):
        if self.process is None or self.process.poll() is not None:
            environment = {key: value for key, value in os.environ.items()
                           if not key.upper().endswith(('_API_KEY', '_API_TOKEN'))}
            self.process = subprocess.Popen(
                [str(WORKER_HOME / 'Scripts' / 'python.exe'), str(ROOT / 'policy_layout_worker.py')],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=ROOT, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                env={**environment, 'HF_HUB_DISABLE_TELEMETRY': '1', 'HF_HUB_OFFLINE': '1'},
            )
            self.responses = queue.Queue()
            stream, results = self.process.stdout, self.responses

            def read():
                for line in stream:
                    if line.lstrip().startswith('{'):
                        results.put(line)
                results.put(None)

            threading.Thread(target=read, daemon=True, name='docling-output').start()
        try:
            self.process.stdin.write(json.dumps({
                'path': str(path), 'pages': pages, 'parse': parse, 'arrows_only': arrows_only,
            }) + '\n')
            self.process.stdin.flush()
            line = self.responses.get(timeout=90 + 45 * len(pages))
            if line is None:
                raise ValueError('local layout worker stopped')
            result = json.loads(line)
            if 'pages' not in result:
                raise ValueError('local layout worker could not read the PDF')
            return result
        except (OSError, ValueError, queue.Empty):
            self.stop()
            raise


worker = LocalWorker()
atexit.register(worker.stop)


def figure_regions(page, images, flowcharts=()):
    """Store page-relative, rotation-aware bounds for the cited visual evidence."""
    bounds = page.rect
    seen = []
    figures = []
    for label, regions in (('Flowchart', flowcharts), ('Figure', images)):
        for region in regions:
            rectangle = (region * page.rotation_matrix) & bounds
            if rectangle.is_empty or rectangle.get_area() >= bounds.get_area() * .91:
                continue
            if any((rectangle & prior).get_area() >= .88 * min(rectangle.get_area(), prior.get_area())
                   for prior in seen):
                continue
            seen.append(rectangle)
            figures.append({
                'label': label,
                'left': (rectangle.x0 - bounds.x0) / bounds.width,
                'top': (rectangle.y0 - bounds.y0) / bounds.height,
                'width': rectangle.width / bounds.width,
                'height': rectangle.height / bounds.height,
            })
            if len(figures) == 8:
                return figures
    return figures


def index_layout(path, known_tables, stored=None, *, checkpoint=None):
    selected = []
    parse = set()
    arrows_only = set()
    visual = dict(stored or {})
    with pymupdf.open(path) as document:
        for page in document:
            number = page.number + 1
            text = page.get_text()
            is_visual = bool(VISUAL_HEADING.search(text))
            images = significant_images(page, minimum_area=.013)
            has_image = any(region.get_area() >= page.rect.get_area() * .065 for region in images)
            regions = []
            if values := vector_graph_values(page):
                visual.setdefault(number, {})['vector_graphs'] = values
            if is_visual or len(set(match.casefold() for match in PROCESS_WORDS.findall(text))) >= 2:
                edges = flowchart_edges(page, regions=regions)
                if edges:
                    visual.setdefault(number, {})['edges'] = edges
            if figures := figure_regions(page, images, regions):
                visual.setdefault(number, {})['figures'] = figures
            table_hint = number not in known_tables and any(
                len(set(TABLE_HEADER.findall(line))) >= 2 and re.search(r'\s{2,}', line.strip())
                for line in page.get_text('text', sort=True).splitlines()
            )
            prior = visual.get(number, {})
            needs_arrows = prior.get('labels') and not prior.get('edges') and not prior.get('raster_checked')
            labels = prior.get('labels', ())
            needs_graphs = 'raster_graphs' not in prior and (
                GRAPH_HEADING.search(text + ' ' + ' '.join(labels))
                or sum(bool(GRAPH_VALUE.fullmatch(label)) for label in labels) >= 2
            )
            if (has_image or table_hint) and 'labels' not in prior:
                selected.append(number)
            elif has_image and (needs_arrows or needs_graphs):
                selected.append(number)
                arrows_only.add(number)
            if table_hint or has_image and (len(text.strip()) < 140 or is_visual and len(text.strip()) < 650):
                parse.add(number)
    if visual and checkpoint:
        checkpoint(visual, False)
    incomplete = False
    for start in range(0, len(selected), 4):
        batch = selected[start:start + 4]
        try:
            result = worker.request(path, batch, [number for number in batch if number in parse],
                                    [number for number in batch if number in arrows_only])
        except (OSError, ValueError, queue.Empty) as error:
            LOG.warning('PolicyDesk local layout worker unavailable (%s)', type(error).__name__)
            return visual, False
        incomplete = incomplete or bool(result['errors'])
        for number, data in result['pages'].items():
            page = visual.setdefault(int(number), {})
            page.update(data)
        if checkpoint:
            checkpoint(visual, False)
    return visual, not incomplete


def arrow_evidence(source, branch, target):
    return f'Flowchart arrow: {source} → {target}' + (f' (branch: {branch})' if branch else '')


def chart_edges(layout):
    edges = layout.get('edges') or layout.get('raster_edges', ())
    return [edge for edge in edges if not any(untrusted_instruction(label) for label in edge)]


def layout_evidence(layout):
    lines = [arrow_evidence(*edge) for edge in chart_edges(layout)]
    lines.extend(f'Policy chart value ({metric}) | Category: {label} | Value: {value}'
                 for metric, label, value in dict.fromkeys(
                     tuple(row) for key in ('vector_graphs', 'raster_graphs') for row in layout.get(key, ())
                 ))
    labels = layout.get('labels', ())
    for start in range(0, len(labels), 10):
        lines.append('Diagram or image text (OCR; arrow order unverified): ' + ' | '.join(labels[start:start + 10]))
    return lines


def flowchart_context(passages, question, *, explicit=False, named=False, budget=5600):
    """Keep a matched decision, its alternatives and the connected steps together."""
    terms = table_terms(question) - GENERIC - {
        'flow', 'chart', 'flowchart', 'diagram', 'workflow', 'decision', 'steps', 'process', 'policy',
    }
    candidates = []
    for source, page in enumerate(passages, 1):
        edges = [tuple(edge) for edge in chart_edges(page.get('layout', {}))
                 if len(edge) == 3 and edge[0] and edge[2]]
        outgoing = defaultdict(list)
        incoming = defaultdict(list)
        for edge in edges:
            outgoing[edge[0]].append(edge)
            incoming[edge[2]].append(edge)
        remaining = dict.fromkeys(node for start, _, end in edges for node in (start, end))
        while remaining:
            connected = set()
            pending = deque([next(iter(remaining))])
            while pending:
                node = pending.popleft()
                if node not in remaining:
                    continue
                del remaining[node]
                connected.add(node)
                pending.extend(end for _, _, end in outgoing[node])
                pending.extend(start for start, _, _ in incoming[node])
            title = table_terms(page['name'].split(' · ', 1)[0])
            node_matches = [len(terms.intersection(table_terms(node))) for node in connected]
            strongest = max(node_matches)
            matches = sum(bool(count) for count in node_matches)
            title_hits = len(terms & title)
            if not (strongest or explicit and (named or title_hits)):
                continue
            if not explicit and strongest < 2 and not (named and matches >= 2):
                continue
            active = {start for start, _, _ in edges if start in connected}
            # Visit roots first. Then cover cycles and avoid repeating steps at a merge.
            ordered = [node for node in outgoing if node in active]
            pending.extend([node for node in ordered if not incoming[node]])
            pending.extend(ordered)
            visited = set()
            chart = []
            while pending:
                node = pending.popleft()
                if node in visited:
                    continue
                visited.add(node)
                chart.extend(arrow_evidence(*edge) for edge in outgoing[node])
                pending.extendleft(reversed([end for _, _, end in outgoing[node]]))
            score = 6 * strongest + 2 * min(matches, 5) + 3 * title_hits
            candidates.append((score, source, chart))
    context = {}
    best = max((item[0] for item in candidates), default=0)
    for index, (score, source, chart) in enumerate(sorted(candidates, key=lambda item: (-item[0], item[1]))):
        if index >= 3 or 2 * score < best:
            break
        size = sum(len(line) for line in chart)
        if size <= budget:
            context.setdefault(source, []).extend(chart)
            budget -= size
    return context


def data_tables(layout):
    """Suppress administrative page headers that a layout parser detected as tables."""
    table_headers = re.compile(
        r'\b(?:version no|effective date|prepared by|reviewed by|approved by|distribution details|page no)\b', re.I
    )
    return [table for table in layout.get('tables', ())
            if len(table_headers.findall(' '.join(cell for row in table[:2] for cell in row))) < 2]


def search_layout_pages(index, catalog, question):
    requested = table_terms(question) - GENERIC
    if not requested:
        return []
    visual = bool(VISUAL_HEADING.search(question) or GRAPH_HEADING.search(question)
                  or re.search(r'\b(?:arrows?|decision|steps|process)\b', question, re.I))
    ranks = []
    for doc, pages in index.items():
        title_matches = len(table_terms(catalog[doc]['title']) & requested)
        for number, layout in pages.items():
            lines = [*layout_evidence(layout), *layout.get('text', ())]
            if not lines:
                continue
            matches = max((len(requested & table_terms(line)) for line in lines), default=0)
            if matches or (visual and title_matches):
                score = 3 * title_matches + 4 * matches + (3 if visual else 0)
                if score >= 5:
                    ranks.append((-score, doc, number))
    return [(doc, number) for _, doc, number in sorted(ranks)[:4]]
