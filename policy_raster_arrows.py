"""Recover directed connections from scanned charts with distinct box and arrow colors."""

from collections import Counter

import cv2
import numpy as np


def color_layers(image):
    hue, saturation, value = cv2.split(cv2.cvtColor(image, cv2.COLOR_RGB2HSV))
    hues = hue.astype(np.int16)
    colored = (saturation >= 32) & (value >= 60)
    counts = np.bincount(hue[colored], minlength=180)
    layers = []
    for _ in range(5):
        peak = int(counts.argmax())
        if counts[peak] < max(80, image.shape[0] * image.shape[1] * .00014):
            break
        distances = np.abs(hues - peak)
        mask = colored & (np.minimum(distances, 180 - distances) <= 8)
        layers.append(cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE,
                                       np.ones((3, 3), dtype=np.uint8)))
        indices = np.abs(np.arange(180) - peak)
        counts[np.minimum(indices, 180 - indices) <= 15] = 0
    return layers


def box_outlines(layer, scale):
    boxes = []
    layer = cv2.morphologyEx(layer, cv2.MORPH_CLOSE, np.ones((7, 7), dtype=np.uint8))
    contours, _ = cv2.findContours(layer, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        _, _, width, height = cv2.boundingRect(contour)
        if not (65 * scale <= width <= layer.shape[1] * .55 and 38 * scale <= height <= layer.shape[0] * .48):
            continue
        polygon = cv2.approxPolyDP(contour, .022 * cv2.arcLength(contour, True), True)
        if len(polygon) not in range(4, 9) or not cv2.isContourConvex(polygon):
            continue
        boxes.append(polygon)
    return boxes


def arrow_tips(x, y, direction, mask, scale):
    """Find two arrowhead wings and an incoming shaft, ignoring flat line ends."""
    dx, dy = direction
    tips = []
    head = round(11 * scale)
    width = round(5 * scale)
    height, length = mask.shape
    behind_x, behind_y = x - dx * head, y - dy * head
    valid = ((behind_x >= 0) & (behind_x < length) & (behind_y >= 0) & (behind_y < height))
    for index in np.flatnonzero(valid):
        px, py = int(x[index]), int(y[index])

        def ink(back, across):
            tx, ty = px - dx * back - dy * across, py - dy * back + dx * across
            return 0 <= tx < length and 0 <= ty < height and mask[ty, tx] != 0

        if any(ink(-ahead, cross) for ahead in range(2, width + 1)
               for cross in range(-width // 2, width // 2 + 1)):
            continue
        if not all(any(ink(back, cross) for cross in (-1, 0, 1))
                   for back in (head, round(19 * scale), round(27 * scale))):
            continue
        if all(any(ink(back, side * cross)
                   for back in range(round(6 * scale), round(16 * scale) + 1)
                   for cross in range(round(3.5 * scale), round(9 * scale) + 1)
                   if .38 <= cross / back <= 1)
               for side in (-1, 1)):
            tips.append((px, py))
    return tips


def connected_arrows(layer, boxes, scale):
    count, labels, stats, _ = cv2.connectedComponentsWithStats(layer)
    result = set()
    for label in range(1, count):
        left, top, width, height, area = stats[label]
        if area < 65 * scale or max(width, height) < 35 * scale:
            continue
        mask = (labels[top:top + height, left:left + width] == label).astype(np.uint8)
        y, x = np.nonzero(mask)
        # Compare only components close to at least two distinct chart nodes.
        near = {}
        origins = {}
        prox = round(25 * scale)
        reach = round(44 * scale)
        for index, (polygon, _) in enumerate(boxes):
            a, b, w, h = cv2.boundingRect(polygon)
            near_bounds = ((x + left >= a - reach) & (x + left <= a + w + reach)
                           & (y + top >= b - reach) & (y + top <= b + h + reach))
            distances = [(abs(cv2.pointPolygonTest(polygon, (int(px + left), int(py + top)), True)),
                          int(px), int(py)) for px, py in zip(x[near_bounds], y[near_bounds])]
            closest = min((distance for distance, _, _ in distances), default=float('inf'))
            if closest <= reach:
                origins[index] = closest
            contacts = [(px, py) for distance, px, py in distances if distance <= prox]
            if contacts:
                near[index] = contacts
        if not near or len(origins) < 2:
            continue
        targets = set()
        for index, contacts in near.items():
            polygon = boxes[index][0]
            cx, cy = np.asarray(contacts).T
            for dx, dy in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                check = prox + round(10 * scale)
                towards = np.asarray([
                    cv2.pointPolygonTest(polygon, (int(px + left + dx * check), int(py + top + dy * check)), False) >= 0
                    for px, py in contacts
                ])
                if arrow_tips(cx[towards], cy[towards], (dx, dy), mask, scale):
                    targets.add(index)
                    break
        starts = sorted((distance, index) for index, distance in origins.items() if index not in targets)
        if starts and (len(starts) == 1 or starts[1][0] - starts[0][0] > prox):
            origin = starts[0][1]
            result.update((origin, target) for target in targets)
    return result


def chart_colors(image):
    """Screen out photos and page decorations before loading OCR for older PDFs."""
    scale = max(.55, max(image.shape[:2]) / 1447)
    layers = color_layers(image)
    outlines = [box_outlines(layer, scale) for layer in layers] if len(layers) > 1 else []
    return (layers, outlines, scale) if any(3 <= len(boxes) <= 60 for boxes in outlines) else None


def raster_flowchart_edges(colors, detections):
    if colors is None:
        return []
    layers, outlines, scale = colors
    words = [(sum(point[0] for point in box) / 4, sum(point[1] for point in box) / 4, ' '.join(text.split()))
             for box, text, confidence in detections if confidence >= .45 and text.strip()]
    best = []
    for outline_layer, polygons in enumerate(outlines):
        boxes = []
        for polygon in polygons:
            inside = [(y, x, text) for x, y, text in words
                      if cv2.pointPolygonTest(polygon, (x, y), True) >= 4 * scale]
            if inside:
                order = sorted(inside, key=lambda item: (round(item[0] / (18 * scale)), item[1]))
                boxes.append((polygon, ' '.join(text for _, _, text in order)))
        if not 3 <= len(boxes) <= 60:
            continue
        links = set()
        for index, strokes in enumerate(layers):
            if index != outline_layer:
                links.update(connected_arrows(strokes, boxes, scale))
        if len(links) <= len(best):
            continue
        incoming = Counter(end for _, end in links)
        names = Counter(name.casefold() for _, name in boxes)
        standalone = []
        branches = []
        consumed = set()
        for start, end in sorted(links, reverse=True):
            label, destination = boxes[start][1], boxes[end][1]
            if destination.casefold() in {'yes', 'no'} and incoming[end] == 1 and names[label.casefold()] == 1:
                downstream = [boxes[target][1] for origin, target in sorted(links) if origin == end]
                if downstream and all(names[node.casefold()] == 1 for node in downstream):
                    branches.extend((label, destination.title(), node) for node in downstream)
                    consumed.add(end)
                    continue
            if names[label.casefold()] == names[destination.casefold()] == 1:
                branch = destination.title() if destination.casefold() in {'yes', 'no'} else ''
                standalone.append((start, (label, branch, destination)))
        candidate = [edge for start, edge in standalone if start not in consumed] + branches
        if len(candidate) > len(best):
            best = candidate
    return best if len(best) >= 2 else []
