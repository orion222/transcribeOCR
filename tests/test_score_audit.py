import json

import cv2
import numpy as np
import pytest

from scoreocr.recognition_benchmark import fixture
from scoreocr.score_audit import main


def test_audit_preserves_source_and_includes_failed_pages(tmp_path):
    source = tmp_path / "private-name.png"
    blank = tmp_path / "blank.png"
    image, _ = fixture(1)
    cv2.imwrite(str(source), image)
    cv2.imwrite(str(blank), np.full_like(image, 255))
    output = tmp_path / "audit"
    args = [str(source), str(blank), "--output", str(output)]
    main(args)
    pages = json.loads((output / "observations.json").read_text())
    assert len(pages) == 2
    assert pages[1]["error"]
    assert pages[0]["opencv"] and pages[0]["combined"]
    assert pages[0]["spacing"] == 12
    assert np.array_equal(cv2.imread(str(output / pages[0]["image"]), 0), image)
    html = (output / "index.html").read_text()
    assert "private-name" not in html
    assert "reviewed.json" in html
    with pytest.raises(SystemExit):
        main(args)


def test_disagreements_keep_duplicates_and_pitch_conflicts():
    from scoreocr.score_audit import differences

    assert differences(
        [[1, 2, "C4"], [2, 2, "C4"]], [[1, 2, "D4"], [30, 2, "B4"]], 12
    ) == [[1, 2, "C4/D4"], [2, 2, "O C4"], [30, 2, "C B4"]]
