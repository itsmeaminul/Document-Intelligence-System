"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import FileIcon from "@/components/FileIcon";
import Uploader from "@/components/Uploader";
import { STAGES, api, statusClass } from "@/lib/api";
import { extOf, kindOf, shortError, timeAgo } from "@/lib/format";

const FILTERS: [string, string][] = [
  ["", "All"], ["processing", "Processing"], ["needs_review", "Needs review"], ["completed", "Completed"], ["failed", "Failed"],
];

function Progress({ id, status }: { id: string; status: string }) {
  const [done, setDone] = useState(0);
  const active = status === "processing" || status === "queued";
  useEffect(() => {
    if (!active) return;
    let stop = false;
    const tick = async () => {
      try {
        const s = await api(`documents/${id}/status`);
        if (!stop) setDone(new Set(s.events.filter((e: any) => e.status === "ok").map((e: any) => e.stage)).size);
      } catch {}
    };
    tick();
    const t = setInterval(tick, 2000);
    return () => { stop = true; clearInterval(t); };
  }, [id, active]);
  if (!active) return null;
  const pct = status === "queued" ? 4 : Math.max(8, (done / STAGES.length) * 100);
  return <div className="bar" title={`${done}/${STAGES.length} stages`}><i style={{ width: `${pct}%` }} /></div>;
}

function Tile({ label, value, tone, onClick, active }: { label: string; value: number | string; tone: string; onClick: () => void; active: boolean }) {
  return (
    <button className={`tile ${tone} ${active ? "on" : ""}`} onClick={onClick}>
      <span className="tv">{value}</span><span className="tl">{label}</span>
    </button>
  );
}

export default function Home() {
  const [docs, setDocs] = useState<any[] | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await api(`documents?limit=100${filter ? `&status=${filter}` : ""}`);
      setDocs(d.items); setError("");
      const c = await Promise.all(["queued", "processing", "needs_review", "completed", "failed"].map(
        (s) => api(`documents?limit=1&status=${s}`).then((r) => [s, r.total] as const)));
      setCounts(Object.fromEntries(c));
    } catch (e: any) { setError(shortError(e.message)); }
  }, [filter]);

  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [load]);

  async function reprocessFailed() {
    try { await api("documents/reprocess-failed", { method: "POST" }); load(); } catch (e: any) { setError(shortError(e.message)); }
  }

  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const inFlight = (counts.queued || 0) + (counts.processing || 0);

  return (
    <>
      <section className="hero">
        <h1>Documents</h1>
        <p>Upload invoices, receipts, scans and spreadsheets. We extract, validate and index them for search.</p>
      </section>

      <div className="tiles">
        <Tile label="All documents" value={total} tone="t-all" active={filter === ""} onClick={() => setFilter("")} />
        <Tile label="In progress" value={inFlight} tone="t-info" active={filter === "processing"} onClick={() => setFilter("processing")} />
        <Tile label="Needs review" value={counts.needs_review || 0} tone="t-warn" active={filter === "needs_review"} onClick={() => setFilter("needs_review")} />
        <Tile label="Completed" value={counts.completed || 0} tone="t-ok" active={filter === "completed"} onClick={() => setFilter("completed")} />
        <Tile label="Failed" value={counts.failed || 0} tone="t-bad" active={filter === "failed"} onClick={() => setFilter("failed")} />
      </div>

      <Uploader onUploaded={load} />

      <div className="card">
        <div className="card-head">
          <h2>{FILTERS.find((f) => f[0] === filter)?.[1]} documents</h2>
          {(counts.failed || 0) > 0 && <button className="secondary" onClick={reprocessFailed}>↻ Retry failed ({counts.failed})</button>}
        </div>
        {error && <div className="toast bad">{error}</div>}
        {docs === null ? (
          <div className="skeleton-list">{[0, 1, 2].map((i) => <div key={i} className="skeleton" />)}</div>
        ) : docs.length === 0 ? (
          <div className="empty"><div className="empty-ic">🗂</div><b>No documents here yet</b><div className="muted">Drop some files above to get started.</div></div>
        ) : (
          <table className="docs">
            <thead><tr><th>File</th><th>Status</th><th>Pages</th><th>Issues</th><th>Uploaded</th></tr></thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id}>
                  <td>
                    <Link href={`/documents/${d.id}`} className="filecell">
                      <FileIcon kind={kindOf(d.filename)} ext={extOf(d.filename)} />
                      <span><span className="fn">{d.filename}</span>
                        {d.error && <span className="err small block">{shortError(d.error)}</span>}</span>
                    </Link>
                  </td>
                  <td><span className={`chip ${statusClass(d.status)}`}><i className="dot" />{d.status.replace("_", " ")}</span><Progress id={d.id} status={d.status} /></td>
                  <td>{d.page_count ?? "–"}</td>
                  <td>{d.errors ? <span className="chip bad">{d.errors}</span> : <span className="muted">–</span>}</td>
                  <td className="small muted">{timeAgo(d.uploaded_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
