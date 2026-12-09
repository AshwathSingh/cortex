import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GraphExportDialog } from "@/components/graph/graph-export-dialog";

beforeEach(() => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true,
    value() { this.setAttribute("open", ""); },
  });
  Object.defineProperty(HTMLDialogElement.prototype, "close", {
    configurable: true,
    value() { this.removeAttribute("open"); },
  });
});

afterEach(() => vi.restoreAllMocks());

describe("GraphExportDialog", () => {
  it("downloads the selected SVG viewport and offers an accessible modal", async () => {
    const canvas = document.createElement("canvas");
    Object.defineProperty(canvas, "clientWidth", { configurable: true, value: 800 });
    Object.defineProperty(canvas, "clientHeight", { configurable: true, value: 500 });
    vi.spyOn(canvas, "toDataURL").mockReturnValue("data:image/png;base64,QUJD");
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:graph");
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const canvasRef = { current: canvas };

    render(<GraphExportDialog canvasRef={canvasRef} />);
    fireEvent.click(screen.getByRole("button", { name: "Export graph" }));
    expect(screen.getByRole("dialog", { name: "Export graph" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /SVG image/ }));
    fireEvent.click(screen.getByRole("button", { name: "Download SVG" }));

    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledWith(
      expect.objectContaining({ type: "image/svg+xml;charset=utf-8" }),
    ));
    expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledOnce();
  });

  it("shows an informative error when the canvas export fails", async () => {
    const canvas = document.createElement("canvas");
    vi.spyOn(canvas, "toDataURL").mockImplementation(() => {
      throw new DOMException("Tainted canvas", "SecurityError");
    });

    render(<GraphExportDialog canvasRef={{ current: canvas }} />);
    fireEvent.click(screen.getByRole("button", { name: "Export graph" }));
    fireEvent.click(screen.getByRole("radio", { name: /SVG image/ }));
    fireEvent.click(screen.getByRole("button", { name: "Download SVG" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The graph could not be serialized for export. Try PNG instead.",
    );
  });
});
