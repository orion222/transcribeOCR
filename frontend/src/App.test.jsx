import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "./testUtils.jsx";

vi.mock("html-midi-player", () => ({}));
vi.mock("./api.js", () => ({
  // UploadScreen fetches the model catalog on mount. Not stubbing it here
  // would throw inside that effect; returning a non-OpenRouter provider
  // keeps the dropdown hidden, so this test's DOM is unaffected.
  getModels: vi.fn(async () => ({
    provider: "anthropic", default: null, prices_available: false,
    price_error: null, models: [],
  })),
  createBatch: vi.fn(async () => { throw new Error("boom-network"); }),
  uploadPhotos: vi.fn(),
  startBatch: vi.fn(),
  openEvents: vi.fn(),
  retryPhoto: vi.fn(),
  mergeBatch: vi.fn(),
  photoMusicxmlUrl: () => "",
  photoMidiUrl: () => "",
  photoPreviewUrl: () => "",
  mergedMusicxmlUrl: () => "",
  mergedMidiUrl: () => "",
  mergedPreviewUrl: () => "",
}));

import App from "./App.jsx";

describe("App", () => {
  it("shows an error banner when creating/starting a batch fails", async () => {
    const { container } = render(<App />);
    const fileInput = container.querySelector('input[type="file"]');
    fireEvent.change(fileInput, {
      target: { files: [new File(["x"], "p1.png", { type: "image/png" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: /convert/i }));

    await waitFor(() =>
      expect(screen.getByText(/boom-network/i)).toBeInTheDocument()
    );
  });
});
