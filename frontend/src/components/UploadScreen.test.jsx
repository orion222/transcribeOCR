import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "../testUtils.jsx";
import UploadScreen from "./UploadScreen.jsx";

function pngFile(name = "a.png") {
  return new File(["x"], name, { type: "image/png" });
}

const MODELS = {
  provider: "openrouter",
  default: "google/gemini-3.1-pro-preview",
  prices_available: true,
  price_error: null,
  models: [
    { id: "google/gemini-3.1-pro-preview", label: "Gemini 3.1 Pro",
      tier: "Frontier", verified: true,
      input_per_mtok: 2.0, output_per_mtok: 12.0 },
    { id: "qwen/qwen3-vl-235b-a22b-instruct", label: "Qwen3-VL 235B",
      tier: "Budget", verified: false,
      input_per_mtok: 0.21, output_per_mtok: 1.9 },
  ],
};

// jsdom (24.x) has no fetch, so every test in this file stubs it -- including
// the ones that don't care about models, because UploadScreen now fetches on
// mount and an unstubbed call would throw inside the effect.
function stubModels(payload) {
  vi.stubGlobal("fetch", vi.fn(async () => ({
    ok: true, status: 200, text: async () => "", json: async () => payload,
  })));
}

function failModels() {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
}

beforeEach(() => stubModels(MODELS));
afterEach(() => vi.unstubAllGlobals());

describe("UploadScreen", () => {
  it("disables Convert until a valid file is added", () => {
    render(<UploadScreen onConvert={() => {}} />);
    expect(screen.getByRole("button", { name: /convert/i })).toBeDisabled();
  });

  it("coerces numeric metadata, preserves 0, and drops empty fields", async () => {
    const onConvert = vi.fn();
    const { container } = render(<UploadScreen onConvert={onConvert} />);
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Model" })).toBeInTheDocument());

    const fileInput = container.querySelector('input[type="file"]');
    fireEvent.change(fileInput, { target: { files: [pngFile("p1.png")] } });

    fireEvent.click(screen.getByRole("button", { name: /score details/i }));
    fireEvent.change(screen.getByLabelText(/Key/i), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText(/Title/i), { target: { value: "Etude" } });

    fireEvent.click(screen.getByRole("button", { name: /convert/i }));

    expect(onConvert).toHaveBeenCalledTimes(1);
    const arg = onConvert.mock.calls[0][0];
    expect(arg.files).toHaveLength(1);
    expect(arg.selfCheck).toBe(false);
    expect(arg.meta).toEqual({ title: "Etude", key_fifths: 0 });
  });

  it("preselects the server's default model and shows its price", async () => {
    render(<UploadScreen onConvert={() => {}} />);

    const select = await screen.findByRole("textbox", { name: "Model" });
    await waitFor(() =>
      expect(select).toHaveValue("Gemini 3.1 Pro · $2.00 / $12.00"));
    expect(screen.getByText(/per 1M tokens/i)).toBeInTheDocument();
  });

  it("fetches the list once on mount, not when the dropdown opens", async () => {
    render(<UploadScreen onConvert={() => {}} />);
    const select = await screen.findByRole("textbox", { name: "Model" });
    await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));

    fireEvent.click(select);
    fireEvent.click(select);

    expect(global.fetch).toHaveBeenCalledTimes(1);
  });

  it("marks models that have not been run against this pipeline", async () => {
    render(<UploadScreen onConvert={() => {}} />);
    fireEvent.click(await screen.findByRole("textbox", { name: "Model" }));

    expect(await screen.findByText(/Qwen3-VL 235B \(untested\)/)).toBeInTheDocument();
    expect(screen.getByText("Budget")).toBeInTheDocument();
  });

  it("sends the selected model to onConvert", async () => {
    const onConvert = vi.fn();
    const { container } = render(<UploadScreen onConvert={onConvert} />);

    const select = await screen.findByRole("textbox", { name: "Model" });
    fireEvent.change(container.querySelector('input[type="file"]'),
                     { target: { files: [pngFile("p1.png")] } });

    fireEvent.click(select);
    fireEvent.click(await screen.findByText(/Qwen3-VL 235B/));
    fireEvent.click(screen.getByRole("button", { name: /convert/i }));

    await waitFor(() => expect(onConvert).toHaveBeenCalledTimes(1));
    expect(onConvert.mock.calls[0][0].model)
      .toBe("qwen/qwen3-vl-235b-a22b-instruct");
  });

  it("dashes the prices when the catalogue was unreachable", async () => {
    stubModels({
      ...MODELS,
      prices_available: false,
      price_error: "could not reach OpenRouter's model catalogue: offline",
      models: MODELS.models.map((m) => ({
        ...m, input_per_mtok: null, output_per_mtok: null,
      })),
    });
    render(<UploadScreen onConvert={() => {}} />);

    const select = await screen.findByRole("textbox", { name: "Model" });
    await waitFor(() => expect(select).toHaveValue("Gemini 3.1 Pro · —"));
    expect(screen.getByText(
      /could not reach openrouter's model catalogue/i)).toBeInTheDocument();
    expect(screen.getByText(/conversion still works/i)).toBeInTheDocument();
  });

  it("hides the selector when the provider is not OpenRouter", async () => {
    stubModels({ ...MODELS, provider: "anthropic" });
    const onConvert = vi.fn();
    const { container } = render(<UploadScreen onConvert={onConvert} />);

    fireEvent.change(container.querySelector('input[type="file"]'),
                     { target: { files: [pngFile("p1.png")] } });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /convert/i })).toBeEnabled());

    expect(screen.queryByRole("textbox", { name: "Model" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /convert/i }));
    await waitFor(() => expect(onConvert).toHaveBeenCalledTimes(1));
    expect(onConvert.mock.calls[0][0].model).toBeNull();
  });

  it("hides the selector and still converts when the endpoint fails", async () => {
    failModels();
    const onConvert = vi.fn();
    const { container } = render(<UploadScreen onConvert={onConvert} />);

    fireEvent.change(container.querySelector('input[type="file"]'),
                     { target: { files: [pngFile("p1.png")] } });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /convert/i })).toBeEnabled());

    expect(screen.queryByRole("textbox", { name: "Model" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /convert/i }));
    await waitFor(() => expect(onConvert).toHaveBeenCalledTimes(1));
    expect(onConvert.mock.calls[0][0].model).toBeNull();
  });
});
