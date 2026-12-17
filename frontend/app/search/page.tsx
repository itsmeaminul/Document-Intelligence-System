"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import FileIcon from "@/components/FileIcon";
import { api, statusClass } from "@/lib/api";
import { extOf, kindOf, money, shortError, statusLabel } from "@/lib/format";

const MODES: [string, string, string][] = [
  ["hybrid", "Smart", "Exact words and similar meaning together (recommended)"],
  ["keyword", "Exact words", "Only documents that contain your words, tolerant of typos in names"],
  ["semantic", "By meaning", "Documents about the same thing, even with different words"],
];
const HOW: Record<string, string> = {
  keyword: "Exact", name: "Name match", prefix: "Word start", similar: "Similar spelling", semantic: "Similar meaning",
};
const EXAMPLES = ["office chair", "INV-2025-00001", "brake cables", "invoice for computer hardware"];

const esc = (w: string) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Marks every word of the query (and words that start with it: "brak" -> brake) inside plain text. */
function Marked({ text, words }: { text: string; words: string[] }) {
  if (!words.length || !text) return <>{text}</>;
  const re = new RegExp(`(?<![\\p{L}\\p{N}])(${words.map(esc).join("|")})[\\p{L}\\p{N}]*`, "giu");
  const out: React.ReactNode[] = [];
  let last = 0, m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(<mark key={m.index}>{m[0]}</mark>);
    last = m.index + m[0].length;
    if (!m[0].length) re.lastIndex++;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}

/** The server marks its matches with <b>…</b>; the query words are marked too. Never injects HTML. */
function Snippet({ text, words }: { text: string; words: string[] }) {
  let t = (text || "").replace(/\s+/g, " ").trim();
  let at = t.indexOf("<b>");
  if (at < 0 && words.length) {                              // no server marks (meaning match): find a query word
    const m = new RegExp(`(?<![\\p{L}\\p{N}])(${words.map(esc).join("|")})`, "iu").exec(t);
    at = m ? m.index : -1;
  }
  if (at > 50) t = "… " + t.slice(at - 40);                 // start near the first match so a 2-line preview shows it
  const parts = t.split(/(<b>[\s\S]*?<\/b>)/g);
  return (
    <p className="snip">
      {parts.map((p, i) => /^<b>[\s\S]*<\/b>$/.test(p)
        ? <mark key={i}>{p.slice(3, -4)}</mark>
        : <Marked key={i} text={p.replace(/<\/?b>/g, "")} words={words} />)}
    </p>
  );
}

