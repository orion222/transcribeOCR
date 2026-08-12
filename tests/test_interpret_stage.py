from scoreocr.claude.interpreter import Interpreter
from scoreocr.models import Event, MeasureIR, Pitch, ScoreMeta, SystemIR
from scoreocr.stages.assemble import run_assemble
from scoreocr.stages.crop import run_crop
from scoreocr.stages.geometry import run_geometry
from scoreocr.stages.ingest import run_ingest
from scoreocr.stages.interpret import run_interpret
from scoreocr.stages.validate import validate_musicxml
from scoreocr.workspace import Workspace


def _good_ir(number, confidence=0.9):
    return MeasureIR(number=number, confidence=confidence, voices={
        "treble": [Event(kind="note", duration=96, note_type="whole",
                         pitches=[Pitch(step="C", octave=5)])],
        "bass": [Event(kind="rest", duration=96, note_type="whole")]})


def _bad_ir(number):  # duration short by an eighth
    ir = _good_ir(number)
    ir.voices["treble"][0].duration = 84
    return ir


class StubInterpreter(Interpreter):
    """Bypasses the API: returns scripted IRs, records what each tier was asked.

    `system_factory` answers the batched first pass (one call per system);
    `measure_factory` answers the escalation tier. The escalation tier is a
    second StubInterpreter sharing both recorders, so a test can assert which
    tier saw which measure.
    """

    def __init__(self, measure_factory, system_factory=None, *, escalate=True):
        # type(self) so a subclass's overrides reach the escalation tier too.
        escalation = (
            type(self)(measure_factory, system_factory, escalate=False)
            if escalate else None
        )
        super().__init__(client=None, escalation=escalation)
        self.measure_factory = measure_factory
        self.system_factory = system_factory
        self.feedback_seen = {}
        self.systems_read = []
        if escalation is not None:
            # Share the recorders so assertions can read either tier's activity.
            escalation.feedback_seen = self.feedback_seen
            escalation.systems_read = self.systems_read

    def read_score_meta(self, page_image):
        return ScoreMeta(), {"input_tokens": 10, "output_tokens": 5}

    def interpret_measure(self, ctx):
        if ctx.feedback:
            self.feedback_seen[ctx.number] = ctx.feedback
        return self.measure_factory(ctx), {"input_tokens": 100, "output_tokens": 50}

    def interpret_system(self, ctx):
        self.systems_read.append(list(ctx.measure_numbers))
        if self.system_factory is not None:
            system = self.system_factory(ctx)
        else:
            system = SystemIR(measures=[_good_ir(n) for n in ctx.measure_numbers])
        return system, {"input_tokens": 200, "output_tokens": 100}


def _ws(tmp_path, synthetic_page):
    ws = Workspace.create(tmp_path / "jobs")
    run_ingest(ws, [synthetic_page])
    run_geometry(ws)
    run_crop(ws)
    return ws


def test_interpret_writes_all_measures(tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)
    stub = StubInterpreter(lambda ctx: _good_ir(ctx.number))
    run_interpret(ws, stub)
    state = ws.load_state()
    assert state.status == "interpreted"
    assert state.input_tokens > 0
    for n in range(1, 9):
        assert ws.measure_ir_path(n).exists()
    assert ws.score_meta_path.exists()


def test_first_pass_is_one_call_per_system(tmp_path, synthetic_page):
    """The synthetic page is 2 systems of 4 measures: 2 calls, not 8."""
    ws = _ws(tmp_path, synthetic_page)
    stub = StubInterpreter(lambda ctx: _good_ir(ctx.number))
    run_interpret(ws, stub)
    assert stub.systems_read == [[1, 2, 3, 4], [5, 6, 7, 8]]
    assert stub.feedback_seen == {}  # nothing needed escalating


def test_duration_mismatch_escalates_that_measure(tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)

    def systems(ctx):
        return SystemIR(measures=[
            _bad_ir(n) if n == 3 else _good_ir(n) for n in ctx.measure_numbers
        ])

    stub = StubInterpreter(lambda ctx: _good_ir(ctx.number), systems)
    run_interpret(ws, stub)

    assert set(stub.feedback_seen) == {3}
    assert "84" in stub.feedback_seen[3]  # mismatch reported in feedback
    # The escalated read replaced the rejected one on disk.
    ir = MeasureIR.model_validate_json(ws.measure_ir_path(3).read_text())
    assert sum(e.duration for e in ir.voices["treble"]) == 96


def test_low_confidence_escalates_that_measure(tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)

    def systems(ctx):
        return SystemIR(measures=[
            _good_ir(n, confidence=0.2 if n == 6 else 0.9)
            for n in ctx.measure_numbers
        ])

    stub = StubInterpreter(lambda ctx: _good_ir(ctx.number), systems)
    run_interpret(ws, stub)

    assert set(stub.feedback_seen) == {6}
    assert "0.20" in stub.feedback_seen[6]


