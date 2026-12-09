export type GraphImageFormat = "png" | "svg";

function pngBlob(canvas: HTMLCanvasElement): Promise<Blob> {
  if (typeof canvas.toBlob === "function") {
    return new Promise((resolve, reject) => {
      canvas.toBlob((blob) => {
        if (blob) resolve(blob);
        else reject(new Error("The browser could not render this graph as an image."));
      }, "image/png");
    });
  }

  try {
    const dataUrl = canvas.toDataURL("image/png");
    const encoded = dataUrl.split(",", 2)[1];
    if (!encoded) throw new Error("The graph image was empty.");
    const bytes = Uint8Array.from(atob(encoded), (character) => character.charCodeAt(0));
    return Promise.resolve(new Blob([bytes], { type: "image/png" }));
  } catch {
    return Promise.reject(new Error("The browser could not render this graph as an image."));
  }
}

export async function createGraphImageBlob(
  canvas: HTMLCanvasElement,
  format: GraphImageFormat,
): Promise<Blob> {
  if (format === "png") return pngBlob(canvas);

  try {
    const image = canvas.toDataURL("image/png");
    const width = canvas.clientWidth || canvas.width;
    const height = canvas.clientHeight || canvas.height;
    if (!image || width <= 0 || height <= 0) throw new Error("The graph image was empty.");
    const svg = [
      '<svg xmlns="http://www.w3.org/2000/svg"',
      ` width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`,
      `<image href="${image}" width="${width}" height="${height}" />`,
      "</svg>",
    ].join("");
    return new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
  } catch {
    throw new Error("The graph could not be serialized for export. Try PNG instead.");
  }
}

export async function downloadGraphImage(
  canvas: HTMLCanvasElement,
  format: GraphImageFormat,
): Promise<void> {
  const blob = await createGraphImageBlob(canvas, format);
  let objectUrl: string;
  try {
    objectUrl = URL.createObjectURL(blob);
  } catch {
    throw new Error("Your browser could not prepare the graph download.");
  }

  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = `cortex-graph.${format}`;
  anchor.hidden = true;
  document.body.append(anchor);
  try {
    anchor.click();
  } catch {
    URL.revokeObjectURL(objectUrl);
    anchor.remove();
    throw new Error("Your browser could not start the graph download.");
  }
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 0);
}
