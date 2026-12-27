"""Build a private, offline visual audit of filled notehead predictions."""

import argparse
import json
from pathlib import Path
from statistics import median

import numpy as np
from PIL import Image

from scoreocr.notehead_network import predict, train
from scoreocr.pitch_probe import probe
from scoreocr.recognition_benchmark import match_centers
from scoreocr.stages.geometry import GeometryConfidenceError, detect_page_geometry
from scoreocr.stages.ingest import _iter_page_images
from scoreocr.workspace import Workspace


def differences(left, right, spacing):
    """Greedy one-to-one proximity matching, retaining pitch disagreements."""
    seen_left, seen_right = set(), set()
    result = []
    for i, j in match_centers(left, right, 0.4 * spacing):
        seen_left.add(i)
        seen_right.add(j)
        if left[i][2] != right[j][2]:
            result.append([*left[i][:2], left[i][2] + "/" + right[j][2]])
    for heads, seen, prefix in [(left, seen_left, "O"), (right, seen_right, "C")]:
        result.extend(
            [x, y, f"{prefix} {pitch}"]
            for k, (x, y, pitch) in enumerate(heads)
            if k not in seen
        )
    return result


def observe(ws, key, image, model):
    source = ws.source_path(key)
    gray = image.convert("L")
    gray.save(source)
    mask = source.with_name("mask.png")
    Image.fromarray(predict(np.asarray(gray), model)).save(mask)
    page = {
        "id": key,
        "image": source.relative_to(ws.root).as_posix(),
        "mask": mask.relative_to(ws.root).as_posix(),
        "width": gray.width,
        "height": gray.height,
    }
    try:
        geometry = detect_page_geometry(source, key)
    except GeometryConfidenceError as exc:
        return {**page, "error": str(exc)}
    ws.geometry_path(key).write_text(geometry.model_dump_json())
    page["spacing"] = median(s.staff_spacing for s in geometry.systems)
    for name, path in [("opencv", None), ("combined", mask)]:
        report = probe(source.parent, "treble", "bass", path)
        page[name] = [[*head.center, head.pitch] for head in report.heads]
    page["differences"] = differences(page["opencv"], page["combined"], page["spacing"])
    return page


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.output.exists() or not all(p.is_file() for p in args.inputs):
        parser.error("Supply existing input files and a new report directory")
    args.output.mkdir(parents=True)
    ws = Workspace(args.output)
    model = train()
    pages = []
    for number, path in enumerate(args.inputs, 1):
        for index, (_, image) in enumerate(_iter_page_images(path), 1):
            key = f"score-{number:02d}-page-{index:03d}"
            pages.append(observe(ws, key, image, model))
            print(key, pages[-1].get("error", "ready"), flush=True)
    if not pages:
        parser.error("No pages found")
    data = json.dumps(pages)
    (ws.root / "observations.json").write_text(data)
    template = Path(__file__).with_name("score_audit.html").read_text()
    (ws.root / "index.html").write_text(
        template.replace("/*PAGES*/", data.replace("<", "\\u003c"))
    )


if __name__ == "__main__":
    main()
