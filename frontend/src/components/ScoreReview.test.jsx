import { afterEach, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "../testUtils.jsx";
import ScoreReview from "./ScoreReview.jsx";

afterEach(() => vi.unstubAllGlobals());

it("edits only the selected chord pitch, supports undo and exports a copy", async () => {
  const xml = '<score-partwise><part><measure number="3">' +
    '<note><pitch><step>C</step><octave>4</octave></pitch><staff>1</staff></note>' +
    '<note><chord/><pitch><step>E</step><octave>4</octave></pitch><staff>1</staff></note>' +
    '<note><pitch><step>G</step><octave>3</octave></pitch><tie type="start"/><staff>2</staff></note>' +
    '</measure></part></score-partwise>';
  vi.stubGlobal("fetch", vi.fn(async () => ({ok:true, text:async () => xml})));
  render(<ScoreReview batchId="b" photoId="p" />);
  fireEvent.click(screen.getByText("Review score"));
  fireEvent.click(await screen.findByText("E4"));
  expect(screen.getByText("G3").closest("button")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Step"), {target:{value:"F"}});
  fireEvent.click(screen.getByText("Undo"));
  expect(screen.getByText("E4")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Redo"));
  fireEvent.change(screen.getByLabelText("Accidental"), {target:{value:"-1"}});
  fireEvent.change(screen.getByLabelText("Octave"), {target:{value:"5"}});
  expect(screen.getByText("F♭5")).toBeInTheDocument();
  const href = screen.getByText("Download corrected MusicXML").getAttribute("href");
  const doc = new DOMParser().parseFromString(decodeURIComponent(href.split(",")[1]), "application/xml");
  expect([...doc.querySelectorAll("step")].map(n => n.textContent)).toEqual(["C","F","G"]);
  expect(doc.querySelector("chord")).toBeTruthy();
  expect(doc.querySelector("alter").textContent).toBe("-1");
  expect(doc.querySelector("alter + octave").textContent).toBe("5");
});
