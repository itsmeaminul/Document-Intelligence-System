"use client";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import FileIcon from "@/components/FileIcon";
import { extOf, fieldLabel, kindOf } from "@/lib/format";

type Doc = { id: string; filename: string; status: string; invoice_count: number; supplier?: string | null; invoice_number?: string | null };
type Ref = { document_id: string; filename: string; extraction_id: number; file_type?: string } | null;
type Diff = { field: string; a: string; b: string; severity: "error" | "warning" };
type Pair = { a: string | null; b: string | null };
type Row = {
  invoice_number: string | null; status: string; side?: "a" | "b"; reason?: string;
  diffs: Diff[]; a: Ref; b: Ref; values: Record<string, Pair> | null;
};
type Result = { compared: Record<string, number>; consistent: boolean; summary: Record<string, number>; rows: Row[] };
type Mode = "auto" | "pick";

const OK = ["completed", "needs_review"];
const MONEY = ["subtotal", "tax", "total"];
const ORDER = ["invoice_number", "invoice_date", "supplier_name", "currency", "subtotal", "tax", "total", "line_items"];
const STATUS: Record<string, { label: string; cls: string }> = {
  match: { label: "Agrees", cls: "ok" },
  mismatch: { label: "Disagrees", cls: "bad" },
  possible_match: { label: "Possible match", cls: "info" },
  number_reused: { label: "Number reused", cls: "muted" },
  only_a: { label: "Missing", cls: "warn" },
  only_b: { label: "Missing", cls: "warn" },
  unmatched: { label: "No number", cls: "muted" },
};
// problems first: what a person must act on, then what to confirm, then what is fine
const RANK: Record<string, number> = { mismatch: 0, possible_match: 1, only_a: 2, only_b: 2, unmatched: 3, number_reused: 5, match: 4 };
const FILTERS: [string, string, (r: Row) => boolean][] = [
  ["problems", "Needs attention", (r) => r.status === "match" ? r.diffs.length > 0 : r.status !== "number_reused"],
  ["mismatch", "Disagree", (r) => r.status === "mismatch"],
  ["possible_match", "Possible match", (r) => r.status === "possible_match"],
  ["missing", "Missing", (r) => r.status === "only_a" || r.status === "only_b" || r.status === "unmatched"],
  ["match", "Agree", (r) => r.status === "match"],
  ["number_reused", "Number reused", (r) => r.status === "number_reused"],
  ["all", "All", () => true],
];

const num = (v: string) => Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const label = (f: string) => (f === "line_items" ? "Line items" : f === "occurrences" ? "Times listed" : fieldLabel(f));

/** One difference in words: "Total 1,250.00 vs 1,255.00 (+5.00)". */
function describe(d: Diff) {
  if (MONEY.includes(d.field)) {
    const delta = Number(d.b) - Number(d.a);
    return `${label(d.field)} ${num(d.a)} vs ${num(d.b)} (${delta > 0 ? "+" : "−"}${num(String(Math.abs(delta)))})`;
  }
  if (d.field === "line_items") return `${d.a} vs ${d.b} line items`;
  if (d.field === "occurrences") return `listed ${d.a}× vs ${d.b}×`;
  if (d.field === "supplier_name") return `supplier spelled "${d.a}" vs "${d.b}"`;
  if (d.field === "invoice_number") return `number ${d.a} vs ${d.b}`;
  return `${label(d.field)} ${d.a} vs ${d.b}`;
}

function reason(r: Row, la: string, lb: string) {
  const errs = r.diffs.filter((d) => d.severity === "error").map(describe);
  const warns = r.diffs.filter((d) => d.severity === "warning" && d.field !== "invoice_number").map(describe);
  switch (r.status) {
    case "only_a": return `Found in ${la}, not in ${lb}`;
    case "only_b": return `Found in ${lb}, not in ${la}`;
    case "unmatched": return "Has no invoice number, so it cannot be matched";
    case "possible_match": return [`Probably the same invoice: ${r.reason}`, ...errs].join(" · ");
    case "mismatch": return [...errs, ...warns].join(" · ");
    case "number_reused": return "Same number, but another supplier and total: probably two different invoices";
    default: return warns.length ? `Amounts agree · ${warns.join(" · ")}` : "Every compared field agrees";
  }
}

