"""Offline, read-only notehead observations in original page coordinates."""

import argparse
from bisect import bisect_right
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
from pydantic import BaseModel

from scoreocr.models import PageGeometry, StaffBox

MAX_LEDGER_LINES = 6


class Head(BaseModel):
    measure: int
    staff: str
    center: tuple[float, float]
    box: tuple[int, int, int, int]
    position: int
    pitch: str | None
    confidence: float


class ClefEvent(BaseModel):
    system: int
    staff: str
    x: int
    clef: str
    correlation: float


@lru_cache(maxsize=2)
def _template(clef):
    path = Path(__file__).with_name(f"{clef}.png")
    glyph = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if glyph is None:
        raise ValueError(f"missing clef template {path}")
    return glyph


def _clef_events(source, lines, spacing, system, name):
    candidates = []
    # The G curl and F dots anchor the glyphs to different staff lines.
    # The more compact bass shape is easier to confuse with other ink.
    for clef, line, anchor, threshold in (
        ("treble", 3, .63, .49), ("bass", 1, .29, .56)
    ):
        for scale in (1, .95, .8, .75):
            ratio = spacing * scale / 30
            glyph = cv2.resize(_template(clef), None, fx=ratio, fy=ratio,
                               interpolation=cv2.INTER_AREA)
            h, w = glyph.shape
            y = round(lines[line] - anchor * h)
            pad = round(.35 * spacing)
            strip = source[max(0, y - pad):y + h + pad]
            if strip.shape[0] < h or strip.shape[1] < w:
                continue
            scores = cv2.matchTemplate(255 - strip, glyph, cv2.TM_CCOEFF_NORMED).max(axis=0)
            for x in np.flatnonzero(scores >= threshold):
                candidates.append((float(scores[x]), int(x + w // 2), clef))

    # Collapse neighboring offsets and scales before applying changes in reading order.
    events = []
    for score, x, clef in sorted(candidates, reverse=True):
        if all(abs(x - event.x) > spacing for event in events):
            events.append(ClefEvent(system=system, staff=name, x=x, clef=clef,
                                    correlation=score))
    return sorted(events, key=lambda event: event.x)


class Report(BaseModel):
    page: str
    detector: str
    clefs: dict[str, str | None]
    heads: list[Head]
    clef_events: list[ClefEvent] = []


def diatonic(position: int, clef: str | None) -> str | None:
    if clef is None:
        return None
    # Bottom lines are E4 and G2. C starts each new octave.
    base = {"treble": 4 * 7 + 2, "bass": 2 * 7 + 4}[clef]
    octave, letter = divmod(base + position, 7)
    return f"{'CDEFGAB'[letter]}{octave}"


def _split_cluster(component, left, top, spacing):
    """Separate touching filled heads at local maxima of ink thickness."""
    # Without a paper border the distance transform cannot see the outside
    # of a tight crop. A flat ridge (e.g. a thick beam) is one peak.
    padded = np.pad(component.astype(np.uint8), 1)
    distance = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1]
    # Smooth pixel-scale ridges so one tilted head does not yield two peaks.
    distance = cv2.GaussianBlur(distance, (0, 0), 0.1 * spacing)
    radius = max(1, round(0.35 * spacing))
    kernel = np.ones((2 * radius + 1, 2 * radius + 1), np.uint8)
    peaks = (distance == cv2.dilate(distance, kernel)) & (distance >= 0.32 * spacing)
    _, _, _, centers = cv2.connectedComponentsWithStats(peaks.astype(np.uint8))
    centers = centers[1:]
    if not 2 <= len(centers) <= 6:
        return
    # Staggered seconds and vertical stacks share no fixed splitting axis.
    ys, xs = np.nonzero(component)
    owner = np.argmin([(xs - x)**2 + (ys - y)**2 for x, y in centers], axis=0)
    parts = []
    for i in range(len(centers)):
        x, y = xs[owner == i], ys[owner == i]
        if not len(x):
            return
        w, h = np.ptp(x) + 1, np.ptp(y) + 1
        fill = len(x) / (w * h)
        if not (0.8 <= w / spacing <= 1.65 and 0.65 <= h / spacing <= 1.3
                and 0.9 <= w / h <= 2 and 0.55 <= fill <= 0.96):
            return
        box = (left + x.min(), top + y.min(), left + x.max() + 1, top + y.max() + 1)
        parts.append(((left + x.mean(), top + y.mean()), box, fill))
    yield from parts


def _components(region, spacing, use_mask):
    if use_mask:
        binary = cv2.threshold(region, 127, 255, cv2.THRESH_BINARY)[1]
    else:
        binary = cv2.threshold(region, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
        # A head-sized opening removes thin lines and stems without cutting
        # through a head centered on a staff line.
        size = (2 * round(0.35 * spacing) + 1, 2 * round(0.25 * spacing) + 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, size)
        binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
    _, labels, stats, centers = cv2.connectedComponentsWithStats(binary)
    for label, ((x, y, w, h, area), center) in enumerate(zip(stats[1:], centers[1:]), 1):
        if w < 0.8 * spacing or h < 0.55 * spacing:
            continue
        if w > 1.65 * spacing or h > 1.25 * spacing:
            if (spacing <= w <= 3.4 * spacing and 1.2 * spacing <= h <= 6.5 * spacing
                    and area >= 1.1 * spacing**2):
                yield from _split_cluster(labels[y:y+h, x:x+w] == label, x, y, spacing)
            continue
        fill = area / (w * h)
        if fill >= 0.55 and 1 <= w / h <= 2:
            yield center, (x, y, x + w, y + h), fill


def _ledger_supported(source, cx, staff: StaffBox, spacing, position):
    """Require a horizontal stroke wider than a head at each ledger level."""
    beyond = max(-position, position - 8)
    if beyond <= 1:
        return True
    count = beyond // 2
    if count > MAX_LEDGER_LINES:
        return False
    edge, direction = (staff.bottom, 1) if position < 0 else (staff.top, -1)
    radius = round(0.8 * spacing)
    tolerance = max(1, round(0.16 * spacing))
    x = round(cx)
    if x - radius < 0 or x + radius >= source.shape[1]:
        return False
    for level in range(1, count + 1):
        y = round(edge + direction * level * spacing)
        strip = source[max(0, y-tolerance):y+tolerance+1, x-radius:x+radius+1]
        # Test an individual row so that a stem or two separate ink fragments
        # cannot add up to a ledger. Allow small scan defects along the stroke.
        if not np.any((strip < 180).mean(axis=1) >= 0.94):
            return False
    return True


def _staff_candidates(image, staff, spacing, lo, hi, use_mask):
    # Preserve the old staff crop for Otsu: extra white margins can change
    # the threshold enough to lose blurred heads inside the staff.
    pad = round(2 * spacing)
    reach = (MAX_LEDGER_LINES + 1.5) * spacing
    windows = [
        (max(0, staff.top - pad), staff.bottom + pad, False),
        (max(0, round(max(lo - spacing, staff.top - reach))),
         round(min(hi + spacing, staff.bottom + reach)), True),
    ]
    for top, bottom, extended in windows:
        for (x, y), (x0, y0, x1, y1), fill in _components(image[top:bottom], spacing, use_mask):
            y += top
            if not lo <= y < hi:
                continue
            steps = 2 * (staff.bottom - y) / spacing
            position = round(steps)
            if abs(steps - position) > 0.35 or extended == (-1 <= position <= 9):
                continue
            yield x, y, (x0, top + y0, x1, top + y1), fill, position


def probe(directory: Path, upper=None, lower=None, mask: Path | None = None) -> Report:
    geo = PageGeometry.model_validate_json((directory / "geometry.json").read_text())
    image = cv2.imread(str(directory / "source.png"), cv2.IMREAD_GRAYSCALE)
    if image is None or image.shape != (geo.height, geo.width):
        raise ValueError("source.png must match geometry dimensions")
    source = image
    if mask is not None:
        candidate = cv2.imread(str(mask), cv2.IMREAD_UNCHANGED)
        if (candidate is None or candidate.shape != image.shape or candidate.dtype != np.uint8
                or mask.suffix.lower() != ".png"):
            raise ValueError("mask must be a source-sized grayscale uint8 PNG")
        image = candidate

    clefs = {"upper": upper, "lower": lower}
    heads = []
    staves = [staff for system in geo.systems for staff in system.staves]
    boundaries = [0] + [(a.bottom + b.top) / 2 for a, b in pairwise(staves)] + [geo.height]
    ownership = pairwise(boundaries)
    active = {"upper": "treble", "lower": "bass"}
    events = []
    for number, system in enumerate(geo.systems, 1):
        for name, staff in zip(clefs, system.staves, strict=True):
            spacing = (staff.bottom - staff.top) / 4
            if spacing <= 0 or len(staff.line_ys) != 5:
                raise ValueError("expected five descending staff lines")
            changes = []
            initial = clefs[name]
            if initial == "auto":
                initial = active[name]
                changes = _clef_events(source, staff.line_ys, spacing, number, name)
                if changes:
                    active[name] = changes[-1].clef
                    events.extend(changes)
            offsets = [event.x for event in changes]
            labels = [initial] + [event.clef for event in changes]
            lo, hi = next(ownership)
            candidates = _staff_candidates(image, staff, spacing, lo, hi, mask is not None)
            for cx, cy, box, fill, position in candidates:
                index = bisect_right(system.barline_xs, cx) - 1
                if not 0 <= index < len(system.measure_numbers):
                    continue
                if not _ledger_supported(source, cx, staff, spacing, position):
                    continue
                heads.append(Head(
                    measure=system.measure_numbers[index], staff=name, center=(cx, cy),
                    box=box, position=position,
                    pitch=diatonic(position, labels[bisect_right(offsets, cx)]), confidence=fill,
                ))
    heads.sort(key=lambda head: (head.measure, head.center))
    return Report(page=geo.page, detector="mask" if mask else "opencv", clefs=clefs,
                  heads=heads, clef_events=events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--upper", choices=("treble", "bass", "auto"))
    parser.add_argument("--lower", choices=("treble", "bass", "auto"))
    parser.add_argument("--mask", type=Path)
    args = parser.parse_args()
    try:
        report = probe(**vars(args))
    except (OSError, ValueError, cv2.error) as exc:
        parser.error(str(exc))
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