export default function Search() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [supplier, setSupplier] = useState("");
  const [currency, setCurrency] = useState("");
  const [status, setStatus] = useState("");
  const [minTotal, setMinTotal] = useState("");
  const [maxTotal, setMaxTotal] = useState("");
  const [open, setOpen] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [ms, setMs] = useState(0);
  const seq = useRef(0);
  const ready = useRef(false);

  // restore ?q= on first load (shareable links)
  useEffect(() => {
    const u = new URLSearchParams(window.location.search);
    if (u.get("q")) setQ(u.get("q")!);
    if (u.get("mode") && MODES.some((m) => m[0] === u.get("mode"))) setMode(u.get("mode")!);
    ready.current = true;
  }, []);

  const run = useCallback(async () => {
    const term = q.trim();
    if (!term) { setRes(null); setError(""); return; }
    const mine = ++seq.current;                       // ignore answers that arrive after a newer query
    setLoading(true); setError("");
    const p = new URLSearchParams({ q: term, mode, limit: "30" });
    if (supplier.trim()) p.set("supplier", supplier.trim());
    if (currency.trim()) p.set("currency", currency.trim());
    if (status) p.set("status", status);
    if (minTotal) p.set("min_total", minTotal);
    if (maxTotal) p.set("max_total", maxTotal);
    const t0 = performance.now();
    try {
      const r = await api(`search?${p}`);
      if (mine !== seq.current) return;
      setRes(r); setMs(Math.round(performance.now() - t0));
    } catch (e: any) {
      if (mine !== seq.current) return;
      setError(shortError(e.message)); setRes(null);
    }
    if (mine === seq.current) setLoading(false);
  }, [q, mode, supplier, currency, status, minTotal, maxTotal]);

  // search as you type
  useEffect(() => {
    if (!ready.current) return;
    const t = setTimeout(() => {
      const u = new URLSearchParams(); if (q.trim()) { u.set("q", q.trim()); u.set("mode", mode); }
      window.history.replaceState(null, "", u.toString() ? `?${u}` : window.location.pathname);
      run();
    }, 350);
    return () => clearTimeout(t);
  }, [run, q, mode]);

  const words: string[] = Array.from(new Set<string>(String(res?.query || "").match(/[\p{L}\p{N}]{2,}/gu) || [])).sort((a, b) => b.length - a.length);
  const filters = [supplier, currency, status, minTotal, maxTotal].filter(Boolean).length;
  const clearFilters = () => { setSupplier(""); setCurrency(""); setStatus(""); setMinTotal(""); setMaxTotal(""); };

  return (
    <>
      <section className="hero">
        <h1>Search</h1>
        <p>Find an invoice by supplier, invoice number, an amount, a product, or just describe it.</p>
      </section>

      <div className="card searchcard">
        <div className="bigsearch">
          <span className="mag">🔍</span>
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search documents"
            placeholder="Supplier, invoice number, product, or describe what you need…" />
          {q && <button className="secondary clear" aria-label="Clear search" onClick={() => setQ("")}>✕</button>}
        </div>
        <div className="row" style={{ justifyContent: "space-between", marginTop: 12 }}>
          <div className="seg" role="group" aria-label="Search type">
            {MODES.map(([k, label, tip]) => (
              <button key={k} className={mode === k ? "on" : ""} title={tip} onClick={() => setMode(k)}>{label}</button>
            ))}
          </div>
          <button className="secondary" onClick={() => setOpen(!open)} aria-expanded={open}>
            ⚙ Filters{filters ? ` (${filters})` : ""} {open ? "▴" : "▾"}</button>
        </div>
        {open && (
          <div className="filters">
            <label>Supplier<input placeholder="contains…" value={supplier} onChange={(e) => setSupplier(e.target.value)} /></label>
            <label>Currency<input placeholder="USD" maxLength={3} value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} /></label>
            <label>Status
              <select value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">Any</option><option value="completed">Completed</option><option value="needs_review">Needs review</option>
              </select></label>
            <label>Min total<input type="number" min="0" value={minTotal} onChange={(e) => setMinTotal(e.target.value)} /></label>
            <label>Max total<input type="number" min="0" value={maxTotal} onChange={(e) => setMaxTotal(e.target.value)} /></label>
            {filters > 0 && <button className="secondary" onClick={clearFilters}>Clear filters</button>}
          </div>
        )}
      </div>

      {error && <div className="toast bad">{error}</div>}

      {!q.trim() && !res && (
        <div className="card empty">
          <div className="empty-ic">🔎</div>
          <b>What are you looking for?</b>
          <div className="muted">Results appear as you type. Try one of these:</div>
          <div className="row" style={{ justifyContent: "center", marginTop: 12 }}>
            {EXAMPLES.map((x) => <button key={x} className="secondary exbtn" onClick={() => setQ(x)}>{x}</button>)}
          </div>
        </div>
      )}

      {q.trim() && loading && !res && <div className="skeleton-list">{[0, 1, 2].map((i) => <div key={i} className="skeleton" style={{ height: 84 }} />)}</div>}

      {q.trim() && res && (
        <>
          <div className="small muted resmeta">
            {res.count === 0 ? "No results" : `${res.count} result${res.count === 1 ? "" : "s"}`} for “{res.query}” · {ms} ms{loading ? " · updating…" : ""}
          </div>
          {res.count === 0 ? (
            <div className="card empty">
              <div className="empty-ic">🫥</div>
              <b>Nothing matches “{res.query}”</b>
              <div className="muted">Check the spelling, try fewer words{filters ? ", or clear the filters" : ""}.
                {mode !== "hybrid" && <> The <a href="#" onClick={(e) => { e.preventDefault(); setMode("hybrid"); }}>Smart</a> mode also looks for similar meaning.</>}</div>
            </div>
          ) : (
            <div className="results">
              {res.results.map((r: any) => (
                <Link key={r.id} href={`/documents/${r.id}`} className="hit card">
                  <FileIcon kind={kindOf(r.filename)} ext={extOf(r.filename)} />
                  <div className="hitbody">
                    <div className="hittop">
                      <b className="fn">{r.filename}</b>
                      <span className={`chip ${statusClass(r.status)}`}><i className="dot" />{statusLabel(r.status)}</span>
                    </div>
                    <div className="small muted">
                      {r.invoice_count > 1 ? `${r.invoice_count} invoices`
                        : <>
                          {r.supplier && (r.matched_by.includes("similar") && r.snippet?.startsWith("Supplier:")
                            ? <mark>{r.supplier}</mark> : <Marked text={r.supplier} words={words} />)}
                          {r.supplier && r.invoice_number ? " · " : ""}
                          {r.invoice_number && <Marked text={r.invoice_number} words={words} />}
                          {r.amount != null ? <> · <Marked text={money(r.amount, r.currency)} words={words} /></> : null}
                        </>}
                    </div>
                    <Snippet text={r.snippet} words={words} />
                    <div className="how">{r.matched_by.map((m: string) => <span key={m} className={`badge b-${m}`}>{HOW[m] || m}</span>)}</div>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </>
      )}
    </>
  );
}