function headline(res: Result, mode: Mode) {
  const s = res.summary;
  const n = res.rows.length;
  if (!n) {
    return mode === "auto"
      ? "No invoice appears in more than one file yet."
      : "No invoices were extracted from the selected documents.";
  }
  const real = n - s.number_reused;
  if (res.consistent) return real ? `All ${real} ${real === 1 ? "comparison agrees" : "comparisons agree"}.`
    : "No contradictions: the shared numbers belong to different suppliers.";
  const parts = [
    s.mismatch && `${s.mismatch} disagree`,
    s.possible_match && `${s.possible_match} probably match under a different number`,
    s.only_a + s.only_b && `${s.only_a + s.only_b} missing on one side`,
    s.unmatched && `${s.unmatched} without an invoice number`,
    s.number_reused && `${s.number_reused} number reused by another supplier`,
  ].filter(Boolean);
  return `${s.match} of ${real} agree · ${parts.join(" · ")}.`;
}

function DocLink({ r }: { r: Ref }) {
  if (!r) return <span className="xv-file muted">not found</span>;
  return (
    <Link href={`/documents/${r.document_id}`} className="xv-file" title={`Open ${r.filename}`} onClick={(e) => e.stopPropagation()}>
      <FileIcon kind={kindOf(r.filename)} ext={extOf(r.filename)} /><span>{r.filename}</span>
    </Link>
  );
}

function Verdict({ f, p, diffs }: { f: string; p: Pair; diffs: Diff[] }) {
  const d = diffs.find((x) => x.field === f);
  if (d) return <span className={d.severity === "error" ? "err" : "xv-warn"}>{d.severity === "error" ? "✗ differs" : "! differs"}
    {MONEY.includes(f) && <span className="muted"> ({Number(p.b) - Number(p.a) > 0 ? "+" : "−"}{num(String(Math.abs(Number(p.b) - Number(p.a))))})</span>}</span>;
  if (p.a === null && p.b === null) return <span className="muted">—</span>;
  if (p.a === null || p.b === null) return <span className="muted">only one side</span>;
  return <span className="xv-ok">✓ same</span>;
}

