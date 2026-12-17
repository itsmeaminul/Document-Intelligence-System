"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import Donut from "@/components/Donut";
import FileIcon from "@/components/FileIcon";
import Uploader from "@/components/Uploader";
import { STAGES, api, statusClass } from "@/lib/api";
import { extOf, kindOf, money, ruleLabel, shortError, timeAgo } from "@/lib/format";

const PAGE = 25;
const STEP_LABEL: Record<string, string> = { extract_text: "Read", index_text: "Index", extract_fields: "Extract", validate: "Validate" };
const TITLES: Record<string, string> = { "": "All", processing: "In progress", needs_review: "Needs review", completed: "Completed", failed: "Failed" };

type Sort = "uploaded" | "name" | "pages" | "total";

/** Four steps instead of a bare bar: the user sees which stage is running now. */
function Stepper({ id, status }: { id: string; status: string }) {
  const [done, setDone] = useState(0);
  useEffect(() => {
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
  }, [id]);
  const cur = status === "queued" ? -1 : Math.min(done, STAGES.length - 1);
  return (
    <div className="steps" title={status === "queued" ? "Waiting in the queue" : `${done}/${STAGES.length} stages done`}>
      {STAGES.map((s, i) => (
        <span key={s} className={i < done ? "st done" : i === cur ? "st now" : "st"}><i />{STEP_LABEL[s]}</span>
      ))}
    </div>
  );
}

function Tile({ label, value, tone, icon, pct, onClick, active }: { label: string; value: number | string; tone: string; icon: string; pct: number; onClick: () => void; active: boolean }) {
  return (
    <button className={`tile ${tone} ${active ? "on" : ""}`} onClick={onClick} aria-pressed={active}>
      <span className="ti">{icon}</span>
      <span className="tv">{value}</span>
      <span className="tl">{label}</span>
      <span className="tbar" title={`${pct}% of all documents`}><i style={{ width: `${pct}%` }} /></span>
    </button>
  );
}

function Issues({ list }: { list: any[] }) {
  if (!list?.length) return <span className="muted">–</span>;
  const shown = list.slice(0, 2), more = list.length - shown.length;
  return (
    <div className="chips">
      {shown.map((i) => (
        <span key={i.rule + i.severity} className={`chip ${i.severity === "error" ? "bad" : "warn"}`}
          title={`${i.message}${i.count > 1 ? `  (${i.count} invoices)` : ""}`}>
          {ruleLabel(i.rule)}{i.count > 1 ? ` ×${i.count}` : ""}
        </span>
      ))}
      {more > 0 && <span className="chip muted" title={list.slice(2).map((i) => ruleLabel(i.rule)).join(", ")}>+{more}</span>}
    </div>
  );
}

