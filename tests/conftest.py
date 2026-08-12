import pytest
from PIL import Image, ImageDraw

# Synthetic grand-staff page: 2 systems, 4 measures each.
STAFF_SPACING = 12          # px between staff lines
LEFT, RIGHT = 100, 1100
SYSTEM_TOPS = [200, 500]    # y of top line of the treble staff, per system
STAFF_GAP = 120             # treble top line -> bass top line offset
N_MEASURES = 4

# Ledger-line notes, drawn mid-measure-2 so they clear every barline.
LEDGER_X = LEFT + (RIGHT - LEFT) * 3 // 8
LEDGER_STEPS = 3            # ledger lines beyond the staff, one per space
NOTEHEAD_RY = 5
# How far ink reaches past the outermost staff line of the system.
LEDGER_REACH = LEDGER_STEPS * STAFF_SPACING + NOTEHEAD_RY


def draw_page(width=1200, height=800, inter_staff_brackets=False,
              stacked_stems=False, ledger_notes=False):
    img = Image.new("L", (width, height), color=255)
    d = ImageDraw.Draw(img)
    for sys_top in SYSTEM_TOPS:
        for staff_top in (sys_top, sys_top + STAFF_GAP):
            for i in range(5):
                y = staff_top + i * STAFF_SPACING
                d.line([(LEFT, y), (RIGHT, y)], fill=0, width=2)
        bottom = sys_top + STAFF_GAP + 4 * STAFF_SPACING
        for k in range(N_MEASURES + 1):
            x = LEFT + k * (RIGHT - LEFT) // N_MEASURES
            d.line([(x, sys_top), (x, bottom)], fill=0, width=3)
        if inter_staff_brackets:
            # Tuplet/pedal brackets in the gap between the treble and bass
            # staves: one short segment per measure, all at the same y. No
            # single one is staff-line-long, but together they cover half the
            # page width on that row.
            y = sys_top + 4 * STAFF_SPACING + (STAFF_GAP - 4 * STAFF_SPACING) // 2
            span = (RIGHT - LEFT) // N_MEASURES
            for k in range(N_MEASURES):
                x0 = LEFT + k * span + span // 10
                d.line([(x0, y), (x0 + int(span * 0.75), y)], fill=0, width=2)
        if stacked_stems:
            # A treble stem and a bass stem sharing an x, mid-measure. Together
            # with the staff lines they ink more than BARLINE_FRACTION of the
            # system band, but the inter-staff gap breaks the run.
            x = LEFT + (RIGHT - LEFT) // (2 * N_MEASURES)
            d.line([(x, sys_top), (x, sys_top + 70)], fill=0, width=3)
            d.line([(x, sys_top + 100), (x, bottom)], fill=0, width=3)
        if ledger_notes:
            # A high melody note above the treble staff and a low one below the
            # bass staff, each on its third ledger line with a stem running back
            # to the staff. Real engraving puts notes this far out routinely,
            # and how far out is a function of the page's staff spacing.
            for edge_y, direction in ((sys_top, -1), (bottom, 1)):
                for k in range(1, LEDGER_STEPS + 1):
                    y = edge_y + direction * k * STAFF_SPACING
                    d.line([(LEDGER_X - 14, y), (LEDGER_X + 14, y)], fill=0, width=2)
                head_y = edge_y + direction * LEDGER_STEPS * STAFF_SPACING
                d.ellipse([LEDGER_X - 7, head_y - NOTEHEAD_RY,
                           LEDGER_X + 7, head_y + NOTEHEAD_RY], fill=0)
                d.line([(LEDGER_X + 7, head_y), (LEDGER_X + 7, edge_y)], fill=0, width=2)
    return img


@pytest.fixture
def synthetic_page(tmp_path):
    path = tmp_path / "page.png"
    draw_page().save(path)
    return path


@pytest.fixture
def synthetic_page_with_brackets(tmp_path):
    path = tmp_path / "page_brackets.png"
    draw_page(inter_staff_brackets=True).save(path)
    return path


@pytest.fixture
def synthetic_page_with_stems(tmp_path):
    path = tmp_path / "page_stems.png"
    draw_page(stacked_stems=True).save(path)
    return path


# Two systems that agree on nothing: staff size and how far the notes reach
# outside the staves both differ, as they do between scans and between the
# systems of one page.
MIXED = [  # (top, staff spacing, treble->bass offset, ledger lines out)
    (150, 8, 80, 2),
    (600, 16, 160, 6),
]


def draw_mixed_scale_page(width=1200, height=1000):
    img = Image.new("L", (width, height), color=255)
    d = ImageDraw.Draw(img)
    for top, spacing, gap, ledger in MIXED:
        for staff_top in (top, top + gap):
            for i in range(5):
                y = staff_top + i * spacing
                d.line([(LEFT, y), (RIGHT, y)], fill=0, width=2)
        bottom = top + gap + 4 * spacing
        for k in range(N_MEASURES + 1):
            x = LEFT + k * (RIGHT - LEFT) // N_MEASURES
            d.line([(x, top), (x, bottom)], fill=0, width=3)
        for edge_y, direction in ((top, -1), (bottom, 1)):
            for k in range(1, ledger + 1):
                y = edge_y + direction * k * spacing
                d.line([(LEDGER_X - spacing, y), (LEDGER_X + spacing, y)],
                       fill=0, width=2)
            head_y = edge_y + direction * ledger * spacing
            d.ellipse([LEDGER_X - spacing // 2, head_y - spacing // 3,
                       LEDGER_X + spacing // 2, head_y + spacing // 3], fill=0)
            d.line([(LEDGER_X + spacing // 2, head_y),
                    (LEDGER_X + spacing // 2, edge_y)], fill=0, width=2)
    return img


@pytest.fixture
def synthetic_page_mixed_scale(tmp_path):
    path = tmp_path / "page_mixed.png"
    draw_mixed_scale_page().save(path)
    return path


@pytest.fixture
def synthetic_page_with_ledger_notes(tmp_path):
    path = tmp_path / "page_ledger.png"
    draw_page(ledger_notes=True).save(path)
    return path
