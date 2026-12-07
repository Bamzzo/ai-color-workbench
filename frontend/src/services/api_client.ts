import type { ColorParams } from "../core/params";
import type { AiImageContext } from "../core/image_context";
import type { PostFx } from "../core/state_store";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(
  /\/$/,
  "",
) ?? "";

export interface ApiEnvelope<T> {
  code: number;
  message: string;
  data: T;
}

export class ApiError extends Error {
  code: number;
  constructor(code: number, message: string) {
    super(message);
    this.code = code;
  }
}

async function request<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const url = `${API_BASE}${path}`;
  const response = await fetch(url, init);
  const body = (await response.json()) as ApiEnvelope<T>;
  if (body.code !== 0) {
    throw new ApiError(body.code, body.message);
  }
  return body.data;
}

export interface PresetItem {
  key: string;
  label: string;
  params: ColorParams;
}

export interface LutBakeResult {
  lut_id: string;
  size: number;
  domain_min: [number, number, number];
  domain_max: [number, number, number];
  data_b64: string;
}

export interface MediaUploadResult {
  media_id: string;
  kind: "image" | "video";
  width: number;
  height: number;
  content_url: string;
  duration_s?: number;
  fps?: number;
}

export interface HistogramData {
  r: number[];
  g: number[];
  b: number[];
  luma: number[];
  clip_low: number;
  clip_high: number;
}

export interface AiProposal {
  params: ColorParams;
  summary: string;
  source: string;
  provider: string;
  model: string;
  image_context?: "vision" | "stats";
  post_fx?: PostFx;
}

export interface ShaderParameter {
  index: 0 | 1 | 2 | 3;
  label: string;
  min: number;
  max: number;
  default: number;
  value: number;
}

export interface ShaderProposal {
  name: string;
  description: string;
  glsl_code: string;
  params: ShaderParameter[];
  uses_time: boolean;
  source: "online" | "offline_preset" | "manual";
  provider: string;
  model?: string;
  image_context?: "vision" | "stats";
  fallback_reason?: string;
  validation_repairs?: number;
}

export type ShaderResult = ShaderProposal | {
  source: "error";
  error_code: string;
  fallback_reason: string;
};

export interface ShaderStatus {
  model: string | null;
  timeout_seconds: number;
}

export interface CustomShaderExport {
  enabled: true;
  glsl_code: string;
  params: [number, number, number, number];
  mix: number;
  time: number;
}

export interface JobStatus {
  job_id: string;
  kind: string;
  status: string;
  progress: number;
  message: string;
  result_path: string | null;
  error: string | null;
  download_url?: string;
  detail?: Record<string, unknown>;
}

export function decodeLutBase64(data_b64: string): Float32Array {
  const binary = atob(data_b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
}

export function mediaContentUrl(mediaId: string): string {
  return `${API_BASE}/api/media/${mediaId}/content`;
}

export function jobDownloadUrl(jobId: string): string {
  return `${API_BASE}/api/jobs/${jobId}/download`;
}

export function wsJobUrl(jobId: string): string {
  const base = API_BASE || window.location.origin;
  const wsBase = base.replace(/^http/, "ws");
  return `${wsBase}/ws/jobs/${jobId}`;
}

export const api = {
  getPresets: () => request<PresetItem[]>("/api/presets"),

  validateParams: (params: ColorParams) =>
    request<{ params: ColorParams }>("/api/params/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ params }),
    }),

  aiPropose: (
    intent: string,
    current_params: ColorParams,
    allow_offline_fallback = true,
    imageContext: AiImageContext | null = null,
    postFx?: PostFx,
  ) =>
    request<AiProposal>("/api/ai/propose", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        intent,
        current_params,
        allow_offline_fallback,
        image_stats: imageContext?.imageStats ?? null,
        image_data_url: imageContext?.imageDataUrl ?? null,
        post_fx: postFx,
      }),
    }),

  bakeLut: (params: ColorParams, size = 33) =>
    request<LutBakeResult>("/api/lut/bake", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ params, size }),
    }),

  shaderStatus: () => request<ShaderStatus>("/api/ai/shader/status"),

  aiShader: async (body: {
    intent: string;
    current_code?: string;
    compile_error?: string;
    preset_id?: string;
    image_stats?: AiImageContext["imageStats"];
    image_data_url?: string | null;
    allow_offline_fallback?: boolean;
  }, signal: AbortSignal, timeoutSeconds = 180): Promise<ShaderResult> => {
    const timeout = AbortSignal.timeout(Math.max(200_000, Math.ceil((timeoutSeconds + 20) * 1000)));
    try {
      return await request<ShaderResult>("/api/ai/shader", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: AbortSignal.any([signal, timeout]),
      });
    } catch (error) {
      if (timeout.aborted && !signal.aborted) throw new Error("[浏览器等待超时] 未收到 Shader 服务响应");
      throw error;
    }
  },

  uploadCube: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<LutBakeResult & { title?: string; sha256?: string }>(
      "/api/lut/upload_cube",
      { method: "POST", body: form },
    );
  },

  uploadMedia: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<MediaUploadResult>("/api/media/upload", {
      method: "POST",
      body: form,
    });
  },

  histogram: (media_id: string) =>
    request<HistogramData>("/api/histogram", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ media_id }),
    }),

  exportImage: (
    media_id: string,
    params: ColorParams,
    strength = 1,
    format = "PNG",
    postFx?: PostFx,
    externalLutId?: string,
    customShader?: CustomShaderExport,
  ) =>
    request<{ job_id: string }>("/api/export/image", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ media_id, params, strength, format, post_fx: postFx, external_lut_id: externalLutId,
        custom_shader: customShader }),
    }),

  exportVideo: (media_id: string, params: ColorParams, strength = 1) =>
    request<{ job_id: string }>("/api/export/video", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ media_id, params, strength }),
    }),

  exportLut: (params: ColorParams, strength = 1) =>
    request<{ job_id: string }>("/api/export/lut", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ params, strength }),
    }),

  jobStatus: (jobId: string) => request<JobStatus>(`/api/jobs/${jobId}`),
};