export default function Home() {
  const router = useRouter();
  const [data, setData] = useState<{ total: number; items: any[] } | null>(null);
  const [stats, setStats] = useState<any>(null);
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>("uploaded");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(0);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [confirm, setConfirm] = useState(false);

  useEffect(() => { const t = setTimeout(() => { setQuery(q.trim()); setPage(0); }, 300); return () => clearTimeout(t); }, [q]);

  const load = useCallback(async () => {
    const qs = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE), sort, order });
    if (filter) qs.set("status", filter);
    if (query) qs.set("q", query);
    try {
      const [d, s] = await Promise.all([api(`documents?${qs}`), api("documents/stats")]);
      setData(d); setStats(s); setError("");
    } catch (e: any) { setError(shortError(e.message)); }
  }, [filter, query, sort, order, page]);

  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [load]);

  const by = stats?.by_status || {};
  const inFlight = (by.queued || 0) + (by.processing || 0);
  const pick = (f: string) => { setFilter(f); setPage(0); setSel(new Set()); };
  const sortBy = (k: Sort) => {
    if (sort === k) setOrder(order === "asc" ? "desc" : "asc");
    else { setSort(k); setOrder(k === "name" ? "asc" : "desc"); }
    setPage(0);
  };
  const arrow = (k: Sort) => (sort === k ? (order === "asc" ? " ↑" : " ↓") : "");

  async function reviewNow() {
    try {
      const d = await api("documents?status=needs_review&limit=1&sort=uploaded&order=asc");   // oldest first
      if (d.items[0]) router.push(`/documents/${d.items[0].id}`);
    } catch (e: any) { setError(shortError(e.message)); }
  }
  async function reprocess(ids?: string[]) {
    try {
      const r = ids ? await api("documents/reprocess-batch", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ ids }) })
                    : await api("documents/reprocess-failed", { method: "POST" });
      const n = r.requeued.length;
      setNote(n ? `${n} document${n === 1 ? "" : "s"} sent back to the queue${r.skipped ? ` · ${r.skipped} already running` : ""}` : "Nothing to reprocess");
      setSel(new Set()); load();
      setTimeout(() => setNote(""), 4000);
    } catch (e: any) { setError(shortError(e.message)); }
  }

  async function remove() {
    const ids = [...sel];
    setConfirm(false);
    try {
      const r = await api("documents/delete-batch", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ ids }) });
      const n = r.deleted.length;
      setNote(`${n} document${n === 1 ? "" : "s"} deleted${r.skipped ? ` · ${r.skipped} skipped (still processing)` : ""}`);
      setSel(new Set()); setPage(0); load();
      setTimeout(() => setNote(""), 4000);
    } catch (e: any) { setError(shortError(e.message)); }
  }

  const segs = [
    { label: "Completed", value: by.completed || 0, color: "var(--ok)" },
    { label: "Needs review", value: by.needs_review || 0, color: "var(--amber)" },
    { label: "Failed", value: by.failed || 0, color: "var(--bad)" },
    { label: "In progress", value: inFlight, color: "var(--info)" },
  ];
  const share = (n: number) => (stats?.total ? Math.round((n / stats.total) * 100) : 0);

  const items = data?.items || [];
  const allOn = items.length > 0 && items.every((d) => sel.has(d.id));
  const toggle = (id: string) => setSel((c) => { const n = new Set(c); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const pages = Math.max(1, Math.ceil((data?.total || 0) / PAGE));
  const from = (data?.total || 0) === 0 ? 0 : page * PAGE + 1;

  return (
    <>
      <section className="hero">
        <h1>Documents</h1>
        <p>Upload invoices, receipts, scans and spreadsheets. We extract, validate and index them for search.</p>
      </section>

      {(by.needs_review || 0) > 0 && (
        <div className="attn">
          <span className="attn-ic">⚠</span>
          <div><b>{by.needs_review} document{by.needs_review === 1 ? "" : "s"} need{by.needs_review === 1 ? "s" : ""} your review</b>
            <div className="small">Checking them takes a minute each: confirm or correct the flagged fields.</div></div>
          <div className="row"><button className="secondary" onClick={() => pick("needs_review")}>Show list</button><button onClick={reviewNow}>Review now →</button></div>
        </div>
      )}

      <div className="overview">
        <div className="card donutcard">
          <Donut center={stats?.total ?? 0} sub="documents" segs={segs} />
          <div className="legend">
            {segs.map((g) => (
              <div key={g.label}><i style={{ background: g.color }} /><span>{g.label}</span><b>{g.value}</b></div>
            ))}
            <div className="inv"><span>Invoices extracted</span><b>{stats?.invoices ?? 0}</b></div>
          </div>
        </div>
        <div className="tiles">
          <Tile label="All documents" icon="🗂" value={stats?.total ?? 0} pct={100} tone="t-all" active={filter === ""} onClick={() => pick("")} />
          <Tile label="In progress" icon="⏳" value={inFlight} pct={share(inFlight)} tone="t-info" active={filter === "processing"} onClick={() => pick("processing")} />
          <Tile label="Needs review" icon="👀" value={by.needs_review || 0} pct={share(by.needs_review || 0)} tone="t-warn" active={filter === "needs_review"} onClick={() => pick("needs_review")} />
          <Tile label="Completed" icon="✓" value={by.completed || 0} pct={share(by.completed || 0)} tone="t-ok" active={filter === "completed"} onClick={() => pick("completed")} />
          <Tile label="Failed" icon="✕" value={by.failed || 0} pct={share(by.failed || 0)} tone="t-bad" active={filter === "failed"} onClick={() => pick("failed")} />
        </div>
      </div>

      <Uploader onUploaded={load} />

      <div className="card">
        <div className="card-head">
          <h2>{TITLES[filter]} documents {data && <span className="muted small">({data.total})</span>}</h2>
          <div className="row">
            <input className="searchbox" placeholder="Search file, supplier or invoice no…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search documents" />
            {(by.failed || 0) > 0 && <button className="secondary" onClick={() => reprocess()}>↻ Reprocess failed ({by.failed})</button>}
          </div>
        </div>
        {error && <div className="toast bad">{error}</div>}
        {note && <div className="toast ok">{note}</div>}
        {sel.size > 0 && (
          <div className="bulk">
            <b>{sel.size} selected</b>
            <button onClick={() => reprocess([...sel])}>↻ Reprocess selected</button>
            <button className="secondary" onClick={() => setSel(new Set())}>Unselect</button>
            <button className="danger" onClick={() => setConfirm(true)}>🗑 Delete</button>
          </div>
        )}
        {data === null ? (
          <div className="skeleton-list">{[0, 1, 2].map((i) => <div key={i} className="skeleton" />)}</div>
        ) : items.length === 0 ? (
          <div className="empty">
            <div className="empty-ic">{query ? "🔍" : "🗂"}</div>
            <b>{query ? `No documents match “${query}”` : filter ? `Nothing ${TITLES[filter].toLowerCase()} right now` : "No documents yet"}</b>
            <div className="muted">{query ? "Try a different supplier, invoice number or file name." : filter ? "Pick “All documents” to see everything." : "Drop some files anywhere on this page to get started."}</div>
          </div>
        ) : (
          <div className="tablewrap">
            <table className="docs">
              <thead><tr>
                <th className="ck"><input type="checkbox" checked={allOn} aria-label="Select all on this page"
                  onChange={() => setSel(allOn ? new Set() : new Set(items.map((d) => d.id)))} /></th>
                <th><button className="th" onClick={() => sortBy("name")}>File{arrow("name")}</button></th>
                <th className="num"><button className="th" onClick={() => sortBy("total")}>Total{arrow("total")}</button></th>
                <th>Status</th><th>Issues</th>
                <th><button className="th" onClick={() => sortBy("pages")}>Pages{arrow("pages")}</button></th>
                <th><button className="th" onClick={() => sortBy("uploaded")}>Uploaded{arrow("uploaded")}</button></th>
              </tr></thead>
              <tbody>
                {items.map((d) => {
                  const active = d.status === "queued" || d.status === "processing";
                  const sub = d.invoice_count > 1 ? `${d.invoice_count} invoices`
                    : [d.supplier, d.invoice_number].filter(Boolean).join(" · ");
                  return (
                    <tr key={d.id} className={`rowin s-${statusClass(d.status)} ${sel.has(d.id) ? "picked" : ""}`}>
                      <td className="ck"><input type="checkbox" checked={sel.has(d.id)} onChange={() => toggle(d.id)} aria-label={`Select ${d.filename}`} /></td>
                      <td>
                        <Link href={`/documents/${d.id}`} className="filecell">
                          <FileIcon kind={kindOf(d.filename)} ext={extOf(d.filename)} />
                          <span><span className="fn">{d.filename}</span>
                            {d.error ? <span className="err small block">{shortError(d.error)}</span>
                              : sub ? <span className="small muted block">{sub}</span> : null}</span>
                        </Link>
                      </td>
                      <td className="num">{d.invoice_count > 1 ? <span className="muted">–</span> : d.amount !== null && d.amount !== undefined ? <b>{money(d.amount, d.currency)}</b> : <span className="muted">–</span>}</td>
                      <td>
                        <span className={`chip ${statusClass(d.status)}`}><i className="dot" />{d.status.replace("_", " ")}</span>
                        {active && <Stepper id={d.id} status={d.status} />}
                      </td>
                      <td><Issues list={d.issues} /></td>
                      <td>{d.page_count ?? "–"}</td>
                      <td className="small muted" title={new Date(d.uploaded_at).toLocaleString()}>{timeAgo(d.uploaded_at)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {data && data.total > PAGE && (
          <div className="pagebar">
            <span className="small muted">{from}–{Math.min((page + 1) * PAGE, data.total)} of {data.total}</span>
            <div className="row">
              <button className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>← Prev</button>
              <span className="small">Page {page + 1} / {pages}</span>
              <button className="secondary" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next →</button>
            </div>
          </div>
        )}
      </div>
      {confirm && (
        <div className="modal-back" onClick={() => setConfirm(false)}>
          <div className="confirm" role="alertdialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <h2>Delete {sel.size} document{sel.size === 1 ? "" : "s"}?</h2>
            <p className="muted">The uploaded file{sel.size === 1 ? "" : "s"}, extracted data, corrections and search entries are removed permanently. This cannot be undone.</p>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button className="secondary" autoFocus onClick={() => setConfirm(false)}>Cancel</button>
              <button className="danger" onClick={remove}>Delete permanently</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