function Item({ r, la, lb, open, toggle }: { r: Row; la: string; lb: string; open: boolean; toggle: () => void }) {
  const st = STATUS[r.status];
  const canOpen = !!r.values;
  return (
    <div className={`xv-item ${st.cls}`}>
      <button className="xv-head" onClick={canOpen ? toggle : undefined} aria-expanded={canOpen ? open : undefined}
        style={{ cursor: canOpen ? "pointer" : "default" }}>
        <span className="xv-chev">{canOpen ? (open ? "▾" : "▸") : ""}</span>
        <span><span className={`chip ${st.cls}`}>{st.label}</span></span>
        <b className="xv-no">{r.invoice_number ?? "—"}</b>
        <span className="xv-why">{reason(r, la, lb)}</span>
        <span className="xv-files"><DocLink r={r.a} /><span className="muted">⇄</span><DocLink r={r.b} /></span>
      </button>
      {open && r.values && (
        <div className="xv-body">
          <table>
            <thead><tr><th>Field</th><th>{la}</th><th>{lb}</th><th>Result</th></tr></thead>
            <tbody>
              {ORDER.map((f) => {
                const p = r.values![f];
                const show = (v: string | null) => (v === null ? <span className="muted">—</span> : MONEY.includes(f) ? num(v) : v);
                return (
                  <tr key={f}>
                    <td>{label(f)}</td>
                    <td className="tnum">{show(p.a)}</td>
                    <td className="tnum">{show(p.b)}</td>
                    <td><Verdict f={f} p={p} diffs={r.diffs} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Results({ res, mode, onRerun, busy }: { res: Result; mode: Mode; onRerun?: () => void; busy: boolean }) {
  const [filter, setFilter] = useState("problems");
  const [open, setOpen] = useState<Set<number>>(new Set());
  const [la, lb] = mode === "auto" ? ["Document", "Compared with"] : ["Side A", "Side B"];
  const anyProblem = res.rows.some(FILTERS[0][2]);
  useEffect(() => { setFilter(anyProblem ? "problems" : "all"); setOpen(new Set()); }, [res, anyProblem]);

  const s = res.summary;
  const n = res.rows.length || 1;
  const bar: [number, string, string][] = [
    [s.match, "var(--ok)", "agree"], [s.mismatch, "var(--bad)", "disagree"], [s.possible_match, "var(--info)", "possible match"],
    [s.only_a + s.only_b, "var(--warn)", "missing"], [s.unmatched + s.number_reused, "var(--line)", "no number / number reused"],
  ];
  const pred = FILTERS.find((f) => f[0] === filter)![2];
  const shown = res.rows.map((r, i) => [r, i] as const).filter(([r]) => pred(r))
    .sort(([x], [y]) => RANK[x.status] - RANK[y.status] || Number(y.diffs.length > 0) - Number(x.diffs.length > 0));
  const toggle = (i: number) => setOpen((o) => { const x = new Set(o); x.has(i) ? x.delete(i) : x.add(i); return x; });

  const csv = () => {
    const cell = (v: unknown) => { const t = v == null ? "" : String(v); return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t; };
    const lines = ["invoice_number,status,explanation,field,severity,value_a,value_b,file_a,file_b"];
    res.rows.forEach((r) => {
      const base = [r.invoice_number, r.status, reason(r, la, lb)];
      const files = [r.a?.filename, r.b?.filename];
      if (!r.diffs.length) lines.push([...base, "", "", "", "", ...files].map(cell).join(","));
      r.diffs.forEach((d) => lines.push([...base, d.field, d.severity, d.a, d.b, ...files].map(cell).join(",")));
    });
    const l = document.createElement("a");
    l.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    l.download = "cross-verification.csv"; l.click();
  };

  return (
    <div className="card">
      <div className="card-head" style={{ alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
        <div>
          <div className={`xv-headline ${res.consistent ? "ok" : res.rows.length ? "bad" : ""}`}>
            {res.rows.length > 0 && (res.consistent ? "✓ " : "⚠ ")}{headline(res, mode)}
          </div>
          <div className="muted small">
            {mode === "auto"
              ? `${res.compared.invoices} invoices in ${res.compared.files} different files · ${res.compared.shared_numbers} invoice numbers appear in more than one file`
              : `${res.compared.a} invoices in side A · ${res.compared.b} in side B`}
          </div>
        </div>
        <div className="row" style={{ gap: 8 }}>
          {onRerun && <button className="secondary" onClick={onRerun} disabled={busy}>{busy ? "Checking…" : "↻ Check again"}</button>}
          {res.rows.length > 0 && <button className="secondary" onClick={csv}>⤓ CSV</button>}
        </div>
      </div>

      {res.rows.length === 0 ? (
        <div className="empty">
          <div className="empty-ic">⇄</div>
          <p className="muted" style={{ maxWidth: 520, margin: "0 auto" }}>
            {mode === "auto"
              ? "Upload the same invoices in two forms, for example the invoice PDFs and the Excel/CSV register, and they are compared here automatically."
              : "Pick documents that contain invoices."}
          </p>
        </div>
      ) : (
        <>
          <div className="xv-bar" role="img" aria-label={bar.filter((b) => b[0]).map((b) => `${b[0]} ${b[2]}`).join(", ")}>
            {bar.map(([v, c, t]) => v ? <span key={t} style={{ width: `${(v / n) * 100}%`, background: c }} title={`${v} ${t}`} /> : null)}
          </div>
          <div className="row" style={{ gap: 6, margin: "14px 0 12px" }}>
            {FILTERS.map(([k, l, p]) => {
              const c = res.rows.filter(p).length;
              if (!c && k !== filter && k !== "all") return null;
              return <button key={k} className={`fchip ${filter === k ? "on" : ""}`} onClick={() => setFilter(k)}>{l}<i>{c}</i></button>;
            })}
            {shown.some(([r]) => r.values) && (
              <button className="fchip" style={{ marginLeft: "auto" }}
                onClick={() => setOpen(open.size ? new Set() : new Set(shown.filter(([r]) => r.values).map(([, i]) => i)))}>
                {open.size ? "Collapse all" : "Expand all"}
              </button>
            )}
          </div>
          {shown.length === 0 ? <p className="muted">Nothing in this group.</p>
            : shown.map(([r, i]) => <Item key={i} r={r} la={la} lb={lb} open={open.has(i)} toggle={() => toggle(i)} />)}
        </>
      )}
      <p className="muted small" style={{ margin: "14px 0 0" }}>
        Invoices are matched by invoice number (spaces, dashes and case ignored). <b>Disagrees</b>: date, currency, subtotal,
        tax or total differ (more than 0.02). <b>Possible match</b>: the numbers differ by one character (often an OCR slip) or
        supplier, date and total are the same. <b>Number reused</b>: same number, but another supplier and total. Supplier spelling and
        line-item count are only noted. Reviewer corrections are used.
      </p>
    </div>
  );
}

function Picker({ title, hint, docs, sel, setSel, other }: {
  title: string; hint: string; docs: Doc[]; sel: Set<string>; setSel: (s: Set<string>) => void; other: Set<string>;
}) {
  const [f, setF] = useState("");
  const [kind, setKind] = useState<"all" | "doc" | "sheet">("all");
  const q = f.toLowerCase();
  const shown = docs.filter((d) => [d.filename, d.supplier, d.invoice_number].some((v) => (v || "").toLowerCase().includes(q))
    && (kind === "all" || (kind === "sheet") === (kindOf(d.filename) === "sheet")));
  const toggle = (id: string) => { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); };
  const addShown = () => setSel(new Set([...Array.from(sel), ...shown.filter((d) => !other.has(d.id)).map((d) => d.id)]));
  return (
    <div className="card" style={{ flex: 1, minWidth: 300, marginBottom: 0 }}>
      <div className="card-head">
        <h2>{title} <span className="muted small">· {sel.size} selected</span></h2>
        <div className="row" style={{ gap: 6 }}>
          <button className="secondary" onClick={addShown} disabled={!shown.length}>Select shown</button>
          <button className="secondary" onClick={() => setSel(new Set())} disabled={!sel.size}>Unselect</button>
        </div>
      </div>
      <p className="muted small" style={{ marginTop: 0 }}>{hint}</p>
      <div className="row" style={{ gap: 8 }}>
        <input placeholder="Filter by file, supplier or invoice no.…" value={f} onChange={(e) => setF(e.target.value)} style={{ flex: 1, minWidth: 160 }} />
        <div className="seg">
          {([["all", "All"], ["doc", "PDF / image"], ["sheet", "Excel/CSV"]] as const).map(([k, l]) => (
            <button key={k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{l}</button>
          ))}
        </div>
      </div>
      <div className="picklist">
        {shown.length === 0 && <div className="muted small" style={{ padding: 12 }}>No processed documents match.</div>}
        {shown.map((d) => (
          <label key={d.id} className={`pickrow ${sel.has(d.id) ? "on" : ""}`}>
            <input type="checkbox" checked={sel.has(d.id)} onChange={() => toggle(d.id)} />
            <FileIcon kind={kindOf(d.filename)} ext={extOf(d.filename)} />
            <span className="pickname">
              <span title={d.filename}>{d.filename}</span>
              <span className="muted small">
                {d.invoice_count > 1 ? `${d.invoice_count} invoices` : d.invoice_number || "no invoice number"}
                {d.supplier ? ` · ${d.supplier}` : ""}
              </span>
            </span>
            {other.has(d.id) && <span className="chip warn" title="Also selected on the other side">both</span>}
          </label>
        ))}
      </div>
    </div>
  );
}

export default function Compare() {
  const [mode, setMode] = useState<Mode>("auto");
  const [docs, setDocs] = useState<Doc[]>([]);
  const [a, setA] = useState<Set<string>>(new Set());
  const [b, setB] = useState<Set<string>>(new Set());
  const [auto, setAuto] = useState<Result | null>(null);
  const [picked, setPicked] = useState<Result | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const runAuto = useCallback(async () => {
    setBusy(true); setError("");
    try { setAuto(await api("verify/auto")); } catch (e: any) { setError(e.message); }
    setBusy(false);
  }, []);

  useEffect(() => {
    runAuto();
    api("documents?limit=200&sort=name&order=asc")
      .then((r) => setDocs(r.items.filter((d: Doc) => OK.includes(d.status) && d.invoice_count > 0)))
      .catch((e) => setError(e.message));
  }, [runAuto]);

  async function runPicked() {
    setBusy(true); setError(""); setPicked(null);
    try {
      setPicked(await api("verify", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group_a: Array.from(a), group_b: Array.from(b) }) }));
    } catch (e: any) { setError(e.message); }
    setBusy(false);
  }

  const overlap = Array.from(a).filter((x) => b.has(x)).length;
  const ready = a.size > 0 && b.size > 0 && overlap === 0;
  const sheets = useMemo(() => docs.filter((d) => kindOf(d.filename) === "sheet"), [docs]);
  const preset = () => {
    setA(new Set(docs.filter((d) => kindOf(d.filename) !== "sheet").map((d) => d.id)));
    setB(new Set(sheets.map((d) => d.id))); setPicked(null);
  };
  const swap = () => { setA(b); setB(a); setPicked(null); };

  return (
    <>
      <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-end", marginBottom: 14 }}>
        <div>
          <h1>Cross-verification</h1>
          <p className="muted" style={{ margin: 0, maxWidth: 720 }}>
            Check that documents describing the same invoice agree, such as an invoice PDF and its row in an
            Excel/CSV register, or two PDF copies.
          </p>
        </div>
        <div className="seg" role="tablist">
          <button role="tab" aria-selected={mode === "auto"} className={mode === "auto" ? "on" : ""} onClick={() => setMode("auto")}>✦ Check everything</button>
          <button role="tab" aria-selected={mode === "pick"} className={mode === "pick" ? "on" : ""} onClick={() => setMode("pick")}>Choose documents</button>
        </div>
      </div>
      {error && <p className="err small">{error}</p>}

      {mode === "auto" && (
        auto ? <Results res={auto} mode="auto" onRerun={runAuto} busy={busy} />
          : <div className="card muted">{busy ? "Checking every document…" : "No result yet."}</div>
      )}

      {mode === "pick" && (
        <>
          <div className="row" style={{ marginBottom: 12, gap: 8 }}>
            <span className="muted small">Quick setup:</span>
            <button className="secondary" onClick={preset} disabled={!sheets.length || sheets.length === docs.length}
              title={sheets.length ? "" : "No Excel/CSV documents uploaded"}>PDFs &amp; images ⇄ Excel/CSV</button>
            <button className="secondary" onClick={swap} disabled={!a.size && !b.size}>⇄ Swap sides</button>
            <button className="secondary" onClick={() => { setA(new Set()); setB(new Set()); setPicked(null); }} disabled={!a.size && !b.size}>Clear both</button>
          </div>
          <div className="row" style={{ alignItems: "stretch", gap: 16 }}>
            <Picker title="Side A" hint="For example the invoice PDFs." docs={docs} sel={a} setSel={setA} other={b} />
            <Picker title="Side B" hint="For example the Excel/CSV register, or other PDFs." docs={docs} sel={b} setSel={setB} other={a} />
          </div>
          <div className="row" style={{ margin: "14px 0" }}>
            <button onClick={runPicked} disabled={!ready || busy}>{busy ? "Comparing…" : `Compare ${a.size} ⇄ ${b.size}`}</button>
            {overlap > 0 && <span className="err small">The same document is selected on both sides.</span>}
            {!ready && !overlap && <span className="muted small">Select at least one document on each side.</span>}
          </div>
          {picked && <Results res={picked} mode="pick" busy={busy} />}
        </>
      )}
    </>
  );
}
