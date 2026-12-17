"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageViewer from "@/components/PageViewer";
import { api, statusClass } from "@/lib/api";

const FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"];

function Extraction({ docId, ex, issues, onSaved, onJump }: { docId: string; ex: any; issues: any[]; onSaved: () => void; onJump: (p: number) => void }) {
  const [form, setForm] = useState<Record<string, any>>({});
  const [items, setItems] = useState<any[]>([]);
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState("");

  useEffect(() => {
    const f: Record<string, any> = {};
    FIELDS.forEach((k) => (f[k] = ex.data[k] ?? ""));
    setForm(f);
    setItems((ex.data.line_items || []).map((l: any) => ({ ...l })));
  }, [ex]);

  const mine = issues.filter((i) => i.extraction_id === ex.id || i.extraction_id === null);
  const conf = ex.data.confidences || {};
  const src = ex.data.sources || {};

  async function save() {
    setSaving(true); setNote("");
    const changes: Record<string, any> = {};
    FIELDS.forEach((k) => { if (String(form[k] ?? "") !== String(ex.data[k] ?? "")) changes[k] = form[k]; });
    if (JSON.stringify(items) !== JSON.stringify(ex.data.line_items || [])) changes.line_items = items;
    if (!Object.keys(changes).length) { setNote("No changes."); setSaving(false); return; }
    try {
      const r = await api(`documents/${docId}/extractions/${ex.id}`, {
        method: "PATCH", headers: { "content-type": "application/json" },
        body: JSON.stringify({ changes, corrected_by: "reviewer" }),
      });
      setNote(r.needs_review ? "Saved. Still needs review." : "Saved. All checks pass.");
      onSaved();
    } catch (e: any) { setNote(`✗ ${e.message}`); }
    setSaving(false);
  }

  const setItem = (i: number, k: string, v: string) => setItems((a) => a.map((x, j) => (j === i ? { ...x, [k]: v } : x)));

  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2>Invoice {ex.data.invoice_number || `#${ex.invoice_index + 1}`}
          {(ex.data.source_pages || []).length > 0 && (
            <> <button className="srcbtn" onClick={() => onJump(ex.data.source_pages[0])}>
              · source: page {ex.data.source_pages[0]}{ex.data.source_pages.length > 1 ? `–${ex.data.source_pages[ex.data.source_pages.length - 1]}` : ""} ↗</button></>)}
        </h2>
        {ex.needs_review ? <span className="chip warn">needs review</span> : <span className="chip ok">passes checks</span>}
      </div>
      <div className="grid">
        {FIELDS.map((k) => (
          <div key={k}>
            <div className="label"><span>{k}</span><span>{src[k] ? `${src[k]} · ${Math.round((conf[k] ?? 0) * 100)}%` : "not found"}</span></div>
            <input value={form[k] ?? ""} className={!form[k] || (conf[k] ?? 1) < 0.6 ? "low" : ""}
              onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
          </div>
        ))}
      </div>

      <h2 style={{ marginTop: 16 }}>Line items</h2>
      <table>
        <thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th /></tr></thead>
        <tbody>
          {items.map((l, i) => (
            <tr key={i}>
              {["description", "quantity", "unit_price", "amount"].map((k) => (
                <td key={k}><input value={l[k] ?? ""} onChange={(e) => setItem(i, k, e.target.value)} /></td>
              ))}
              <td><button className="secondary" onClick={() => setItems(items.filter((_, j) => j !== i))}>✕</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row" style={{ marginTop: 8 }}>
        <button className="secondary" onClick={() => setItems([...items, { description: "", quantity: "", unit_price: "", amount: "" }])}>+ line</button>
        <button onClick={save} disabled={saving}>Save corrections</button>
        <span className={note.startsWith("✗") ? "err" : "muted"}>{note}</span>
      </div>

      {ex.data.notes?.length > 0 && <><h2 style={{ marginTop: 16 }}>Extraction notes</h2>{ex.data.notes.map((n: string, i: number) => <div key={i} className="issue warning">{n}</div>)}</>}
      <h2 style={{ marginTop: 16 }}>Validation ({mine.length})</h2>
      {mine.length === 0 && <p className="muted">No issues.</p>}
      {mine.map((i) => <div key={i.id} className={`issue ${i.severity}`}><b>{i.rule}</b>{i.field ? ` · ${i.field}` : ""}<div>{i.message}</div></div>)}
    </div>
  );
}

export default function DocPage({ params }: { params: { id: string } }) {
  const { id } = params;
  const [res, setRes] = useState<any>(null);
  const [st, setSt] = useState<any>(null);
  const [error, setError] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [jump, setJump] = useState<{ page: number; n: number } | null>(null);
  const jumpTo = (page: number) => { setJump({ page, n: Date.now() }); document.getElementById("viewer")?.scrollIntoView({ behavior: "smooth", block: "start" }); };

  const load = useCallback(async () => {
    try {
      const [r, s] = await Promise.all([api(`documents/${id}/result`), api(`documents/${id}/status`)]);
      setRes(r); setSt(s); setError("");
    } catch (e: any) { setError(e.message); }
  }, [id]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!st || !["queued", "processing"].includes(st.status)) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [st, load]);

  async function reprocess() {
    try { await api(`documents/${id}/reprocess`, { method: "POST" }); load(); } catch (e: any) { setError(e.message); }
  }

  if (error && !res) return <p className="err">{error}</p>;
  if (!res || !st) return <p className="muted">Loading…</p>;
  const d = res.document;
  const docIssues = res.issues.filter((i: any) => i.extraction_id === null);

  return (
    <>
      <p><Link href="/">← Documents</Link></p>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h1>{d.filename}</h1>
        <div className="row"><span className={`chip ${statusClass(d.status)}`}>{d.status}</span>
          <button className="secondary" onClick={reprocess} disabled={["queued", "processing"].includes(d.status)}>Reprocess</button></div>
      </div>
      {d.error && <p className="err">{d.error}</p>}
      {error && <p className="err">{error}</p>}

      <div className="card">
        <h2>Processing timeline · {st.attempts} attempt(s)</h2>
        <table><thead><tr><th>Stage</th><th>Status</th><th>Duration</th><th>Detail</th></tr></thead>
          <tbody>{st.events.filter((e: any) => e.status !== "started").map((e: any, i: number) => (
            <tr key={i}><td>{e.stage}</td><td><span className={`chip ${e.status === "ok" ? "ok" : "bad"}`}>{e.status}</span></td>
              <td>{e.duration_ms != null ? `${e.duration_ms} ms` : ""}</td><td className="small muted">{e.detail}</td></tr>
          ))}</tbody></table>
      </div>

      {docIssues.length > 0 && <div className="card"><h2>Document-level issues</h2>
        {docIssues.map((i: any) => <div key={i.id} className={`issue ${i.severity}`}><b>{i.rule}</b><div>{i.message}</div></div>)}</div>}

      {res.extractions.length > 25 && !showAll && (
        <div className="toast warn">This document contains {res.extractions.length} invoices; showing the first 25. <a href="#" onClick={(e) => { e.preventDefault(); setShowAll(true); }}>Show all</a></div>
      )}
      {(showAll ? res.extractions : res.extractions.slice(0, 25)).map((ex: any) => <Extraction key={ex.id} docId={id} ex={ex} issues={res.issues} onSaved={load} onJump={jumpTo} />)}
      {!res.extractions.length && !["queued", "processing"].includes(d.status) && <p className="muted">No invoice data was extracted.</p>}

      {d.page_count ? <PageViewer docId={id} fileType={d.file_type} jump={jump} /> : null}
    </>
  );
}
