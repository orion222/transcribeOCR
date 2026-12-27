import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { expect, it, vi } from "vitest";

it("exports only explicitly reviewed pages and invalidates approval on edits", () => {
  const template = readFileSync("../src/scoreocr/score_audit.html", "utf8");
  const sample = { id: "sample", width: 500, height: 500, spacing: 12, image: "source.png",
    opencv: [], combined: [[100, 100, "B4"]], differences: [[100, 100, "C B4"]] };
  const html = template.replace("/*PAGES*/", JSON.stringify([sample, {...sample, id: "other"}]));
  const { window } = new JSDOM(html, {runScripts: "dangerously"});
  const get = id => window.document.getElementById(id);
  expect(get("save").disabled).toBe(true);
  get("layer").value = "draft";
  get("layer").onchange();
  window.DOMPoint = class { matrixTransform() { return {x:150,y:110}; } };
  get("score").getScreenCTM = () => ({inverse: () => ({})});
  window.prompt = vi.fn().mockReturnValueOnce("D4").mockReturnValueOnce("E4");
  const click = target => target.dispatchEvent(new window.MouseEvent("click", { bubbles:true }));
  click(get("score").querySelector("circle"));
  get("done").click();
  click(get("score"));
  expect(get("save").disabled).toBe(true);
  get("undo").click();
  get("done").click();
  let records;
  window.Blob = class { constructor([json]) { records = JSON.parse(json); } };
  window.URL.createObjectURL = () => "blob:test";
  window.HTMLAnchorElement.prototype.click = vi.fn();
  get("save").click();
  expect(records).toEqual([{id:"sample", image:"source.png", quality:"original", spacing:12, heads:[[100,100,"D4"]]}]);
  window.close();
});
