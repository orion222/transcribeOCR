"""Paired offline evaluation of filled notehead recognition."""

import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import cv2
import numpy as np
from pydantic import BaseModel, Field

from scoreocr.stages.geometry import GeometryConfidenceError, detect_page_geometry

LEVELS = {
    "clean": (0, 0, 100),
    "mild": (0.8, 8, 65),
    "moderate": (1.25, 14, 45),
    "severe": (1.8, 22, 30),
}


class Scan(BaseModel):
    id: str = Field(min_length=1)
    image: Path
    quality: str = Field(min_length=1)
    spacing: float = Field(gt=0, allow_inf_nan=False)
    heads: list[tuple[float, float, str]]


def fixture(seed):
    rng = np.random.default_rng(seed)
    image = np.full((320, 960), 255, np.uint8)
    truth = []
    # Explicit bottom-to-top labels keep the oracle independent of pitch_probe.
    for top, labels in [
        (60, "E4 F4 G4 A4 B4 C5 D5 E5 F5"),
        (204, "G2 A2 B2 C3 D3 E3 F3 G3 A3"),
    ]:
        for y in range(top, top + 49, 12):
            cv2.line(image, (40, y), (920, y), 0)
        for x in range(80, 920, 55):
            step = int(rng.integers(9))
            y = top + 48 - step * 6
            cv2.ellipse(image, (x, y), (7, 5), -15, 0, 360, 0, -1)
            cv2.line(image, (x + 6, y), (x + 6, y - 32), 0)
            truth.append((x, y, labels.split()[step]))
    for x in range(40, 921, 220):
        cv2.line(image, (x, 60), (x, 252), 0, 2)
    return image, truth


def degrade(image, level, seed):
    sigma, noise, quality = LEVELS[level]
    if not sigma:
        return image.copy()
    blur = cv2.GaussianBlur(image, (0, 0), sigma)
    noisy = blur + np.random.default_rng(seed).normal(0, noise, image.shape)
    _, data = cv2.imencode(
        ".jpg", noisy.clip(0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, quality]
    )
    return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)


def match_centers(truth, found, radius):
    """Yield nearest available pairs, independent of pitch labels."""
    pairs = []
    for i, (x, y, _) in enumerate(truth):
        for j, (cx, cy, _) in enumerate(found):
            distance = math.hypot(x - cx, y - cy)
            if distance <= radius:
                pairs.append((distance, i, j))
    matched, used = set(), set()
    for _, i, j in sorted(pairs):
        if i in matched or j in used:
            continue
        matched.add(i)
        used.add(j)
        yield i, j


def counts(truth, found, radius):
    matches = list(match_centers(truth, found, radius))
    correct = sum(truth[i][2] == found[j][2] for i, j in matches)
    return {
        "tp": len(matches),
        "fp": len(found) - len(matches),
        "fn": len(truth) - len(matches),
        "correct": correct,
    }


def evaluate(image, truth, spacing, directory, predict, probe, reference=None):
    source = directory / "source.png"
    mask_path = directory / "mask.png"
    if not cv2.imwrite(str(source), image):
        raise OSError(source)
    start = perf_counter()
    mask = predict(image)
    inference = perf_counter() - start
    _, _, _, centers = cv2.connectedComponentsWithStats((mask > 127).astype(np.uint8))
    neural = [(x, y, None) for x, y in centers[1:]]
    neural_time = perf_counter() - start
    start = perf_counter()
    try:
        geometry = (
            reference if reference is not None else detect_page_geometry(source, "001")
        )
    except GeometryConfidenceError:
        geometry = None
    if geometry is not None:
        (directory / "geometry.json").write_text(geometry.model_dump_json())
    geometry_time = perf_counter() - start

    rows = []
    for method in ("opencv", "neural", "combined"):
        failed = geometry is None and method != "neural"
        if method == "neural":
            found, elapsed = neural, neural_time
        else:
            start = perf_counter()
            combined = method == "combined"
            found = []
            if not failed:
                if combined and not cv2.imwrite(str(mask_path), mask):
                    raise OSError(mask_path)
                report = probe(
                    directory, "treble", "bass", mask_path if combined else None
                )
                found = [(*head.center, head.pitch) for head in report.heads]
            elapsed = geometry_time + perf_counter() - start
            if combined and not failed:
                elapsed += inference
        rows.append(
            dict(
                method=method,
                geometry_failed=failed,
                ms=elapsed * 1000,
                **counts(truth, found, spacing * 0.4),
            )
        )
    return rows


