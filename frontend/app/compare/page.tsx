"use client";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import FileIcon from "@/components/FileIcon";
import { kindOf } from "@/lib/format";

type Doc = { id: string; filename: string; file_type: string; status: string };
const OK = ["completed", "needs_review"];
const STATUS: Record<string, { label: string; cls: string }> = {
  match: { label: "Match", cls: "ok" },
  mismatch: { label: "Mismatch", cls: "bad" },
  only_a: { label: "Only in A", cls: "warn" },
  only_b: { label: "Only in B", cls: "warn" },
};

function Picker({ title, hint, docs, sel, setSel, other }: {
  title: string; hint: string; docs: Doc[]; sel: Set<string>; setSel: (s: Set<string>) => void; other: Set<string>;
}) {
  const [f, setF] = useState("");
  const shown = docs.filter((d) => d.filename.toLowerCase().includes(f.toLowerCase()));
  const toggle = (id: string) => { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); };
  return (
    <div className="card" style={{ flex: 1, minWidth: 280 }}>
      <div className="card-head"><h2>{title} <span className="muted small">· {sel.size} selected</span></h2>
        <button className="secondary" onClick={() => setSel(new Set())} disabled={!sel.size}>Clear</button></div>
      <p className="muted small" style={{ marginTop: 0 }}>{hint}</p>
      <input placeholder="Filter by file name…" value={f} onChange={(e) => setF(e.target.value)} />
      <div className="picklist">
        {shown.length === 0 && <div className="muted small" style={{ padding: 12 }}>No processed documents.</div>}
        {shown.map((d) => (
          <label key={d.id} className={`pickrow ${sel.has(d.id) ? "on" : ""}`}>
            <input type="checkbox" checked={sel.has(d.id)} onChange={() => toggle(d.id)} />
            <FileIcon kind={kindOf(d.filename)} />
            <span className="pickname" title={d.filename}>{d.filename}</span>
            {other.has(d.id) && <span className="chip warn" title="Also selected on the other side">both</span>}
          </label>
        ))}
      </div>
    </div>
  );
}

export default function Compare() {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [a, setA] = useState<Set<string>>(new Set());
  const [b, setB] = useState<Set<string>>(new Set());
  const [res, setRes] = useState<any>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState<"all" | "problems">("problems");

  useEffect(() => {
    api("documents?limit=200").then((r) => setDocs(r.items.filter((d: Doc) => OK.includes(d.status)))).catch((e) => setError(e.message));
  }, []);

  async function run() {
    setBusy(true); setError(""); setRes(null);
    try {
      setRes(await api("verify", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group_a: Array.from(a), group_b: Array.from(b) }) }));
    } catch (e: any) { setError(e.message); }
    setBusy(false);
  }

  const rows = useMemo(() => (res?.rows || []).filter((r: any) => show === "all" || r.status !== "match"), [res, show]);
  const overlap = Array.from(a).filter((x) => b.has(x)).length;
  const ready = a.size > 0 && b.size > 0 && overlap === 0;
  const csv = () => {
    const lines = ["invoice_number,status,field,value_a,value_b"];
    (res.rows as any[]).forEach((r) => {
      if (!r.diffs.length) lines.push([r.invoice_number, r.status, "", "", ""].join(","));
      r.diffs.forEach((d: any) => lines.push([r.invoice_number, r.status, d.field, d.a, d.b].join(",")));
    });
    const l = document.createElement("a");
    l.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })); l.download = "cross-verification.csv"; l.click();
  };

  return (
    <>
      <h1>Cross-verification</h1>
      <p className="muted">Compare invoices between two sets of documents, matched by invoice number: PDF vs PDF, or PDF vs Excel/CSV.
        Pick documents for side A and side B, then compare.</p>
      <div className="row" style={{ alignItems: "stretch", flexWrap: "wrap", gap: 16 }}>
        <Picker title="Side A" hint="e.g. the PDF invoices" docs={docs} sel={a} setSel={setA} other={b} />
        <Picker title="Side B" hint="e.g. the Excel sheet or another PDF" docs={docs} sel={b} setSel={setB} other={a} />
      </div>
      <div className="row" style={{ margin: "14px 0" }}>
        <button onClick={run} disabled={!ready || busy}>{busy ? "Comparing…" : "Compare"}</button>
        {overlap > 0 && <span className="err small">The same document is selected on both sides.</span>}
        {error && <span className="err small">{error}</span>}
      </div>

      {res && (
        <div className="card">
          <div className="card-head">
            <h2>Result {res.consistent ? <span className="chip ok">consistent</span> : <span className="chip bad">differences found</span>}</h2>
            <div className="row">
              <div className="seg">
                <button className={show === "problems" ? "on" : ""} onClick={() => setShow("problems")}>Differences</button>
                <button className={show === "all" ? "on" : ""} onClick={() => setShow("all")}>All</button>
              </div>
              <button className="secondary" onClick={csv}>⤓ CSV</button>
            </div>
          </div>
          <div className="tiles" style={{ marginBottom: 14 }}>
            <div className="tile"><div className="tv">{res.compared.a}</div><div className="tl">invoices in A</div></div>
            <div className="tile"><div className="tv">{res.compared.b}</div><div className="tl">invoices in B</div></div>
            <div className="tile"><div className="tv" style={{ color: "var(--ok)" }}>{res.summary.match}</div><div className="tl">match</div></div>
            <div className="tile"><div className="tv" style={{ color: "var(--bad)" }}>{res.summary.mismatch}</div><div className="tl">mismatch</div></div>
            <div className="tile"><div className="tv" style={{ color: "var(--warn)" }}>{res.summary.only_a + res.summary.only_b}</div><div className="tl">missing on one side</div></div>
          </div>
          {rows.length === 0 ? <p className="muted">{res.compared.a + res.compared.b === 0 ? "No invoices were extracted from the selected documents." : "No differences."}</p> : (
            <table>
              <thead><tr><th>Invoice</th><th>Status</th><th>Field</th><th>Side A</th><th>Side B</th></tr></thead>
              <tbody>
                {rows.map((r: any) => r.diffs.length ? r.diffs.map((d: any, i: number) => (
                  <tr key={r.invoice_number + d.field}>
                    <td>{i === 0 ? <b>{r.invoice_number}</b> : ""}</td>
                    <td>{i === 0 && <span className={`chip ${STATUS[r.status].cls}`}>{STATUS[r.status].label}</span>}</td>
                    <td>{d.field.replace("_", " ")}</td><td className="diffa">{d.a}</td><td className="diffb">{d.b}</td>
                  </tr>
                )) : (
                  <tr key={r.invoice_number}>
                    <td><b>{r.invoice_number}</b></td>
                    <td><span className={`chip ${STATUS[r.status].cls}`}>{STATUS[r.status].label}</span></td>
                    <td colSpan={3} className="muted">{r.status === "only_a" ? "Not found in side B" : r.status === "only_b" ? "Not found in side A" : "All compared fields agree"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="muted small" style={{ marginBottom: 0 }}>Compared fields: date, currency, subtotal, tax, total (tolerance 0.02) and line-item count. <Link href="/">Back to documents</Link></p>
        </div>
      )}
    </>
  );
}
