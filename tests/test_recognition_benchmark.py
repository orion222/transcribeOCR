import json

import numpy as np
import pytest

from scoreocr import recognition_benchmark as bench


def test_matches_are_one_to_one_and_pitch_errors_count():
    truth = [(10, 10, "B4"), (50, 20, "D3")]
    found = [(10, 10, "B4"), (11, 10, "B4"), (50, 20, "E3")]
    result = bench.counts(truth, found, 4)
    assert result == {"tp": 2, "fp": 1, "fn": 0, "correct": 1}
    assert bench.counts(truth, [], 4)["fn"] == 2


def test_variants_reproduce_and_preserve_coordinates():
    image, truth = bench.fixture(7)
    assert len(truth) > 0
    for level in bench.LEVELS:
        first = bench.degrade(image, level, 3)
        assert first.shape == image.shape
        assert np.array_equal(first, bench.degrade(image, level, 3))
        assert np.array_equal(first, image) == (level == "clean")


def test_detection_failure_is_counted(tmp_path):
    image = np.full((300, 600), 255, np.uint8)
    rows = bench.evaluate(
        image,
        [(30, 30, "B4")],
        12,
        tmp_path,
        lambda _: np.zeros_like(image),
        lambda *args: pytest.fail(),
    )
    assert [row["fn"] for row in rows] == [1, 1, 1]
    assert sum(row["geometry_failed"] for row in rows) == 2


def test_end_to_end(tmp_path):
    pytest.importorskip("scoreocr.notehead_network")
    pytest.importorskip("scoreocr.pitch_probe")
    dest = tmp_path / "results.json"
    bench.main(["--pages", "1", "--output", str(dest)])
    report = json.loads(dest.read_text())
    assert len(report["summary"]) == 3 * len(bench.LEVELS)
    for row in report["summary"]:
        assert 0 <= row["f1"] <= 1
        assert (row["pitch_recall"] is None) == (row["method"] == "neural")
        if row["quality"] == "clean":
            assert row["tp"] > 0


def test_summary_pools_counts_including_missed_pages():
    rows = [
        {
            "quality": "phone",
            "method": "combined",
            "geometry_failed": failed,
            "ms": 2,
            "tp": tp,
            "fp": 0,
            "fn": fn,
            "correct": tp,
        }
        for failed, tp, fn in [(False, 3, 0), (True, 0, 1)]
    ]
    (row,) = bench.summarize(rows)
    assert row["recall"] == row["pitch_recall"] == 0.75
    assert row["geometry_failures"] == 1


def test_manifest_preserves_scan_and_rejects_bad_labels(tmp_path):
    from argparse import Namespace

    image, heads = bench.fixture(1)
    bench.cv2.imwrite(str(tmp_path / "page.png"), image)
    manifest = tmp_path / "scans.json"
    scan = {
        "id": "x",
        "image": "page.png",
        "spacing": 12,
        "heads": heads,
        "quality": "phone",
    }
    manifest.write_text(json.dumps([scan]))
    args = Namespace(manifest=manifest)
    (case,) = bench.cases(args)
    assert np.array_equal(case[2], image)
    scan["heads"] = [[-1, 10, "B4"]]
    manifest.write_text(json.dumps([scan]))
    with pytest.raises(ValueError, match="coordinates"):
        list(bench.cases(args))


def test_clean_reference_bypasses_failed_scan_geometry(tmp_path):
    image, truth = bench.fixture(2)
    path = tmp_path / "original.png"
    bench.cv2.imwrite(str(path), image)
    reference = bench.detect_page_geometry(path, "001")
    blank = np.full_like(image, 255)
    from types import SimpleNamespace

    rows = bench.evaluate(
        blank,
        truth,
        12,
        tmp_path,
        lambda _: np.zeros_like(image),
        lambda *args: SimpleNamespace(heads=[]),
        reference,
    )
    assert not any(row["geometry_failed"] for row in rows)
    assert all(row["fn"] == len(truth) for row in rows)
