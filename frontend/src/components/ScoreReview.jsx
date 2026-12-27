import { useEffect, useMemo, useState } from "react";
import { Anchor, Button, Group, NativeSelect, Stack, Text } from "@mantine/core";
import { measureCropUrl, photoMusicxmlUrl } from "../api.js";

const marks = ["𝄫", "♭", "", "♯", "𝄪"];

function readScore(xml) {
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  const measures = [...doc.querySelectorAll("score-partwise > part > measure")];
  if (!measures.length || doc.querySelector("parsererror")) throw Error("Invalid score");
  // Indices stay stable because this editor never inserts or removes events.
  let id = 0;
  return {
    doc,
    measures: measures.map(m => ({
      number: m.getAttribute("number"),
      notes: [...m.querySelectorAll("note > pitch")].map(p => ({
        id: id++,
        staff: p.parentElement.querySelector("staff")?.textContent || "1",
        tied: !!p.parentElement.querySelector("tie, tied"),
        chord: !!p.parentElement.querySelector("chord"),
        step: p.querySelector("step").textContent,
        alter: p.querySelector("alter")?.textContent || "0",
        octave: p.querySelector("octave").textContent,
      })),
    })),
  };
}

function exportCopy(doc, changes) {
  const copy = doc.cloneNode(true);
  const pitches = copy.querySelectorAll("note > pitch");
  for (const note of Object.values(changes)) {
    const pitch = pitches[note.id];
    pitch.querySelector("step").textContent = note.step;
    const octave = pitch.querySelector("octave");
    octave.textContent = note.octave;
    pitch.querySelector("alter")?.remove();
    if (Number(note.alter)) {
      const alter = copy.createElement("alter");
      alter.textContent = note.alter;
      pitch.insertBefore(alter, octave);
    }
    pitch.parentElement.querySelector("accidental")?.remove();
  }
  return "data:application/vnd.recordare.musicxml+xml;charset=utf-8," +
    encodeURIComponent(new XMLSerializer().serializeToString(copy));
}

function Editor({ score, batchId, photoId }) {
  const [index, setIndex] = useState(0);
  const [selected, select] = useState(null);
  const [history, setHistory] = useState([{}]);
  const [cursor, move] = useState(0);
  const changes = history[cursor];
  const measure = score.measures[index];
  const current = n => changes[n.id] || n;
  const note = measure.notes.map(current).find(n => n.id === selected);
  const dirty = Object.keys(changes).length > 0;
  const href = useMemo(() => dirty ? exportCopy(score.doc, changes) : null,
    [score, changes, dirty]);

  useEffect(() => {
    if (!dirty) return;
    function warn(event) { event.preventDefault(); event.returnValue = true; }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function edit(field, value) {
    const next = { ...changes, [selected]: { ...note, [field]: value } };
    const original = measure.notes.find(n => n.id === selected);
    if (["step", "alter", "octave"].every(k => original[k] === next[selected][k]))
      delete next[selected];
    setHistory([...history.slice(0, cursor + 1), next]);
    move(cursor + 1);
  }

  return <Stack gap="sm">
    <Text size="sm">Download a separate copy before leaving. The original preview, playback and merged score stay unchanged.</Text>
    <NativeSelect label="Measure" value={index}
      onChange={e => { setIndex(Number(e.target.value)); select(null); }}
      data={score.measures.map((m, i) => ({ value: String(i), label: String(m.number) }))} />
    <img src={measureCropUrl(batchId, photoId, measure.number)}
      alt={`Original measure ${measure.number}`} style={{ maxWidth:"100%", maxHeight:300, objectFit:"contain" }} />
    {["1", "2"].map(staff => {
      const notes = measure.notes.filter(n => n.staff === staff).map(current);
      return <Group key={staff} gap="xs">
        <Text size="sm" fw={600}>{staff === "1" ? "Treble" : "Bass"}</Text>
        {!notes.length && <Text size="sm">No pitched notes</Text>}
        {notes.map(n => <Button key={n.id} size="compact-sm" disabled={n.tied}
          aria-pressed={selected === n.id} variant={selected === n.id ? "filled" : "light"}
          leftSection={n.chord ? "+" : null} onClick={() => select(n.id)}>
          {n.step}{marks[Number(n.alter)+2]}{n.octave}
        </Button>)}
      </Group>;
    })}
    <Text size="xs" c="dimmed">+ indicates another note in a chord. Tied notes are read-only.</Text>
    {note && <Group>
      <NativeSelect label="Step" data={[..."CDEFGAB"]} value={note.step}
        onChange={e => edit("step", e.target.value)} />
      <NativeSelect label="Accidental" value={note.alter}
        data={["Double flat","Flat","Natural","Sharp","Double sharp"].map((label,i) => ({label,value:String(i-2)}))}
        onChange={e => edit("alter", e.target.value)} />
      <NativeSelect label="Octave" data={[..."0123456789"]} value={note.octave}
        onChange={e => edit("octave", e.target.value)} />
    </Group>}
    <Group>
      <Button size="xs" variant="default" disabled={!cursor} onClick={() => move(cursor-1)}>Undo</Button>
      <Button size="xs" variant="default" disabled={cursor === history.length-1} onClick={() => move(cursor+1)}>Redo</Button>
      {dirty && <Anchor download="corrected.musicxml" href={href}>Download corrected MusicXML</Anchor>}
    </Group>
  </Stack>;
}

export default function ScoreReview({ batchId, photoId }) {
  const [score, setScore] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  async function load() {
    setLoading(true);
    setError(false);
    try {
      const response = await fetch(photoMusicxmlUrl(batchId, photoId));
      if (!response.ok) throw Error("Unavailable");
      setScore(readScore(await response.text()));
    } catch {
      setError(true);
    } finally {
      setLoading(false);
    }
  }
  if (score) return <Editor score={score} batchId={batchId} photoId={photoId} />;
  return <Group>
    <Button variant="light" loading={loading} onClick={load}>Review score</Button>
    {error && <Text role="alert">Could not open the score. Try again.</Text>}
  </Group>;
}
