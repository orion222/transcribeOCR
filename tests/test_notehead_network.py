import numpy as np
import pytest
from PIL import Image, ImageDraw

from scoreocr.notehead_network import main


def test_offline_mask_is_aligned_and_rejects_lines(tmp_path):
    page = Image.new("RGB", (110, 70), "white")
    draw = ImageDraw.Draw(page)
    for y in range(10, 60, 11):
        draw.line((0, y, 109, y), fill="black")
    draw.line((72, 5, 72, 32), fill="black")
    draw.ellipse((60, 27, 72, 37), fill="black")
    source = tmp_path / "page.png"
    output = tmp_path / "mask.png"
    page.save(source)
    main([str(source), str(output)])
    with Image.open(output) as mask:
        assert mask.mode == "L" and mask.size == page.size
        pixels = np.asarray(mask)
        assert pixels[32, 66] > 200
        assert pixels[32, 12] < 50
        assert pixels[21, 72] < 50
        assert pixels[65, 80] < 50


def test_does_not_overwrite_page(tmp_path):
    source = tmp_path / "page.png"
    Image.new("L", (10, 10), "white").save(source)
    original = source.read_bytes()
    with pytest.raises(FileExistsError):
        main([str(source), str(source)])
    assert source.read_bytes() == original
