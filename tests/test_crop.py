import numpy as np
from PIL import Image

from scoreocr.models import PageGeometry
from scoreocr.stages.geometry import run_geometry
from scoreocr.stages.crop import crop_paths, run_crop
from scoreocr.stages.ingest import run_ingest
from scoreocr.workspace import Workspace


def _prepared_ws(tmp_path, synthetic_page):
    ws = Workspace.create(tmp_path / "jobs")
    run_ingest(ws, [synthetic_page])
    run_geometry(ws)
    return ws


def _ink(path):
    return np.array(Image.open(path).convert("L")) < 128


def test_crop_writes_all_measures(tmp_path, synthetic_page):
    ws = _prepared_ws(tmp_path, synthetic_page)
    run_crop(ws)
    paths = crop_paths(ws, "p01")
    assert len(paths["systems"]) == 2
    assert sorted(paths["measures"]) == list(range(1, 9))
    m1 = Image.open(paths["measures"][1])
    assert m1.width > 100 and m1.height > 100


def test_crops_do_not_shear_ledger_notes(tmp_path, synthetic_page_with_ledger_notes):
    """Ink running to the edge of a crop means the note was cut in half.

    A sheared notehead is not a local blemish: the interpreter reads the wrong
    pitch off it, the measure it belongs to is wrong, and the transcription
    carries the error forward from there.
    """
    ws = _prepared_ws(tmp_path, synthetic_page_with_ledger_notes)
    run_crop(ws)
    paths = crop_paths(ws, "p01")
    for path in paths["systems"] + [paths["measures"][2], paths["measures"][6]]:
        ink = _ink(path)
        assert not ink[0].any(), f"{path.name} is cut off at the top"
        assert not ink[-1].any(), f"{path.name} is cut off at the bottom"

    # The horizontal bounds are the outermost inked columns, so the crop has to
    # be one wider than the span between them or it shaves the closing barline.
    geo = PageGeometry.model_validate_json(ws.geometry_path("p01").read_text())
    for path, system in zip(paths["systems"], geo.systems):
        crop = Image.open(path)
        assert crop.width == system.right - system.left + 1
        assert crop.height == system.content_bottom - system.content_top + 1


def test_crop_status(tmp_path, synthetic_page):
    ws = _prepared_ws(tmp_path, synthetic_page)
    run_crop(ws)
    assert ws.load_state().status == "cropped"
