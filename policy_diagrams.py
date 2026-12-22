"""Read vector flowchart connections when the PDF contains explicit arrow geometry."""

import math
import re
from collections import defaultdict
from decimal import Decimal

import pymupdf


VISUAL_HEADING = re.compile(
    r'\b(?:flow\s*chart|process\s+flow|diagram|workflow|process for|decision tree|organization(?:al)? chart)\b',
    re.I,
)
GRAPH_HEADING = re.compile(r'\b(?:graph|bar chart|column chart|trend chart|plot)\b', re.I)
GRAPH_VALUE = re.compile(r'(?:₹|Rs\.?\s*|INR\s*|\$)?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:%|days?|hours?|months?)?', re.I)


def labeled_bar_values(bars, words, font_size, *, title_words=None):
    """Associate printed labels with a single series of evenly spaced columns."""
    if not 2 <= len(bars) <= 16 or not font_size:
        return []
    bars = sorted(bars, key=lambda box: box.x0)
    width = bars[0].width
    baseline = bars[0].y1
    if any(abs(box.width - width) > width * .2 or abs(box.y1 - baseline) > font_size * .35 for box in bars):
        return []
    gaps = [right.x0 - left.x1 for left, right in zip(bars, bars[1:])]
    if min(gaps) < width * .2 or max(gaps) - min(gaps) > width * .35:
        return []
    rows = []
    for index, box in enumerate(bars):
        left = bars[index - 1].x1 + gaps[index - 1] / 2 if index else box.x0 - gaps[0] / 2
        right = box.x1 + gaps[index] / 2 if index < len(gaps) else box.x1 + gaps[-1] / 2
        in_band = [(bounds, word) for bounds, word in words if left < (bounds.x0 + bounds.x1) / 2 < right]
        category = [(bounds, word) for bounds, word in in_band
                    if baseline - font_size * .1 <= bounds.y0 <= baseline + font_size * 1.35]
        if not category or max(bounds.y0 for bounds, _ in category) - min(bounds.y0 for bounds, _ in category) > font_size * .45:
            return []
        label = ' '.join(word for _, word in sorted(category, key=lambda item: item[0].x0))
        amounts = [(bounds, word) for bounds, word in in_band
                   if box.y0 - font_size * 1.6 <= bounds.y1 <= box.y0 + font_size * .25]
        value = ' '.join(word for _, word in sorted(amounts, key=lambda item: item[0].x0))
        match = GRAPH_VALUE.fullmatch(value)
        if not label or not match or not re.search(r'[a-zA-Z\u0900-\u097f]|^\d{4}$', label):
            return []
        rows.append((label, value, Decimal(match[1].replace(',', '')), box.height))
    if len({label.casefold() for label, _, _, _ in rows}) != len(rows):
        return []
    ordered = sorted((number, height) for _, _, number, height in rows)
    if any((number < next_number and height >= next_height)
           or (number == next_number and abs(height - next_height) > font_size * .4)
           for (number, height), (next_number, next_height) in zip(ordered, ordered[1:])):
        return []
    top = min(box.y0 for box in bars)
    center = (bars[0].x0 + bars[-1].x1) / 2
    candidates = [(bounds, word) for bounds, word in (words if title_words is None else title_words)
                  if bars[0].x0 - width <= (bounds.x0 + bounds.x1) / 2 <= bars[-1].x1 + width
                  and top - 8 * font_size <= bounds.y1 <= top - 2 * font_size
                  and not GRAPH_VALUE.fullmatch(word)]
    if not candidates:
        return []
    bottom = max(bounds.y1 for bounds, _ in candidates)
    title = [(bounds, word) for bounds, word in candidates if bottom - bounds.y1 <= font_size * .45]
    if abs((min(bounds.x0 for bounds, _ in title) + max(bounds.x1 for bounds, _ in title)) / 2 - center) > width:
        return []
    metric = ' '.join(word for _, word in sorted(title, key=lambda item: item[0].x0))
    if not 3 <= len(metric) <= 140 or any('|' in value for value in (metric, *(row[0] for row in rows))):
        return []
    return [(metric, label, value) for label, value, _, _ in rows]


