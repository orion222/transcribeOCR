# Recognition development log

Each step answers a different question. Keep detector observations separate from human labels and from saved MusicXML.

## 1. Correct a transcription · [PR #14](https://github.com/orion222/transcribeOCR/pull/14)

A wrong pitch can pass every rhythmic check. Review score puts the original measure crop next to selectable notes and chord members. Changing the pitch edits a browser copy of the assembled XML. Undo, redo and download let a reviewer correct an isolated mistake without running inference again.

Check that export changes only the selected pitch and keeps its chord marker. Ties remain locked. Preview, MIDI, saved jobs and merges still use the original.

## 2. Find candidate pixels locally · [PR #15](https://github.com/orion222/transcribeOCR/pull/15)

Blur can hide thin strokes. A small network learns from generated ellipse patches with distractor lines, then emits a same-size grayscale mask. The mask preserves coordinates for comparison with the source. Training runs locally on each invocation.

Check mask dimensions and foreground response. The training shapes target filled heads at roughly 10–12 pixel staff spacing. Mask intensity is an experimental score. It does not identify a pitch or establish accuracy on larger scans.

## 3. Map heads to the staff · [PR #16](https://github.com/orion222/transcribeOCR/pull/16)

An independent check needs a position for each suggestion. The probe filters connected components by shape and staff spacing, associates them with measures and maps vertical offsets to diatonic steps. It accepts source ink or the neural mask.

Check both inputs on the same fixture. A supplied clef enables letters and octaves. Accidentals, clef changes, distant ledger lines and rhythm require separate interpretation.

## 4. Compare methods fairly · [PR #17](https://github.com/orion222/transcribeOCR/pull/17)

A successful run can still miss most notes. Run all methods against the same source and labels, pair centers once within 0.4 staff spaces, and pool hits, extras and misses. A rejected page contributes misses. Compare detection F1 across all methods and pitch recall only where pitches exist.

Repeat with clean geometry to isolate upstream failure. The original synthetic baseline lost every moderate and severe page to geometry. Supplying clean staff positions restored the pitch probes. That finding motivated the next change.

## 5. Recover rejected geometry · [PR #18](https://github.com/orion222/transcribeOCR/pull/18)

Global thresholding can erase narrow staff lines. Only after rejection, smooth along strokes and compare with nearby paper. Require regular five-line groups and barlines. Reject isolated rules and suppress tiny gaps at the opening brace.

On 50 synthetic pages per quality at seed 900, geometry failures dropped from 50 to zero for both moderate and severe inputs. Clean and mild detection F1 stayed unchanged. These checks cover blur, noise and compression. A plausible but wrong first pass can still slip through.

## 6. Inspect real pages · [PR #19](https://github.com/orion222/transcribeOCR/pull/19)

Synthetic ellipses cannot tell us which marks on a real score become false positives. The [local audit workflow](../README.md#review-real-scans) preserves source images, masks, geometry and observations in a fresh report directory. It never sends a page to a provider. A failed page remains visible with a reason.

Compare the original with each detector. Disagreements show unmatched centers and pitch conflicts using the benchmark distance threshold. Inspect the full page as well. Both methods can make the same mistake. Review mode starts with combined suggestions to reduce typing. Remove extra marks, add missing heads and replace incorrect labels. To move a center, remove it and add it at the correct location.

Only mark a page reviewed after checking all filled heads against the source. Export the reviewed subset, keep the JSON beside the report and run the manifest benchmark. Independently label a held-out set before using these numbers for deployment decisions. Reviewing prefilled suggestions can bias the result toward the combined method.

Keep reports and manifests private. Commit only code, synthetic fixtures and reproducible evaluation instructions. Document future changes here with the failure observed, the intervention, the comparison and remaining limits.

## 7. Recover notes beyond the staff · [PR #20](https://github.com/orion222/transcribeOCR/pull/20)

The original probe rejected centers more than half a space beyond either edge.
That discarded even clearly printed notes before checking the scan. Search
through six ledger lines and the space immediately beyond. Use the midpoint
between neighboring staves for ownership, with padding for shape detection.
For each required ledger level, check the original grayscale image for a
near-continuous horizontal stroke about 1.6 staff spaces wide. A mask predicts
the head only. Its pixels cannot supply evidence for a supporting line.

Run `python -m pytest tests/test_pitch_probe.py` to exercise upper and lower
extensions, octave changes, inter-staff ownership, missing lines, the maximum
range and mask alignment. For a paired comparison run the same benchmark
manifest on the parent and current revision. Pool counts across pages and
check false positives as well as recovered notes. Synthetic clean fixtures
alone cannot measure ledger recovery because their targets are on the staff.

This affects local diagnostics and review overlays. The transcription pipeline
still relies on its interpreter. Dense chords, cross-staff notation, clef
changes and faint or interrupted ledger strokes remain limitations.

The first wider window changed Otsu’s threshold for the whole staff and lost
previously visible heads in blurred fixtures. Two passes keep the old threshold
in its original range. The seed 42 synthetic benchmark then reproduced the
baseline OpenCV F1 at all four degradation levels.

## 8. Separate touching chord heads · [PR #21](https://github.com/orion222/transcribeOCR/pull/21)

A stack of touching notes can survive staff-line cleanup as one connected
shape. The single-head size filter then rejects the whole stack. The local
probe now keeps the single-head path and examines oversized components
separately, whether the ink came from the scan or a neural mask.

1. Measure the distance from each ink pixel to the nearest paper pixel.
   Smooth the distance map at one tenth of a staff space to suppress duplicate
   peaks from a single tilted head.
2. Find two to six distinct thick centers. Assign pixels to the nearest
   center so vertically stacked thirds and staggered seconds can both split.
3. Require every region to have plausible head dimensions and ink coverage.
   Check each surviving center against its staff, measure and ledger lines.
   No reference labels enter detection.

Run `python -m pytest tests/test_chord_separation.py` for multiple spacings,
two- and four-head stacks, staggered seconds, isolated notes, solid blocks
and staff-to-ledger transitions. For a paired benchmark use the same manifest
on both revisions. Match source coordinates one-to-one and check lost targets,
extra detections and pitch recall alongside F1. Test fresh engravings before
generalizing beyond the development set.

The output is a set of individual noteheads. Inferring shared onset, voice
and duration still belongs to interpretation. The probe does not edit MusicXML.

## 9. Follow clef changes · [PR #22](https://github.com/orion222/transcribeOCR/pull/22)

A correctly positioned head can get the wrong octave and letter when a
hand switches registers. Run both pitch paths with automatic clefs so they
share the same visual evidence. Match full and reduced signs against the
source at staff scale, suppress duplicate peaks and resolve the latest
sign to the left of each center independently on each staff.

Inspect the probe's one-based system numbers and clef correlations against
the page. An undetected return sign can propagate a mistake into the next
system. Compare fixed and automatic labels on the same reviewed manifest,
checking matched pitch accuracy, pitch recall and unchanged detection counts.
Use unseen pages for independent validation. This affects diagnostic labels
only. Accidentals and MusicXML interpretation remain separate.
