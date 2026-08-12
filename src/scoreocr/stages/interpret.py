"""Read the cropped geometry into measure IR.

The stage runs in two tiers, because output tokens dominate the cost of this
pipeline and most measures are easy:

1. One call per grand-staff *system* on the first-pass interpreter. The system
   image is uploaded once rather than once per measure, one reasoning pass is
   amortised across every measure in it, and the model can see accidentals,
   ties, and beams that cross barlines.
2. Only the measures that come back unusable — durations that don't sum, low
   self-reported confidence, measures the model skipped, or a system whose call
   failed outright — are re-read one at a time on the escalation interpreter
   (`interpreter.escalation`), which is the more capable and higher-effort tier.

A measure that fails both tiers is written as an `mNNN.error.json` sidecar and
the job continues; one bad measure never kills a run.
"""

import json
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from scoreocr.claude.interpreter import Interpreter, MeasureContext, SystemContext
from scoreocr.models import MeasureIR, PageGeometry, ScoreMeta, measure_total
from scoreocr.stages.crop import crop_paths, measure_crop_box, system_crop_box
from scoreocr.workspace import Workspace

# Below this, a measure is re-read on the escalation tier even if its durations
# happen to sum correctly — the model saying it could not read a measure cleanly
# is exactly the signal worth spending a frontier-model call on.
CONFIDENCE_THRESHOLD = 0.75


def _beat_xs(system, index: int, x0: int, beats: int) -> list[int]:
    width = system.barline_xs[index + 1] - system.barline_xs[index]
    return [
        (system.barline_xs[index] - x0) + int(width * b / beats)
        for b in range(beats)
    ]


def _system_contexts(ws: Workspace, page: str, meta: ScoreMeta) -> list[SystemContext]:
    geo = PageGeometry.model_validate_json(ws.geometry_path(page).read_text())
    paths = crop_paths(ws, page)
    contexts = []
    for si, system in enumerate(geo.systems):
        crop = Image.open(paths["systems"][si])
        # Force eager decode: consumed concurrently by ThreadPoolExecutor workers,
        # and PIL's lazy first-decode is not thread-safe.
        crop.load()
        x0, y0, _, _ = system_crop_box(system)
        contexts.append(SystemContext(
            measure_numbers=list(system.measure_numbers),
            crop=crop,
            meta=meta,
            staff_line_ys=[y - y0 for staff in system.staves for y in staff.line_ys],
            barline_xs=[x - x0 for x in system.barline_xs],
        ))
    return contexts


def _page_measure_contexts(ws: Workspace, page: str, wanted: set[int],
                           meta: ScoreMeta) -> dict[int, MeasureContext]:
    geo = PageGeometry.model_validate_json(ws.geometry_path(page).read_text())
    paths = crop_paths(ws, page)
    contexts = {}
    for si, system in enumerate(geo.systems):
        if not wanted.intersection(system.measure_numbers):
            continue
        system_crop = Image.open(paths["systems"][si])
        # Force eager decode: this Image is shared across every MeasureContext in
        # the system and consumed concurrently by ThreadPoolExecutor workers, and
        # PIL's lazy first-decode is not thread-safe.
        system_crop.load()
        line_ys = [y for staff in system.staves for y in staff.line_ys]
        for mi, number in enumerate(system.measure_numbers):
            if number not in wanted:
                continue
            crop = Image.open(paths["measures"][number])
            crop.load()
            x0, y0, _, _ = measure_crop_box(system, mi)
            contexts[number] = MeasureContext(
                number=number, crop=crop, system_crop=system_crop, meta=meta,
                previous=None,
                staff_line_ys=[y - y0 for y in line_ys],
                beat_xs=_beat_xs(system, mi, x0, meta.time_beats),
            )
    missing = wanted - set(contexts)
    if missing:
        raise KeyError(f"measures {sorted(missing)} are not in page {page}'s geometry")
    return contexts


def _measure_contexts(ws: Workspace, numbers, meta: ScoreMeta) -> dict[int, MeasureContext]:
    """Build per-measure contexts for `numbers` only.

    Escalation touches a minority of measures, so crops are opened on demand
    rather than for the whole job up front — and the geometry for a page is
    parsed once however many of its measures are wanted.
    """
    by_page: dict[str, set[int]] = {}
    for number in numbers:
        by_page.setdefault(ws.page_for_measure(number), set()).add(number)
    contexts = {}
    for page, wanted in by_page.items():
        contexts.update(_page_measure_contexts(ws, page, wanted, meta))
    return contexts


def _duration_feedback(ir: MeasureIR, meta: ScoreMeta) -> str | None:
    expected = measure_total(meta)
    problems = []
    for voice, events in ir.voices.items():
        total = sum(e.duration for e in events if not e.grace)
        if events and total != expected:
            problems.append(f"voice '{voice}' sums to {total}, expected {expected}")
    return "; ".join(problems) if problems else None


def _rejection(ir: MeasureIR, meta: ScoreMeta, threshold: float) -> str | None:
    """Why this measure needs a closer look, or None if it looks sound."""
    if msg := _duration_feedback(ir, meta):
        return (f"Duration check failed: {msg}. "
                "Re-examine rhythm, dots, and rests.")
    if ir.confidence < threshold:
        return (f"The system-level read reported low confidence "
                f"({ir.confidence:.2f}) on this measure. Re-read it closely.")
    return None