def vector_graph_values(page):
    groups = defaultdict(list)
    for drawing in page.get_cdrawings():
        if not drawing.get('fill') or drawing.get('fill_opacity', 1) < .7:
            continue
        for item in drawing['items']:
            if item[0] != 're':
                continue
            box = pymupdf.Rect(item[1])
            if 10 <= box.width <= page.rect.width / 4 and 6 <= box.height <= page.rect.height * .65:
                groups[(drawing['fill'], round(box.y1 / 3))].append(box)
    groups = [boxes for boxes in groups.values() if 2 <= len(boxes) <= 16]
    if not groups:
        return []
    words = [(pymupdf.Rect(item[:4]), item[4]) for item in page.get_text('words') if item[4].strip()]
    if not words:
        return []
    sizes = sorted(bounds.height for bounds, _ in words)
    return list(dict.fromkeys(row for boxes in groups for row in labeled_bar_values(
        boxes, words, sizes[len(sizes) // 2],
    )))


def significant_images(page, *, minimum_area=.065):
    page_bounds = page.rect * page.derotation_matrix
    area = page_bounds.get_area()
    boxes = set()
    for image in page.get_image_info(xrefs=False):
        rect = pymupdf.Rect(image['bbox']) & page_bounds
        if rect.width >= 90 and rect.height >= 55 and rect.get_area() >= area * minimum_area:
            boxes.add(tuple(rect))
    return [pymupdf.Rect(box) for box in sorted(boxes, key=lambda box: (box[1], box[0]))]


def clean_word(word):
    midpoint = len(word) // 2
    if midpoint >= 3 and len(word) % 2 == 0 and word[:midpoint] == word[midpoint:] and word.isalpha():
        return word[:midpoint]
    return word


def readable_chart_label(text):
    # Leave the extracted wording intact in citations and fix observed OCR errors in the display.
    replacements = {
        'requ red': 'Required', 'req-ired': 'Required', 'smali': 'small', 'changcs': 'changes',
        'systemfor': 'system for', 'change over': 'changeover', 'perfcrm': 'Perform',
        'inform concern users': 'Inform the concerned users',
        'inform back to all concerned users': 'notify all concerned users',
    }
    pattern = r'\b(?:' + '|'.join(map(re.escape, replacements)) + r')\b'
    return re.sub(pattern, lambda match: replacements[match[0].casefold()], text.rstrip('.?!'), flags=re.I)


_ARROW_PREFIX = 'Flowchart arrow: '
_SEQUENCE = re.compile(r'\b(?:then|before|after|once|precedes?|follows?)\b', re.I)
_TIME_CLAUSE = re.compile(r'^\s*(?:only\s+)?(before|after|once)\s+([^,;]+)[,;]\s*(.+)$', re.I)
_NEGATED_ACTION = re.compile(
    r"\b(?:never|cannot|(?:do|does|did|should|must|may)\s+not|(?:do|does|did|should|must|ca)n['’]t)\b", re.I,
)


def _step_words(text):
    return [word for word in re.findall(r'[^\W_]+', text.casefold()) if word != 'the']


def _step_pattern(label):
    words = _step_words(readable_chart_label(label))
    if len(words) < 2:
        return None
    verb, *description = words
    forms = {verb, verb + 's', verb + ('d' if verb.endswith('e') else 'ed'), verb.removesuffix('e') + 'ing'}
    if verb == 'send':
        forms.add('sent')
    return re.compile(r'\b(?:' + '|'.join(map(re.escape, sorted(forms))) + r') ' +
                      re.escape(' '.join(description)) + r'\b')


def _stated_step_order(text):
    for sentence in re.split(r'[.!?](?!\s+then\b)\s+', text, flags=re.I):
        if _NEGATED_ACTION.search(sentence):
            continue
        if leading := _TIME_CLAUSE.fullmatch(sentence):
            marker, left, right = leading.groups()
            yield (right, left) if marker.casefold() == 'before' else (left, right)
            continue
        for marker in _SEQUENCE.finditer(sentence):
            left, right = sentence[:marker.start()], sentence[marker.end():]
            yield (right, left) if marker[0].casefold() in {'after', 'once', 'follow', 'follows'} else (left, right)


def contradicts_flowchart_order(text, evidence):
    """Detect a stated reversal when both steps can be identified in a cited arrow."""
    arrows = []
    for line in evidence:
        if not line.startswith(_ARROW_PREFIX):
            continue
        source, arrow, target = line.removeprefix(_ARROW_PREFIX).partition(' → ')
        if arrow and (start := _step_pattern(source)) and (end := _step_pattern(target.split(' (branch: ', 1)[0])):
            arrows.append((start, end))
    if not arrows:
        return False

    def matches(start, end, left, right):
        return start.search(left) and end.search(right) and not (start.search(right) or end.search(left))

    for first, second in _stated_step_order(text):
        left, right = ' '.join(_step_words(first)), ' '.join(_step_words(second))
        if any(matches(end, start, left, right) for start, end in arrows) and not any(
            matches(start, end, left, right) for start, end in arrows
        ):
            return True
    return False


def flowchart_edges(page, *, regions=None):
    drawings = page.get_drawings()
    if not 4 <= len(drawings) <= 3500:
        return []
    words = page.get_text('words', sort=True)
    nodes = {}
    segments = set()
    arrows = {}
    for drawing in drawings:
        items, box = drawing['items'], drawing['rect']
        if 36 <= box.width <= page.rect.width * .72 and 13 <= box.height <= 155 and (
            drawing.get('closePath') or len(items) > 3 or len(items) == 1 and items[0][0] in {'re', 'qu'}
        ):
            contained = []
            for x0, y0, x1, y1, word, *_ in words:
                if not box.contains(pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)):
                    continue
                word = clean_word(word)
                if not any(word == old and abs(x0 - x) < 3 and abs(y0 - y) < 3 for x, y, old in contained[-4:]):
                    contained.append((x0, y0, word))
            text = ' '.join(word for _, _, word in contained)
            text = re.sub(r'\bResp(?:\s+Resp)?\s*:\s*:?\s*', '', text, flags=re.I)
            if 3 <= len(text) <= 450:
                nodes.setdefault(tuple(round(value, 1) for value in box), text)
        lines = [item for item in items if item[0] == 'l']
        if not lines or len(lines) != len(items):
            continue
        if drawing['type'] == 's' and len(lines) <= 3 and not drawing.get('closePath'):
            for _, left, right in lines:
                start, stop = tuple(round(value, 1) for value in left), tuple(round(value, 1) for value in right)
                if 3 <= math.dist(start, stop) <= 450:
                    segments.add(tuple(sorted((start, stop))))
        if drawing['type'] not in {'f', 'fs'} or len(lines) not in {2, 3}:
            continue
        vertices = list(dict.fromkeys(tuple(round(value, 1) for value in point)
                                      for _, first, second in lines for point in (first, second)))
        if len(vertices) != 3 or not (2 <= box.width <= 16 and 2 <= box.height <= 16):
            continue
        apex = min(range(3), key=lambda i: math.dist(vertices[(i + 1) % 3], vertices[(i + 2) % 3]))
        tip = vertices[apex]
        a, b = vertices[(apex + 1) % 3], vertices[(apex + 2) % 3]
        base = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if 2 <= math.dist(tip, base) <= 16:
            arrows[tip] = base
    if len(nodes) < 2 or not arrows or len(segments) > 180:
        return []
    # Keep the smallest box when a larger drawing surrounds an individual node.
    labeled = sorted(nodes.items(), key=lambda pair: pymupdf.Rect(pair[0]).get_area())
    outline = []
    for bounds, label in labeled:
        rect = pymupdf.Rect(bounds)
        if not any((rect & other).get_area() >= .88 * min(rect.get_area(), other.get_area())
                   for other, _ in outline):
            outline.append((rect, label))

    def nearby(point, tolerance):
        x, y = point
        matches = []
        for index, (rect, _) in enumerate(outline):
            horizontal = max(rect.x0 - x, x - rect.x1, 0)
            vertical = max(rect.y0 - y, y - rect.y1, 0)
            distance = math.hypot(horizontal, vertical)
            if distance <= tolerance:
                matches.append((distance, index))
        matches.sort()
        if matches and (len(matches) == 1 or matches[1][0] - matches[0][0] >= 1.5):
            return matches[0][1]
        return None

    edges = {}
    for tip, base in arrows.items():
        destination = nearby(tip, 5)
        if destination is None:
            continue
        pending = [(base, [])]
        visited = set()
        origins = {}
        while pending:
            point, route = pending.pop()
            if point in visited or len(route) > 6:
                continue
            visited.add(point)
            origin = nearby(point, 8) if route else None
            if origin is not None and origin != destination:
                origins.setdefault(origin, route)
                continue
            for first, last in sorted(segments):
                for end, following in ((first, last), (last, first)):
                    if following not in visited and math.dist(point, end) <= 5:
                        pending.append((following, [*route, (end, following)]))
        if len(origins) == 1:
            origin, route = next(iter(origins.items()))
            edges.setdefault((origin, destination), route)
    if len(edges) < 2:
        return []

    if regions is not None:
        bounds = pymupdf.Rect()
        for (origin, destination), route in edges.items():
            bounds |= outline[origin][0] | outline[destination][0]
            for segment in route:
                for point in segment:
                    bounds.include_point(point)
        regions.append(bounds + (-18, -18, 18, 18))

    branches = {}
    for x0, y0, x1, y1, word, *_ in words:
        if word.casefold() not in {'yes', 'no'}:
            continue
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        candidates = []
        for edge, route in edges.items():
            if sum(other[0] == edge[0] for other in edges) < 2:
                continue
            distance = min(math.hypot(max(min(a[0], b[0]) - x, x - max(a[0], b[0]), 0),
                                      max(min(a[1], b[1]) - y, y - max(a[1], b[1]), 0)) for a, b in route)
            if distance <= 22:
                candidates.append((distance, edge))
        candidates.sort()
        if candidates and (len(candidates) == 1 or candidates[1][0] - candidates[0][0] >= 4):
            branches[candidates[0][1]] = word.title()
    return [(outline[origin][1], branches.get((origin, destination), ''), outline[destination][1])
            for origin, destination in edges]
