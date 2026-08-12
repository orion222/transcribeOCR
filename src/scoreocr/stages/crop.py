from pathlib import Path

from PIL import Image

from scoreocr.models import PageGeometry, SystemBox
from scoreocr.workspace import Workspace

HORIZONTAL_PAD_SPACES = 0.75  # slack outside each barline, in staff spaces


def system_crop_box(system: SystemBox):
    """Crop box for a whole system, in page coordinates.

    Vertically this is the system's content extent, measured from the ink in
    `stages.geometry`, not its staff lines: ledger lines, high and low
    noteheads, stems and beams all sit outside the staves, and how far outside
    scales with the engraving rather than being a set number of pixels.

    Interpret derives its coordinate translation from this same box, so a note's
    y in the crop stays in step with the staff-line ys handed to the model.
    """
    # +1 on the far edges: left/right and the content bounds are all inclusive
    # pixel indices, and PIL's box is not.
    return (system.left, system.content_top,
            system.right + 1, system.content_bottom + 1)


def measure_crop_box(system: SystemBox, index: int):
    """Crop box for one measure, in page coordinates.

    Vertically this is the whole system's content extent rather than the
    measure's own, so every measure of a system is cropped to the same band and
    a note reads at the same height wherever it falls.

    Horizontally the slack outside the barlines is a fraction of the system's
    staff spacing for the same reason the vertical bounds are: it has to hold an
    accidental or a clef sitting against the barline, and how wide those are
    scales with the engraving.
    """
    pad = max(1, round(system.staff_spacing * HORIZONTAL_PAD_SPACES))
    x0 = max(system.barline_xs[index] - pad, 0)
    x1 = system.barline_xs[index + 1] + pad
    return (x0, system.content_top, x1, system.content_bottom + 1)


def run_crop(ws: Workspace) -> None:
    state = ws.load_state()
    for entry in state.pages:
        geo = PageGeometry.model_validate_json(ws.geometry_path(entry.page).read_text())
        img = Image.open(ws.source_path(entry.page))
        crops = ws.crops_dir(entry.page)
        (crops / "systems").mkdir(exist_ok=True)
        (crops / "measures").mkdir(exist_ok=True)
        for si, system in enumerate(geo.systems, start=1):
            img.crop(system_crop_box(system)).save(
                crops / "systems" / f"s{si:02d}.png")
            for mi, number in enumerate(system.measure_numbers):
                img.crop(measure_crop_box(system, mi)).save(
                    crops / "measures" / f"m{number:03d}.png"
                )
    state.status = "cropped"
    ws.save_state(state)


def crop_paths(ws: Workspace, page: str) -> dict:
    crops = ws.crops_dir(page)
    measures = {
        int(p.stem[1:]): p for p in sorted((crops / "measures").glob("m*.png"))
    }
    return {"systems": sorted((crops / "systems").glob("s*.png")), "measures": measures}