def summarize(rows):
    groups = {}
    for row in rows:
        groups.setdefault((row["quality"], row["method"]), []).append(row)
    for (quality, method), group in groups.items():
        totals = {k: sum(r[k] for r in group) for k in ("tp", "fp", "fn", "correct")}
        tp, fp, fn = totals["tp"], totals["fp"], totals["fn"]
        yield dict(
            quality=quality,
            method=method,
            pages=len(group),
            **totals,
            precision=tp / max(1, tp + fp),
            recall=tp / max(1, tp + fn),
            f1=2 * tp / max(1, 2 * tp + fp + fn),
            pitch_recall=None
            if method == "neural"
            else totals["correct"] / max(1, tp + fn),
            geometry_failures=sum(r["geometry_failed"] for r in group),
            mean_ms=sum(r["ms"] for r in group) / len(group),
        )


def cases(args):
    if args.manifest:
        scans = [Scan.model_validate(s) for s in json.loads(args.manifest.read_text())]
        if not scans or len({s.id for s in scans}) != len(scans):
            raise ValueError("Provide at least one scan and unique IDs")
        for scan in scans:
            image = cv2.imread(
                str(args.manifest.parent / scan.image), cv2.IMREAD_GRAYSCALE
            )
            if image is None or any(
                not (0 <= x < image.shape[1] and 0 <= y < image.shape[0])
                for x, y, _ in scan.heads
            ):
                raise ValueError(
                    f"Unreadable image or invalid coordinates for {scan.id}"
                )
            yield scan.id, scan.quality, image, scan.heads, scan.spacing
    else:
        for i in range(args.pages):
            image, truth = fixture(args.seed + i)
            for level in LEVELS:
                yield str(i), level, degrade(image, level, args.seed + i), truth, 12


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--pages", type=int, default=10)
    inputs.add_argument("--manifest", type=Path)
    parser.add_argument(
        "--clean-geometry",
        action="store_true",
        help="Use the undegraded synthetic page for geometry only",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.manifest and args.clean_geometry:
        parser.error("--clean-geometry requires synthetic pages")
    if args.pages < 1 or args.seed < 0 or args.output.exists():
        parser.error("Use positive pages, a nonnegative seed and a new output path")
    try:
        from scoreocr.notehead_network import predict, train
        from scoreocr.pitch_probe import probe
    except ImportError as exc:
        parser.error(f"Requires recognition prototypes #15 and #16 ({exc})")
    start = perf_counter()
    model = train()
    training_ms = (perf_counter() - start) * 1000
    rows = []
    with TemporaryDirectory() as directory:
        for page, quality, image, truth, spacing in cases(args):
            reference = None
            if args.clean_geometry:
                clean_path = Path(directory) / "clean.png"
                if not cv2.imwrite(str(clean_path), fixture(args.seed + int(page))[0]):
                    raise OSError(clean_path)
                reference = detect_page_geometry(clean_path, "001")
            scores = evaluate(
                image,
                truth,
                spacing,
                Path(directory),
                lambda x: predict(x, model),
                probe,
                reference,
            )
            rows.extend(dict(page=page, quality=quality, **score) for score in scores)
    summary = list(summarize(rows))
    with args.output.open("x") as stream:
        json.dump(
            {
                "seed": args.seed,
                "clean_geometry": args.clean_geometry,
                "manifest": str(args.manifest) if args.manifest else None,
                "training_ms": training_ms,
                "summary": summary,
                "rows": rows,
            },
            stream,
            indent=2,
        )
    print("Quality      Method       Prec    Rec     F1  PitchRec  Fail  Mean ms")
    for row in summary:
        pitch = "-" if row["pitch_recall"] is None else f"{row['pitch_recall']:.3f}"
        print(
            "{quality:12} {method:10} {precision:6.3f} {recall:6.3f} {f1:6.3f}"
            " {pitch:>9} {geometry_failures:5} {mean_ms:8.2f}".format(
                pitch=pitch, **row
            )
        )


if __name__ == "__main__":
    main()
