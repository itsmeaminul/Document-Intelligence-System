"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import OriginalPane from "@/components/OriginalPane";
import PageViewer from "@/components/PageViewer";
import { api, statusClass } from "@/lib/api";
import { fieldLabel, ruleLabel, shortError, sourceLabel, statusLabel } from "@/lib/format";

const FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"];
const UUID = /document ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/;

/** Turns "…already exist in document <uuid>" into a link to that document. */
function Msg({ text }: { text: string }) {
  const m = text.match(UUID);
  if (!m) return <>{text}</>;
  const [a, b] = text.split(m[0]);
  return <>{a}<Link href={`/documents/${m[1]}`}>the other document ↗</Link>{b}</>;
}

function Conf({ src, c }: { src?: string; c?: number }) {
  if (!src) return <span className="conf none">not found</span>;
  const pct = Math.round((c ?? 0) * 100);
  const tone = pct >= 85 ? "ok" : pct >= 60 ? "warn" : "bad";
  return <span className={`conf ${tone}`} title={`Source: ${src} · confidence ${pct}%`}><i />{sourceLabel(src)} · {pct}%</span>;
}

function Extraction({ docId, ex, issues, active, onActive, onChanged, onApproved, onJump }: {
  docId: string; ex: any; issues: any[]; active: boolean; onActive: () => void;
  onChanged: () => void; onApproved: (r: any) => void; onJump: (p: number) => void;
}) {
  const [form, setForm] = useState<Record<string, any>>({});
  const [items, setItems] = useState<any[]>([]);
  const [busy, setBusy] = useState<"" | "save" | "approve">("");
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    const f: Record<string, any> = {};
    FIELDS.forEach((k) => (f[k] = ex.data[k] ?? ""));
    setForm(f);
    setItems((ex.data.line_items || []).map((l: any) => ({ ...l })));
  }, [ex]);

  const mine = issues.filter((i) => i.extraction_id === ex.id);
  const open = mine.filter((i) => !i.resolved);
  const settled = mine.filter((i) => i.resolved);
  const conf = ex.data.confidences || {};
  const src = ex.data.sources || {};

  // issues grouped by the input they belong to
  const byField: Record<string, any[]> = {};
  const byLine: Record<number, any[]> = {};
  const loose: any[] = [];
  for (const i of open) {
    const lm = /^line_items\[(\d+)\]$/.exec(i.field || "");
    if (lm) (byLine[+lm[1] - 1] ||= []).push(i);
    else if (i.field && FIELDS.includes(i.field)) (byField[i.field] ||= []).push(i);
    else loose.push(i);
  }
  const tone = (list?: any[]) => (!list?.length ? "" : list.some((i) => i.severity === "error") ? "bad" : "warnf");

  const changes: Record<string, any> = {};
  FIELDS.forEach((k) => { if (String(form[k] ?? "") !== String(ex.data[k] ?? "")) changes[k] = form[k]; });
  if (JSON.stringify(items) !== JSON.stringify(ex.data.line_items || [])) changes.line_items = items;
  const dirty = Object.keys(changes).length > 0;
  const approved = !!ex.approved_at;

  async function save() {
    setBusy("save"); setNote(null);
    try {
      const r = await api(`documents/${docId}/extractions/${ex.id}`, {
        method: "PATCH", headers: { "content-type": "application/json" },
        body: JSON.stringify({ changes, corrected_by: "reviewer" }),
      });
      setNote({ ok: true, text: r.needs_review ? "Saved. Some checks still need attention." : "Saved. All checks pass." });
      onChanged();
    } catch (e: any) { setNote({ ok: false, text: shortError(e.message) }); }
    setBusy("");
  }
  async function approve() {
    setBusy("approve"); setNote(null);
    try {
      const r = await api(`documents/${docId}/extractions/${ex.id}/approve`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ approved_by: "reviewer" }),
      });
      onApproved(r);
    } catch (e: any) { setNote({ ok: false, text: shortError(e.message) }); }
    setBusy("");
  }

  const setItem = (i: number, k: string, v: string) => setItems((a) => a.map((x, j) => (j === i ? { ...x, [k]: v } : x)));
  const pages: number[] = ex.data.source_pages || [];

  return (
    <div className={`card inv ${active ? "active" : ""} ${approved ? "approved" : ""}`} onFocusCapture={onActive} onClick={onActive}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2>Invoice {ex.data.invoice_number || `#${ex.invoice_index + 1}`}
          {pages.length > 0 && (
            <button className="srcbtn" onClick={() => onJump(pages[0])}>
              &nbsp;· page {pages[0]}{pages.length > 1 ? `–${pages[pages.length - 1]}` : ""} ↗</button>)}
        </h2>
        {approved ? <span className="chip ok" title={`Approved by ${ex.approved_by}`}>✓ Approved</span>
          : ex.needs_review ? <span className="chip warn">Needs review</span> : <span className="chip ok">Passes checks</span>}
      </div>

      <div className="grid">
        {FIELDS.map((k) => (
          <div key={k}>
            <div className="label"><span>{fieldLabel(k)}</span><Conf src={src[k]} c={conf[k]} /></div>
            <input value={form[k] ?? ""} className={`${tone(byField[k])} ${!form[k] ? "low" : ""}`} aria-label={fieldLabel(k)}
              onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
            {byField[k]?.map((i) => <div key={i.id} className={`fhint ${i.severity}`}><Msg text={i.message} /></div>)}
          </div>
        ))}
      </div>

      <h2 style={{ marginTop: 18 }}>Line items</h2>
      {byField.line_items?.map((i) => <div key={i.id} className={`fhint ${i.severity}`}>{i.message}</div>)}
      <div className="tablewrap">
        <table>
          <thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th /></tr></thead>
          <tbody>
            {items.map((l, i) => (
              <tr key={i}>
                {["description", "quantity", "unit_price", "amount"].map((k) => (
                  <td key={k}>
                    <input value={l[k] ?? ""} className={tone(byLine[i])} aria-label={`Line ${i + 1} ${k}`} onChange={(e) => setItem(i, k, e.target.value)} />
                    {k === "amount" && byLine[i]?.map((x) => <div key={x.id} className={`fhint ${x.severity}`}>{x.message}</div>)}
                  </td>
                ))}
                <td><button className="secondary" aria-label={`Remove line ${i + 1}`} onClick={() => setItems(items.filter((_, j) => j !== i))}>✕</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {loose.length > 0 && (
        <>
          <h2 style={{ marginTop: 16 }}>Other checks</h2>
          {loose.map((i) => <div key={i.id} className={`issue ${i.severity}`}><b>{ruleLabel(i.rule)}</b><div><Msg text={i.message} /></div></div>)}
        </>
      )}
      {ex.data.notes?.length > 0 && <>{ex.data.notes.map((n: string, i: number) => <div key={i} className="issue warning">{n}</div>)}</>}
      {settled.length > 0 && (
        <details className="settled">
          <summary>✓ {settled.length} resolved by {ex.approved_by || "a reviewer"}</summary>
          {settled.map((i) => <div key={i.id} className="issue done"><b>{ruleLabel(i.rule)}</b>{i.field ? ` · ${fieldLabel(i.field)}` : ""}<div><Msg text={i.message} /></div></div>)}
        </details>
      )}

      <div className="actions">
        <button className="secondary" onClick={() => setItems([...items, { description: "", quantity: "", unit_price: "", amount: "" }])}>+ Line</button>
        <button className="secondary" onClick={save} disabled={!!busy || !dirty}>{busy === "save" ? "Saving…" : "Save corrections"}</button>
        {ex.needs_review && (
          <button onClick={approve} disabled={!!busy || dirty}
            title={dirty ? "Save your corrections first: approval confirms the saved values" : "Confirm this invoice is correct as it is"}>
            {busy === "approve" ? "Approving…" : "✓ Approve invoice"}</button>
        )}
        {note && <span className={note.ok ? "okmsg" : "err"}>{note.text}</span>}
        {dirty && !note && <span className="muted small">Unsaved changes</span>}
      </div>
    </div>
  );
}

export default function DocPage({ params }: { params: { id: string } }) {
  const { id } = params;
  const [res, setRes] = useState<any>(null);
  const [st, setSt] = useState<any>(null);
  const [error, setError] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [page, setPage] = useState(1);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [toast, setToast] = useState<{ tone: string; text: string; next?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [r, s] = await Promise.all([api(`documents/${id}/result`), api(`documents/${id}/status`)]);
      setRes(r); setSt(s); setError("");
    } catch (e: any) { setError(shortError(e.message)); }
  }, [id]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!st || !["queued", "processing"].includes(st.status)) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [st, load]);

  // start on the page the first invoice came from
  const firstPage = res?.extractions?.[0]?.data?.source_pages?.[0];
  useEffect(() => { if (firstPage) setPage(firstPage); }, [firstPage]);

  async function reprocess() {
    try { await api(`documents/${id}/reprocess`, { method: "POST" }); setToast(null); load(); } catch (e: any) { setError(shortError(e.message)); }
  }
  async function approveAll() {
    setBusy(true);
    try { onApproved(await api(`documents/${id}/approve`, { method: "POST" }), true); } catch (e: any) { setError(shortError(e.message)); }
    setBusy(false);
  }
  function onApproved(r: any, all = false) {
    load();
    if (r.status === "completed") setToast({ tone: "ok", text: all ? "All invoices approved. This document is complete." : "Approved. No more invoices need review in this document.", next: true });
    else setToast({ tone: "ok", text: `Approved. ${r.remaining} invoice${r.remaining === 1 ? "" : "s"} left to review.` });
    setTimeout(() => setToast((t) => (t && !t.next ? null : t)), 4000);
  }
  async function nextToReview() {
    try {
      const d = await api("documents?status=needs_review&limit=5&sort=uploaded&order=asc");
      const n = d.items.find((x: any) => x.id !== id);
      if (n) window.location.href = `/documents/${n.id}`;
      else setToast({ tone: "ok", text: "Nothing else needs review. 🎉" });
    } catch (e: any) { setError(shortError(e.message)); }
  }

  if (error && !res) return <p className="err">{error}</p>;
  if (!res || !st) return <p className="muted">Loading…</p>;
  const d = res.document;
  const exs: any[] = res.extractions;
  const docIssues = res.issues.filter((i: any) => i.extraction_id === null);
  const openDoc = docIssues.filter((i: any) => !i.resolved), doneDoc = docIssues.filter((i: any) => i.resolved);
  const toReview = exs.filter((e) => e.needs_review).length;
  const hasImage = (d.file_type === "pdf" || d.file_type === "image") && d.page_count;
  const running = ["queued", "processing"].includes(d.status);
  const shown = showAll ? exs : exs.slice(0, 25);
  const focus = (e: any) => { if (activeId === e.id) return; setActiveId(e.id); const p = e.data.source_pages?.[0]; if (p) setPage(p); };

  return (
    <>
      <p><Link href="/">← Documents</Link></p>
      <div className="dochead">
        <div>
          <h1>{d.filename}</h1>
          <div className="small muted">{d.page_count ? `${d.page_count} page${d.page_count === 1 ? "" : "s"}` : ""}{exs.length ? ` · ${exs.length} invoice${exs.length === 1 ? "" : "s"}` : ""}</div>
        </div>
        <div className="row">
          <span className={`chip ${statusClass(d.status)}`}><i className="dot" />{statusLabel(d.status)}</span>
          <button className="secondary" onClick={reprocess} disabled={running}>↻ Reprocess</button>
          {d.status === "needs_review" && toReview > 0 && (
            <button onClick={approveAll} disabled={busy} title="Confirm every flagged invoice in this document as it is">✓ Approve all ({toReview})</button>)}
          <button className="secondary" onClick={nextToReview}>Next to review →</button>
        </div>
      </div>
      {d.error && <div className="toast bad">{shortError(d.error)}</div>}
      {error && <div className="toast bad">{error}</div>}
      {toast && (
        <div className={`toast ${toast.tone}`}>{toast.text}{" "}
          {toast.next && <button className="secondary" style={{ padding: "3px 10px", marginLeft: 8 }} onClick={nextToReview}>Next to review →</button>}</div>
      )}

      {openDoc.length > 0 && <div className="card"><h2>About this document</h2>
        {openDoc.map((i: any) => <div key={i.id} className={`issue ${i.severity}`}><b>{ruleLabel(i.rule)}</b><div><Msg text={i.message} /></div></div>)}</div>}
      {doneDoc.length > 0 && <details className="settled card"><summary>✓ {doneDoc.length} document note{doneDoc.length === 1 ? "" : "s"} resolved</summary>
        {doneDoc.map((i: any) => <div key={i.id} className="issue done"><b>{ruleLabel(i.rule)}</b><div><Msg text={i.message} /></div></div>)}</details>}

      {exs.length > 25 && !showAll && (
        <div className="toast warn">This document contains {exs.length} invoices; showing the first 25. <a href="#" onClick={(e) => { e.preventDefault(); setShowAll(true); }}>Show all</a></div>
      )}

      <div className={hasImage ? "review" : ""}>
        {hasImage ? <OriginalPane docId={id} fileType={d.file_type} pageCount={d.page_count} page={page} onPage={setPage} /> : null}
        <div className="invs">
          {shown.map((ex: any) => (
            <Extraction key={ex.id} docId={id} ex={ex} issues={res.issues} active={activeId === ex.id}
              onActive={() => focus(ex)} onChanged={load} onApproved={(r) => onApproved(r)} onJump={setPage} />
          ))}
          {!exs.length && !running && <p className="muted">No invoice data was extracted.</p>}
        </div>
      </div>

      {d.page_count ? <PageViewer docId={id} fileType={d.file_type} jump={null} /> : null}

      <details className="card fold">
        <summary>Processing timeline · {st.attempts} attempt{st.attempts === 1 ? "" : "s"}</summary>
        <table><thead><tr><th>Stage</th><th>Status</th><th>Duration</th><th>Detail</th></tr></thead>
          <tbody>{st.events.filter((e: any) => e.status !== "started").map((e: any, i: number) => (
            <tr key={i}><td>{statusLabel(e.stage)}</td><td><span className={`chip ${e.status === "ok" ? "ok" : "bad"}`}>{statusLabel(e.status)}</span></td>
              <td>{e.duration_ms != null ? `${e.duration_ms} ms` : ""}</td><td className="small muted">{e.detail}</td></tr>
          ))}</tbody></table>
      </details>
    </>
  );
}
