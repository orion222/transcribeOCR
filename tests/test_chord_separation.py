import cv2
import numpy as np
import pytest

from scoreocr.pitch_probe import _components, probe
from scoreocr.stages.geometry import detect_page_geometry


@pytest.mark.parametrize("spacing", [12, 20, 24])
@pytest.mark.parametrize(
    "offsets",
    [
        [(0, 0), (0, 1)],
        [(0, 0), (0, 1), (0, 2), (0, 3)],
        [(0, 0), (1.15, -0.5)],
    ],
)
def test_split_touching_heads(spacing, offsets):
    mask = np.zeros((spacing * 8, spacing * 8), np.uint8)
    centers = [(round((3 + x) * spacing), round((3 + y) * spacing)) for x, y in offsets]
    for center in centers:
        cv2.ellipse(
            mask,
            center,
            (round(0.66 * spacing), round(0.49 * spacing)),
            -20,
            0,
            360,
            255,
            -1,
        )
    assert cv2.connectedComponents(mask)[0] == 2
    parts = list(_components(mask, spacing, True))
    assert len(parts) == len(centers)
    for x, y in centers:
        assert any(np.hypot(cx - x, cy - y) < 0.2 * spacing for (cx, cy), _, _ in parts)


def test_solid_blocks_do_not_become_chords():
    mask = np.zeros((120, 200), np.uint8)
    mask[10:90, 20:45] = 255
    mask[50:70, 80:170] = 255
    assert not list(_components(mask, 20, True))


def test_split_across_staff_and_ledger_windows(tmp_path, synthetic_page):
    path = tmp_path / "source.png"
    im = cv2.imread(str(synthetic_page), 0)
    cv2.line(im, (186, 188), (214, 188), 0, 2)
    for y in (188, 200):
        cv2.ellipse(im, (200, y), (8, 6), -20, 0, 360, 0, -1)
    cv2.imwrite(str(path), im)
    geo = detect_page_geometry(path, "p01")
    (tmp_path / "geometry.json").write_text(geo.model_dump_json())
    assert sorted(h.pitch for h in probe(tmp_path, "treble", "bass").heads) == [
        "A5",
        "F5",
    ]


def test_single_tilted_head_and_stem_are_not_split():
    image = np.full((120, 120), 255, np.uint8)
    cv2.ellipse(image, (50, 65), (16, 12), -20, 0, 360, 0, -1)
    cv2.line(image, (64, 65), (64, 10), 0, 2)
    (head,) = _components(image, 24, False)
    assert head[0] == pytest.approx((50, 65), abs=1)


def test_ledger_member_requires_a_supporting_stroke(tmp_path, synthetic_page):
    path = tmp_path / "source.png"
    image = cv2.imread(str(synthetic_page), 0)
    cv2.imwrite(str(path), image)
    mask = np.zeros_like(image)
    for y in (188, 200):
        cv2.ellipse(mask, (200, y), (8, 6), -20, 0, 360, 255, -1)
    cv2.imwrite(str(tmp_path / "mask.png"), mask)
    geo = detect_page_geometry(path, "p01")
    (tmp_path / "geometry.json").write_text(geo.model_dump_json())
    (head,) = probe(tmp_path, "treble", "bass", tmp_path / "mask.png").heads
    assert head.pitch == "F5"
