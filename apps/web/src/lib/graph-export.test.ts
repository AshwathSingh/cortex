import { afterEach, describe, expect, it, vi } from "vitest";

import { createGraphImageBlob, downloadGraphImage } from "@/lib/graph-export";

function canvas() {
  const element = document.createElement("canvas");
  Object.defineProperty(element, "clientWidth", { configurable: true, value: 640 });
  Object.defineProperty(element, "clientHeight", { configurable: true, value: 360 });
  Object.defineProperty(element, "width", { configurable: true, value: 1280 });
  Object.defineProperty(element, "height", { configurable: true, value: 720 });
  return element;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("graph image export", () => {
  it("creates a PNG blob from the high-resolution canvas backing store", async () => {
    const element = canvas();
    const image = new Blob(["pixels"], { type: "image/png" });
    const toBlob = vi.fn((callback: BlobCallback) => callback(image));
    Object.defineProperty(element, "toBlob", { configurable: true, value: toBlob });

    const blob = await createGraphImageBlob(element, "png");

    expect(blob).toBe(image);
    expect(toBlob).toHaveBeenCalledWith(expect.any(Function), "image/png");
  });

  it("wraps the exact current viewport image in a valid SVG document", async () => {
    const element = canvas();
    vi.spyOn(element, "toDataURL").mockReturnValue("data:image/png;base64,QUJD");

    const blob = await createGraphImageBlob(element, "svg");
    const serialized = await blob.text();

    expect(blob.type).toBe("image/svg+xml;charset=utf-8");
    expect(serialized).toContain('width="640" height="360" viewBox="0 0 640 360"');
    expect(serialized).toContain('href="data:image/png;base64,QUJD"');
    expect(serialized).toContain('<image');
  });

  it("starts a format-named browser download and revokes its object URL", async () => {
    vi.useFakeTimers();
    const element = canvas();
    Object.defineProperty(element, "toBlob", {
      configurable: true,
      value: (callback: BlobCallback) => callback(new Blob(["pixels"], { type: "image/png" })),
    });
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:graph-export");
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const remove = vi.spyOn(HTMLAnchorElement.prototype, "remove");
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    await downloadGraphImage(element, "png");

    expect(click).toHaveBeenCalledOnce();
    expect(remove).toHaveBeenCalledOnce();
    expect(document.querySelector('a[download="cortex-graph.png"]')).toBeNull();
    vi.runAllTimers();
    expect(revoke).toHaveBeenCalledWith("blob:graph-export");
  });

  it("reports when the canvas cannot be serialized", async () => {
    const element = canvas();
    vi.spyOn(element, "toDataURL").mockImplementation(() => {
      throw new DOMException("Tainted canvas", "SecurityError");
    });

    await expect(createGraphImageBlob(element, "svg")).rejects.toThrow(
      "The graph could not be serialized for export. Try PNG instead.",
    );
  });
});