def _align(irs: list[MeasureIR], numbers: list[int]) -> tuple[dict[int, MeasureIR], list[int]]:
    """Map a system's returned measures onto absolute measure numbers.

    The prompt asks for one entry per measure in left-to-right order, so when the
    count matches, position is the contract and is trusted over the model's own
    `number` field. When it does not, fall back to whatever numbering the model
    reported and treat anything unaccounted for as missing — those measures get
    escalated rather than silently dropped.
    """
    if len(irs) == len(numbers):
        aligned = {}
        for ir, number in zip(irs, numbers):
            ir.number = number
            aligned[number] = ir
        return aligned, []
    expected = set(numbers)
    aligned = {ir.number: ir for ir in irs if ir.number in expected}
    return aligned, [n for n in numbers if n not in aligned]


def _write_ir(ws: Workspace, number: int, ir: MeasureIR) -> None:
    ws.measure_ir_path(number).write_text(ir.model_dump_json(indent=2))
    # Drop a sidecar left by an earlier failed attempt at this measure, so the
    # job directory does not claim both a result and a failure for it.
    stale = ws.measure_ir_path(number).with_suffix(".error.json")
    stale.unlink(missing_ok=True)


def _write_error(ws: Workspace, number: int, error: str) -> None:
    path = ws.measure_ir_path(number).with_suffix(".error.json")
    path.write_text(json.dumps({"measure": number, "error": error}))


def _load_prior(ws: Workspace, number: int) -> MeasureIR | None:
    path = ws.measure_ir_path(number)
    if path.exists():
        return MeasureIR.model_validate_json(path.read_text())
    return None


def _read_score_meta(ws: Workspace, interpreter: Interpreter, state) -> ScoreMeta:
    if ws.score_meta_path.exists():
        return ScoreMeta.model_validate_json(ws.score_meta_path.read_text())
    first_page = state.pages[0].page
    meta, usage = interpreter.read_score_meta(Image.open(ws.source_path(first_page)))
    state.input_tokens += usage["input_tokens"]
    state.output_tokens += usage["output_tokens"]
    ws.score_meta_path.write_text(meta.model_dump_json(indent=2))
    return meta


def _interpret_measures(ws: Workspace, interpreter: Interpreter, meta: ScoreMeta,
                        numbers: list[int], feedback: dict[int, str], state, *,
                        max_workers: int, on_measure=None) -> None:
    """Read `numbers` one measure at a time, writing each result or its error."""
    if not numbers:
        return
    contexts = _measure_contexts(ws, numbers, meta)

    def work(number: int):
        ctx = contexts[number]
        ctx.prior_attempt = _load_prior(ws, number)
        ctx.feedback = feedback.get(number)
        try:
            ir, usage = interpreter.interpret_measure(ctx)
            return number, ir, usage, None
        except Exception as exc:  # one bad measure never kills the job
            return number, None, {"input_tokens": 0, "output_tokens": 0}, str(exc)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for number, ir, usage, error in pool.map(work, numbers):
            state.input_tokens += usage["input_tokens"]
            state.output_tokens += usage["output_tokens"]
            if error is not None:
                _write_error(ws, number, error)
            else:
                _write_ir(ws, number, ir)
            if on_measure is not None:
                on_measure()


def run_interpret(
    ws: Workspace,
    interpreter: Interpreter,
    *,
    only_measures: set[int] | None = None,
    feedback: dict[int, str] | None = None,
    max_workers: int = 4,
    on_progress=None,
    confidence_threshold: float = CONFIDENCE_THRESHOLD,
) -> None:
    state = ws.load_state()
    feedback = dict(feedback or {})
    escalation = interpreter.escalation or interpreter

    meta = _read_score_meta(ws, escalation, state)

    if only_measures:
        # Targeted re-interpretation (self-check, or a manual retry): read the
        # named measures individually on the strong tier — they are already known
        # to be problematic, so there is nothing to gain from a cheap first pass.
        targets = sorted(only_measures)
        done = 0

        def tick():
            nonlocal done
            done += 1
            if on_progress is not None:
                on_progress(done, len(targets))

        _interpret_measures(ws, escalation, meta, targets, feedback, state,
                            max_workers=max_workers, on_measure=tick)
        state.status = "interpreted"
        ws.save_state(state)
        return

    contexts: list[SystemContext] = []
    for entry in state.pages:
        contexts.extend(_system_contexts(ws, entry.page, meta))
    total = sum(len(ctx.measure_numbers) for ctx in contexts)
    done = 0

    def read_system(ctx: SystemContext):
        try:
            system_ir, usage = interpreter.interpret_system(ctx)
            return ctx, system_ir, usage, None
        except Exception as exc:  # escalate every measure in it, one at a time
            return ctx, None, {"input_tokens": 0, "output_tokens": 0}, str(exc)

    escalate: dict[int, str] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for ctx, system_ir, usage, error in pool.map(read_system, contexts):
            state.input_tokens += usage["input_tokens"]
            state.output_tokens += usage["output_tokens"]
            numbers = ctx.measure_numbers
            if error is not None:
                for number in numbers:
                    escalate[number] = (
                        f"The system-level read of measures {numbers[0]}-{numbers[-1]} "
                        f"failed ({error}). Transcribe this measure on its own."
                    )
            else:
                aligned, missing = _align(system_ir.measures, numbers)
                for number, ir in aligned.items():
                    _write_ir(ws, number, ir)
                    if reason := _rejection(ir, meta, confidence_threshold):
                        escalate[number] = reason
                for number in missing:
                    escalate[number] = (
                        "The system-level read did not return this measure. "
                        "Transcribe it on its own."
                    )
            done += len(numbers)
            if on_progress is not None:
                on_progress(min(done, total), total)

    feedback.update(escalate)
    _interpret_measures(ws, escalation, meta, sorted(escalate), feedback, state,
                        max_workers=max_workers)

    state.status = "interpreted"
    ws.save_state(state)
