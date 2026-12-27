from pathlib import Path

import cv2
import numpy as np

from scoreocr.models import PageGeometry, StaffBox, SystemBox
from scoreocr.workspace import Workspace

ROW_LINE_FRACTION = 0.4    # a staff line spans ≥40% of page width
BARLINE_FRACTION = 0.75    # a barline covers ≥75% of the system height
CONTENT_GAP_SPACES = 1.5   # blank rows tolerated before a system's ink has ended
CONTENT_PAD_SPACES = 0.5   # breathing room outside the outermost ink
MIN_INK_PIXELS = 2         # dark pixels that make a row ink rather than speckle


class GeometryConfidenceError(Exception):
    pass


def _run_centers(mask: np.ndarray) -> list[int]:
    """Centers of consecutive-True runs in a 1-D boolean mask."""
    centers, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            centers.append((start + i - 1) // 2)
            start = None
    if start is not None:
        centers.append((start + len(mask) - 1) // 2)
    return centers


def _line_mask(dark: np.ndarray, fraction: float, *, horizontal: bool) -> np.ndarray:
    """Rows (or columns) holding one run at least `fraction` of the span across.

    A line has to be *continuous* to be a line. Scoring each row or column by
    its total dark pixels cannot tell one long line from many short collinear
    ones, and engraved music is full of the latter:

    - Tuplet and pedal brackets sit in the gap between the staves of a grand
      staff, one per measure and all on the same row. None is staff-line-long,
      but summed they ink half the page width and pass for a staff line — which
      leaves a staff-line count that is not a multiple of 5.
    - A treble stem above a bass stem at the same x, plus the ten staff lines
      they cross, ink three quarters of a system band and pass for a barline —
      which splits one measure in two and shifts every measure number after it.

    Eroding along the line's own axis keeps only runs that really are that long,
    and the two cases separate with room to spare: on a 300 DPI A4 page staff
    lines run to 83% of the width against a bracket row's 13%, and barlines span
    a whole band against a stem pair's 46%.
    """
    length = dark.shape[1] if horizontal else dark.shape[0]
    min_run = max(1, int(length * fraction))
    ksize = (min_run, 1) if horizontal else (1, min_run)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, ksize)
    # A pixel survives erosion only if the whole kernel around it is ink, so a
    # surviving row or column is exactly one that held a run that long. The
    # explicit zero border matters: OpenCV erodes against a border of max by
    # default, which would score a run reaching the edge as if it continued past
    # it — and a system band's first and last rows are staff lines that stems
    # land on, so stem pairs would keep passing for barlines.
    eroded = cv2.erode(dark.astype(np.uint8), kernel,
                       borderType=cv2.BORDER_CONSTANT, borderValue=0)
    return eroded.any(axis=1 if horizontal else 0)


def _group_staves(line_ys: list[int]) -> list[StaffBox]:
    if len(line_ys) < 5 or len(line_ys) % 5 != 0:
        raise GeometryConfidenceError(
            f"found {len(line_ys)} staff lines; expected a multiple of 5"
        )
    gaps = np.diff(line_ys)
    spacing = float(np.median(gaps))
    staves, current = [], [line_ys[0]]
    for y, gap in zip(line_ys[1:], gaps):
        if gap <= spacing * 2:
            current.append(y)
        else:
            staves.append(current)
            current = [y]
    staves.append(current)
    if any(len(s) != 5 for s in staves):
        raise GeometryConfidenceError(
            f"staff line groups of sizes {[len(s) for s in staves]}; expected 5s"
        )
    return [StaffBox(line_ys=s) for s in staves]


def _ink_edge(rows: np.ndarray, start: int, step: int, limit: int, gap: int) -> int:
    """Farthest inked row reachable from `start` in direction `step`.

    A system's music does not stop at its outermost staff line. Ledger lines,
    high and low noteheads, stems, beams and slurs sit outside the staves, and
    how far outside scales with the engraving: on the page that prompted this,
    ink reached four staff spaces past the bass staff. Padding the staff lines
    by a fixed pixel count therefore cannot work — the count that fits one scan
    shears notes off another, and a sheared notehead is read as the wrong pitch.

    So follow the ink instead. Content chains outward through stems and ledger
    lines, so scanning row by row and stopping only after `gap` consecutive
    blank rows walks out to the last note while the small breaks inside a chord,
    or between a beam and the staff, do not end the walk early. `limit` is the
    hard stop that keeps a run of ink from carrying the scan into whatever lies
    beyond the system.
    """
    lo, hi = (limit, start) if step < 0 else (start, limit)
    edge, blank, y = start, 0, start
    while True:
        y += step
        if not lo <= y <= hi:
            break
        if rows[y]:
            edge, blank = y, 0
        else:
            blank += 1
            if blank > gap:
                break
    return edge


def _content_bounds(dark: np.ndarray, system: SystemBox,
                    limit_top: int, limit_bottom: int) -> tuple[int, int]:
    """Vertical extent of everything belonging to `system`, ink included.

    Both tolerances are in staff spaces rather than pixels, because that is the
    unit music is engraved in: a note sits a whole number of spaces off the
    staff whatever the scan resolution, so a ratio transfers between pages and
    a pixel count does not.
    """
    rows = dark[:, system.left : system.right + 1].sum(axis=1) >= MIN_INK_PIXELS
    gap = max(1, round(system.staff_spacing * CONTENT_GAP_SPACES))
    pad = round(system.staff_spacing * CONTENT_PAD_SPACES)
    top = _ink_edge(rows, system.top, -1, limit_top, gap)
    bottom = _ink_edge(rows, system.bottom, 1, limit_bottom, gap)
    return max(top - pad, limit_top), min(bottom + pad, limit_bottom)


def detect_page_geometry(image_path: Path, page: str) -> PageGeometry:
    gray = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    dark = binary > 0
    try:
        return _detect(page, dark, dark, dark)
    except GeometryConfidenceError:
        # A page-wide Otsu threshold can keep the heavy bars and noteheads
        # while dropping every thin, blurred staff line.
        horizontal = _faint_lines(gray, horizontal=True)
        vertical = _faint_lines(gray, horizontal=False)
        return _detect(page, dark, horizontal, vertical, recovery=True)


def _faint_lines(gray: np.ndarray, *, horizontal: bool) -> np.ndarray:
    # Average along the stroke to suppress JPEG noise. Estimate the nearby
    # paper brightness across it so a shadow doesn't become a solid ink band.
    # Keep vertical smoothing short to avoid bridging aligned stems.
    # Limit smoothing on small scans so adjacent notes do not pull the
    # recovered staff center away from its original row. Use an odd kernel.
    span = min(45, max(15, (gray.shape[1] // 32) | 1))
    window = (span, 1) if horizontal else (1, 13)
    smooth = cv2.blur(gray, window)
    cross = (1, 31) if horizontal else (31, 1)
    paper = cv2.dilate(smooth, cv2.getStructuringElement(cv2.MORPH_RECT, cross))
    return cv2.subtract(paper, smooth) >= 24


def _detect(page: str, dark: np.ndarray, horizontal: np.ndarray,
            vertical: np.ndarray, *, recovery: bool = False) -> PageGeometry:
    height, width = dark.shape

    line_ys = _run_centers(_line_mask(horizontal, ROW_LINE_FRACTION, horizontal=True))
    if recovery and len(line_ys) > 10:
        # Smoothing can join adjacent pedal brackets into an isolated rule.
        # Discard only rows with no neighbour within two typical spaces.
        gaps = np.diff(line_ys)
        isolated = gaps > 2 * np.median(gaps)
        line_ys = [y for i, y in enumerate(line_ys)
                   if (i and not isolated[i - 1]) or (i < len(gaps) and not isolated[i])]
    staves = _group_staves(line_ys)
    if len(staves) % 2 != 0:
        raise GeometryConfidenceError(f"{len(staves)} staves do not pair into grand staves")

    if recovery:
        for staff in staves:
            gaps = np.diff(staff.line_ys)
            if np.max(np.abs(gaps - np.median(gaps))) > 0.25 * np.median(gaps):
                raise GeometryConfidenceError("irregular spacing in recovered staff")

    systems: list[SystemBox] = []
    next_measure = 1
    for i in range(0, len(staves), 2):
        treble, bass = staves[i], staves[i + 1]
        top, bottom = treble.top, bass.bottom
        band = dark[top : bottom + 1, :]
        # Total ink per column, which is the right measure for the system's
        # horizontal extent — any mark counts, continuous or not.
        col_fraction = band.sum(axis=0) / band.shape[0]
        if not (col_fraction > 0.05).any():
            raise GeometryConfidenceError("empty system band")
        left = int(np.argmax(col_fraction > 0.05))
        right = int(len(col_fraction) - np.argmax(col_fraction[::-1] > 0.05) - 1)
        barline_xs = _run_centers(_line_mask(
            vertical[top : bottom + 1, :], BARLINE_FRACTION, horizontal=False
        ))
        # Smoothing can straighten the brace just outside the opening bar.
        # A gap barely wider than one notehead cannot contain a first measure.
        if recovery and len(barline_xs) >= 2:
            space = (treble.bottom - treble.top) / 4
            if barline_xs[1] - barline_xs[0] <= 1.25 * space:
                barline_xs.pop(0)
        if len(barline_xs) < 2:
            raise GeometryConfidenceError("no barlines found in system")
        n_measures = len(barline_xs) - 1
        # Measured off this system's own staff lines, not the page's: staff size
        # varies between scans and can vary down a single page.
        spacing = float(np.median(
            np.concatenate([np.diff(treble.line_ys), np.diff(bass.line_ys)])
        ))
        systems.append(SystemBox(
            top=int(top), bottom=int(bottom), left=left, right=right,
            content_top=int(top), content_bottom=int(bottom), staff_spacing=spacing,
            staves=[treble, bass], barline_xs=[int(x) for x in barline_xs],
            measure_numbers=list(range(next_measure, next_measure + n_measures)),
        ))
        next_measure += n_measures

    # Content bounds come second because each system's is limited by its
    # neighbours: the gutter between two systems belongs to whichever one's ink
    # reaches into it, and the halfway line is where the claim changes hands.
    for i, system in enumerate(systems):
        limit_top = 0 if i == 0 else (systems[i - 1].bottom + system.top) // 2
        limit_bottom = (
            height - 1 if i == len(systems) - 1
            else (system.bottom + systems[i + 1].top) // 2
        )
        system.content_top, system.content_bottom = _content_bounds(
            dark, system, limit_top, limit_bottom
        )
    return PageGeometry(page=page, width=width, height=height, systems=systems)


def run_geometry(ws: Workspace) -> None:
    state = ws.load_state()
    next_measure = 1
    for entry in state.pages:
        geo = detect_page_geometry(ws.source_path(entry.page), entry.page)
        # shift measure numbers to continue across pages
        offset = next_measure - geo.systems[0].measure_numbers[0]
        for system in geo.systems:
            system.measure_numbers = [n + offset for n in system.measure_numbers]
        entry.measure_start = geo.systems[0].measure_numbers[0]
        entry.measure_end = geo.systems[-1].measure_numbers[-1]
        next_measure = entry.measure_end + 1
        ws.geometry_path(entry.page).write_text(geo.model_dump_json(indent=2))
    state.status = "geometry"
    ws.save_state(state)
