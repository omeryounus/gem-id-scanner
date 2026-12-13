const MAX = 1600;

async function decode(file) {
  // Ask for EXIF orientation explicitly; older engines reject the option, and
  // current ones apply EXIF orientation by default.
  try {
    return await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    // fall through
  }
  try {
    return await createImageBitmap(file);
  } catch {
    // fall through
  }
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.decoding = "async";
    img.src = url;
    await img.decode();
    return img;
  } finally {
    URL.revokeObjectURL(url);
  }
}

/**
 * Re-encode every photo through a canvas before it leaves the browser.
 *
 * A canvas carries pixels only, so EXIF (GPS position, camera serial, time)
 * is dropped for both the Gemini call and any backend upload. Orientation is
 * applied while decoding, so the pixels stay upright. Large photos are scaled
 * to at most 1600 px on the long side.
 */
export async function prepareImage(file) {
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
    throw new Error("Use a JPEG, PNG or WEBP photo");
  }
  let source;
  try {
    source = await decode(file);
  } catch {
    throw new Error("This photo could not be read. Try another JPEG or PNG.");
  }
  const width = source.naturalWidth || source.width;
  const height = source.naturalHeight || source.height;
  if (!width || !height) throw new Error("This photo could not be read. Try another JPEG or PNG.");
  const scale = Math.min(1, MAX / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const ctx = canvas.getContext("2d");
  // JPEG has no alpha, so paint transparent PNG/WEBP areas white, not black.
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
  source.close?.();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.88));
  // Never fall back to the original file: it would still carry its EXIF.
  if (!blob) throw new Error("This photo could not be prepared for upload. Try another photo.");
  return new File([blob], "specimen.jpg", { type: "image/jpeg" });
}
