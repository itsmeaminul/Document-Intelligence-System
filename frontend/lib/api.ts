export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api/proxy/${path}`, { cache: "no-store", ...init });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = body?.detail;
    throw new Error(typeof d === "string" ? d : JSON.stringify(d ?? r.statusText));
  }
  return body;
}

export const STAGES = ["extract_text", "index_text", "extract_fields", "validate"];

export function statusClass(s: string) {
  return { completed: "ok", needs_review: "warn", failed: "bad", queued: "muted", processing: "info" }[s] || "muted";
}
