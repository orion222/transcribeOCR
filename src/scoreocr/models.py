from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DIVISIONS = 24  # divisions per quarter note, fixed for the whole score


class Pitch(BaseModel):
    step: Literal["A", "B", "C", "D", "E", "F", "G"]
    alter: int = Field(0, ge=-2, le=2)
    octave: int = Field(ge=0, le=9)


class TupletInfo(BaseModel):
    actual: int
    normal: int
    position: Literal["start", "middle", "stop"]


class Event(BaseModel):
    kind: Literal["note", "chord", "rest"]
    duration: int = Field(ge=0)  # 0 only for grace notes
    note_type: str
    pitches: list[Pitch] = []
    dots: int = Field(0, ge=0, le=2)
    grace: bool = False
    slash: bool = False
    stem: Literal["up", "down"] | None = None
    beam: Literal["begin", "continue", "end"] | None = None
    tie: Literal["start", "stop", "both"] | None = None
    tuplet: TupletInfo | None = None


class Direction(BaseModel):
    kind: Literal["dynamic", "tempo", "harmony", "text"]
    value: str
    beat: float = 1.0
    staff: Literal["treble", "bass"] | None = None


class MeasureIR(BaseModel):
    number: int
    voices: dict[str, list[Event]]  # keys: "treble", "bass"
    directions: list[Direction] = []
    confidence: float = Field(ge=0.0, le=1.0)
    notes: str = ""


class SystemIR(BaseModel):
    """Every measure of one grand-staff system, read in a single model call.

    Batching a system into one call is both cheaper and more accurate than one
    call per measure: the system image is uploaded once instead of once per
    measure, one reasoning pass is amortised across all of them, and the model
    can see accidentals, ties, and beams that cross barlines — which a measure
    crop cannot show it.

    `measures` is expected in left-to-right order, one entry per measure the
    prompt named; `scoreocr.stages.interpret` maps them onto absolute measure
    numbers rather than trusting each `MeasureIR.number`.
    """
    measures: list[MeasureIR]


class ScoreMeta(BaseModel):
    # `title` is renamed to `score_title` on the wire. Google's schema validator
    # reads a property named `title` as the enclosing schema's own title
    # annotation, drops it from `properties`, then rejects the schema for
    # requiring a property it can no longer see. The alias only affects the
    # provider-facing JSON: `meta.title` in Python and `"title"` on disk are
    # unchanged, because model_json_schema() is by_alias while model_dump_json()
    # is not, and populate_by_name keeps ScoreMeta(title=...) working.
    model_config = ConfigDict(populate_by_name=True)

    title: str = Field("", alias="score_title")
    key_fifths: int = Field(0, ge=-7, le=7)
    time_beats: int = 4
    time_beat_type: int = 4
    tempo_bpm: float | None = None
    first_measure_number: int = 1


def measure_total(meta: ScoreMeta) -> int:
    """Expected duration sum per voice per measure, in divisions."""
    return DIVISIONS * meta.time_beats * 4 // meta.time_beat_type


class StaffBox(BaseModel):
    line_ys: list[int]  # exactly 5, top to bottom

    @property
    def top(self) -> int:
        return self.line_ys[0]

    @property
    def bottom(self) -> int:
        return self.line_ys[-1]


class SystemBox(BaseModel):
    top: int                    # outermost staff lines: treble top, bass bottom
    bottom: int
    left: int
    right: int
    content_top: int            # ink extent, out past ledger lines and beams
    content_bottom: int
    staff_spacing: float        # measured px between adjacent staff lines

    staves: list[StaffBox]      # [treble, bass]
    barline_xs: list[int]       # includes left and right edges
    measure_numbers: list[int]  # absolute; len == len(barline_xs) - 1


class PageGeometry(BaseModel):
    page: str  # "p01"
    width: int
    height: int
    systems: list[SystemBox]


class PageEntry(BaseModel):
    page: str            # "p01"
    source_name: str     # original filename
    measure_start: int = 0
    measure_end: int = 0  # inclusive; 0 = not yet assigned


class JobState(BaseModel):
    job_id: str
    status: str = "created"
    self_check: bool = False
    pages: list[PageEntry] = []
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None
