export const MAX_MB = 50;
export const ALLOWED = ["pdf", "jpg", "jpeg", "png", "tif", "tiff", "xlsx", "xls", "csv"];

export function extOf(name: string) {
  const i = name.lastIndexOf(".");
  return i < 0 ? "" : name.slice(i + 1).toLowerCase();
}

export type Kind = "pdf" | "image" | "sheet" | "other";
export function kindOf(name: string): Kind {
  const e = extOf(name);
  if (e === "pdf") return "pdf";
  if (["jpg", "jpeg", "png", "tif", "tiff"].includes(e)) return "image";
  if (["xlsx", "xls", "csv"].includes(e)) return "sheet";
  return "other";
}

export function humanSize(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** Turn long server messages into a short, readable reason. */
export function shortError(msg: string): string {
  const m = (msg || "").toLowerCase();
  if (m.includes("unsupported") || m.includes("unrecognised")) return "Unsupported file type";
  if (m.includes("empty")) return "File is empty";
  if (m.includes("exceeds") || m.includes("too large") || m.includes("413")) return `Too large (max ${MAX_MB} MB)`;
  if (m.includes("damaged") || m.includes("corrupt") || m.includes("cannot open") || m.includes("cannot decode") || m.includes("cannot parse")) return "File is damaged";
  if (m.includes("password")) return "Password protected";
  if (m.includes("no text") || m.includes("found no text")) return "No readable text";
  if (m.includes("network")) return "Network error";
  if (m.includes("unreachable") || m.includes("502")) return "Server unreachable";
  if (m.includes("401") || m.includes("api key")) return "Not authorised";
  const first = (msg || "Upload failed").split("\n")[0];
  return first.length > 60 ? first.slice(0, 57) + "…" : first;
}

export function timeAgo(iso: string) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

const RULES: Record<string, string> = {
  missing_field: "Missing field", subtotal_mismatch: "Subtotal mismatch", total_mismatch: "Total mismatch",
  line_amount_mismatch: "Line amount mismatch", tax_missing: "Tax missing", negative_amount: "Negative amount",
  implausible_tax_rate: "Odd tax rate", duplicate_invoice: "Duplicate invoice", duplicate_file: "Duplicate file",
  unknown_currency: "Unknown currency", low_confidence: "Low confidence", missing_line_items: "No line items",
  llm_unavailable: "LLM unavailable", invalid_date: "Invalid date", future_date: "Future date", implausible_date: "Odd date",
};
export function ruleLabel(rule: string) {
  return RULES[rule] || rule.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

export function money(n: number | null | undefined, cur?: string | null) {
  if (n === null || n === undefined) return "";
  const v = n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return cur ? `${cur} ${v}` : v;
}

export function statusLabel(s: string) {
  const t = (s || "").replace(/_/g, " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
}

const FIELD_LABELS: Record<string, string> = {
  invoice_number: "Invoice number", invoice_date: "Invoice date", supplier_name: "Supplier", customer_name: "Customer",
  subtotal: "Subtotal", tax: "Tax", total: "Total", currency: "Currency",
};
export function fieldLabel(k: string) { return FIELD_LABELS[k] || statusLabel(k); }

/** Where a value came from, in words a reviewer understands. */
export function sourceLabel(src?: string) {
  if (!src) return "";
  if (src === "rules") return "Rules";
  if (src === "manual") return "Edited";
  if (src === "spreadsheet") return "Sheet";
  return "AI";
}
