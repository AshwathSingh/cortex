"use client";

import { useRef, useState, type RefObject } from "react";

import { downloadGraphImage, type GraphImageFormat } from "@/lib/graph-export";

export function GraphExportDialog({
  canvasRef,
}: {
  canvasRef: RefObject<HTMLCanvasElement | null>;
}) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [format, setFormat] = useState<GraphImageFormat>("png");
  const [error, setError] = useState<string | null>(null);
  const [isExporting, setIsExporting] = useState(false);

  async function exportGraph() {
    const canvas = canvasRef.current;
    if (!canvas) {
      setError("The graph canvas is not ready yet. Try again in a moment.");
      return;
    }

    setError(null);
    setIsExporting(true);
    try {
      await downloadGraphImage(canvas, format);
      dialogRef.current?.close();
    } catch (exportError) {
      setError(exportError instanceof Error
        ? exportError.message
        : "The graph could not be exported. Try again.");
    } finally {
      setIsExporting(false);
    }
  }

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setError(null);
          dialogRef.current?.showModal();
        }}
        className="min-h-9 whitespace-nowrap rounded-lg border border-border/45 px-3 text-xs font-medium text-muted transition-colors hover:bg-surface hover:text-foreground"
      >
        Export graph
      </button>
      <dialog
        ref={dialogRef}
        aria-labelledby="graph-export-title"
        onClick={(event) => {
          if (event.target === event.currentTarget) dialogRef.current?.close();
        }}
        className="m-auto w-[min(92vw,28rem)] rounded-2xl border border-border/45 bg-background p-0 text-foreground shadow-[0_28px_90px_rgb(0_0_0/60%)] backdrop:bg-black/70"
      >
        <section className="p-6">
          <h2 id="graph-export-title" className="text-lg font-semibold">Export graph</h2>
          <p className="mt-1 text-sm leading-6 text-muted">
            Download the graph exactly as it appears in the current viewport.
          </p>

          <fieldset className="mt-5 grid gap-2">
            <legend className="mb-2 text-xs font-medium uppercase tracking-wide text-subtle">File format</legend>
            {([
              ["png", "PNG image", "High-resolution raster image"],
              ["svg", "SVG image", "SVG file with the high-resolution graph image embedded"],
            ] as const).map(([value, label, description]) => (
              <label key={value} className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition-colors ${format === value ? "border-accent-bright/45 bg-accent/10" : "border-border/30 hover:bg-surface/45"}`}>
                <input
                  type="radio"
                  name="graph-export-format"
                  value={value}
                  checked={format === value}
                  onChange={() => setFormat(value)}
                  className="mt-1 accent-[var(--cortex-accent)]"
                />
                <span>
                  <span className="block text-sm font-medium">{label}</span>
                  <span className="mt-0.5 block text-xs text-subtle">{description}</span>
                </span>
              </label>
            ))}
          </fieldset>

          {error ? <p role="alert" className="mt-4 text-sm text-rose-300">{error}</p> : null}

          <div className="mt-6 flex justify-end gap-2">
            <button type="button" onClick={() => dialogRef.current?.close()} disabled={isExporting} className="min-h-10 rounded-lg px-3 text-sm text-muted hover:bg-surface disabled:opacity-50">Cancel</button>
            <button type="button" onClick={() => void exportGraph()} disabled={isExporting} className="min-h-10 rounded-lg bg-accent px-4 text-sm font-medium text-white hover:bg-accent-bright disabled:opacity-50">
              {isExporting ? "Preparing…" : `Download ${format.toUpperCase()}`}
            </button>
          </div>
        </section>
      </dialog>
    </>
  );
}