def test_confident_measures_are_not_escalated(tmp_path, synthetic_page):
    """A clean first pass must not spend a second call on any measure."""
    ws = _ws(tmp_path, synthetic_page)

    def boom(ctx):
        raise AssertionError(f"measure {ctx.number} should not have escalated")

    stub = StubInterpreter(boom)
    run_interpret(ws, stub)
    assert ws.load_state().status == "interpreted"


def test_measure_skipped_by_the_system_read_is_escalated(tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)

    def systems(ctx):
        # Drop measure 2 entirely; the count no longer matches, so alignment
        # falls back to the numbers the model reported.
        return SystemIR(measures=[
            _good_ir(n) for n in ctx.measure_numbers if n != 2
        ])

    stub = StubInterpreter(lambda ctx: _good_ir(ctx.number), systems)
    run_interpret(ws, stub)

    assert set(stub.feedback_seen) == {2}
    assert "did not return this measure" in stub.feedback_seen[2]
    for n in range(1, 9):
        assert ws.measure_ir_path(n).exists()


def test_system_read_failure_escalates_the_whole_system(tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)

    def systems(ctx):
        if 1 in ctx.measure_numbers:
            raise RuntimeError("simulated system-level failure")
        return SystemIR(measures=[_good_ir(n) for n in ctx.measure_numbers])

    stub = StubInterpreter(lambda ctx: _good_ir(ctx.number), systems)
    run_interpret(ws, stub)

    assert set(stub.feedback_seen) == {1, 2, 3, 4}
    assert "simulated system-level failure" in stub.feedback_seen[1]
    for n in range(1, 9):
        assert ws.measure_ir_path(n).exists()
    assert ws.load_state().status == "interpreted"


def test_system_read_uses_the_first_pass_tier_and_escalation_the_strong_one(
        tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)
    seen_models = []

    class Recorder(StubInterpreter):
        def interpret_measure(self, ctx):
            seen_models.append(("measure", self.model))
            return super().interpret_measure(ctx)

        def interpret_system(self, ctx):
            seen_models.append(("system", self.model))
            return super().interpret_system(ctx)

    def systems(ctx):
        return SystemIR(measures=[
            _bad_ir(n) if n == 1 else _good_ir(n) for n in ctx.measure_numbers
        ])

    stub = Recorder(lambda ctx: _good_ir(ctx.number), systems)
    stub.model = "fast-model"
    stub.escalation.model = "strong-model"
    run_interpret(ws, stub)

    assert ("system", "fast-model") in seen_models
    assert ("measure", "strong-model") in seen_models
    assert ("measure", "fast-model") not in seen_models


def test_only_measures_reads_them_individually_on_the_strong_tier(
        tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)
    stub = StubInterpreter(lambda ctx: _good_ir(ctx.number))
    run_interpret(ws, stub)

    stub2 = StubInterpreter(lambda ctx: _good_ir(ctx.number))
    run_interpret(ws, stub2, only_measures={5},
                  feedback={5: "beat 3 should be an Eb"})
    assert stub2.feedback_seen == {5: "beat 3 should be an Eb"}
    assert stub2.systems_read == []  # no batched pass for a targeted re-read


def test_measure_failure_writes_error_and_job_continues(tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)

    def systems(ctx):
        return SystemIR(measures=[
            _bad_ir(n) if n == 3 else _good_ir(n) for n in ctx.measure_numbers
        ])

    def measures(ctx):
        if ctx.number == 3:
            raise RuntimeError("simulated interpreter failure")
        return _good_ir(ctx.number)

    stub = StubInterpreter(measures, systems)
    run_interpret(ws, stub)

    state = ws.load_state()
    assert state.status == "interpreted"  # the job did not die on one bad measure

    err_path = ws.measure_ir_path(3).with_suffix(".error.json")
    assert err_path.exists()
    for n in [1, 2, 4, 5, 6, 7, 8]:
        assert ws.measure_ir_path(n).exists()

    # assemble must not choke on the error sidecar file, which used to collide
    # with the "m*.json" IR glob
    run_assemble(ws)
    assert ws.load_state().status == "assembled"

    meta = ScoreMeta.model_validate_json(ws.score_meta_path.read_text())
    issues = validate_musicxml(
        (ws.output_dir / "score.musicxml").read_bytes(), meta, list(range(1, 9)),
    )
    assert issues  # the rejected measure 3 is still on disk and still short


def test_successful_escalation_clears_a_stale_error_sidecar(tmp_path, synthetic_page):
    ws = _ws(tmp_path, synthetic_page)
    sidecar = ws.measure_ir_path(3).with_suffix(".error.json")
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text('{"measure": 3, "error": "from an earlier run"}')

    run_interpret(ws, StubInterpreter(lambda ctx: _good_ir(ctx.number)))

    assert ws.measure_ir_path(3).exists()
    assert not sidecar.exists()
