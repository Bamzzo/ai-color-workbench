export interface ImageStats {
  mean_luma: number;
  dynamic_range: number;
  highlight_clip_pct: number;
  shadow_clip_pct: number;
  mean_saturation: number;
  rgb_ratio: [number, number, number];
}

export interface AiImageContext {
  imageStats: ImageStats | null;
  imageDataUrl: string | null;
}

const SAMPLE_SIZE = 64;
const MAX_THUMBNAIL_EDGE = 256;
const MAX_DATA_URL_CHARS = 30 * 1024;

export function sampleImageContext(
  source: HTMLImageElement | HTMLVideoElement,
  includeThumbnail = true,
): AiImageContext | null {
  const video = source instanceof HTMLVideoElement;
  const width = video ? source.videoWidth : source.naturalWidth;
  const height = video ? source.videoHeight : source.naturalHeight;
  if (!width || !height || (video ? source.readyState < 2 : !source.complete)) return null;

  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;
  canvas.width = canvas.height = SAMPLE_SIZE;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(source, 0, 0, SAMPLE_SIZE, SAMPLE_SIZE);
  const imageStats = summarizePixels(ctx.getImageData(0, 0, SAMPLE_SIZE, SAMPLE_SIZE).data);
  if (!includeThumbnail) return { imageStats, imageDataUrl: null };

  // Keep JPEG quality fixed; reduce only dimensions if the encoded URL exceeds the cap.
  const longest = Math.max(width, height);
  for (let edge = Math.min(MAX_THUMBNAIL_EDGE, longest); edge >= 1; edge = Math.floor(edge * 0.8)) {
    canvas.width = Math.max(1, Math.round(width * edge / longest));
    canvas.height = Math.max(1, Math.round(height * edge / longest));
    ctx.fillStyle = "#171719";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
    const url = canvas.toDataURL("image/jpeg", 0.78);
    if (url.startsWith("data:image/jpeg;base64,") && url.length <= MAX_DATA_URL_CHARS) {
      return { imageStats, imageDataUrl: url };
    }
  }
  return { imageStats, imageDataUrl: null };
}

function summarizePixels(pixels: Uint8ClampedArray): ImageStats | null {
  const bins = new Uint32Array(256);
  let samples = 0;
  let luma = 0;
  let saturation = 0;
  let red = 0;
  let green = 0;
  let blue = 0;
  for (let i = 0; i < pixels.length; i += 4) {
    if (pixels[i + 3] < 8) continue;
    const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2];
    const y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    const hi = Math.max(r, g, b);
    const lo = Math.min(r, g, b);
    bins[Math.round(y)]++;
    luma += y;
    saturation += hi === 0 ? 0 : (hi - lo) / hi;
    red += r;
    green += g;
    blue += b;
    samples++;
  }
  if (!samples) return null;
  const percentile = (q: number): number => {
    const rank = Math.ceil(q * samples);
    let count = 0;
    for (let i = 0; i < bins.length; i++) {
      count += bins[i];
      if (count >= rank) return i;
    }
    return 255;
  };
  return {
    mean_luma: luma / (samples * 255),
    dynamic_range: (percentile(0.95) - percentile(0.05)) / 255,
    highlight_clip_pct: (bins[253] + bins[254] + bins[255]) * 100 / samples,
    shadow_clip_pct: (bins[0] + bins[1] + bins[2]) * 100 / samples,
    mean_saturation: saturation / samples,
    rgb_ratio: [red / (samples * 255), green / (samples * 255), blue / (samples * 255)],
  };
}
