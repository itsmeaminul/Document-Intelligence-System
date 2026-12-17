"use client";
import { ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";

type Meta = { page: number; label: string | null; method: string; ocr_confidence: number | null; chars: number; matches?: number };
type Mode = "text" | "split" | "image";

const METHOD: Record<string, string> = { text_layer: "Text layer", ocr: "OCR", spreadsheet: "Sheet", failed: "Failed" };

function highlight(text: string, q: string): ReactNode[] {
  const term = q.trim();
  if (!term) return [text];
  const re = new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
  const out: ReactNode[] = [];
  let last = 0, i = 0, m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(<mark key={i++}>{m[0]}</mark>);
    last = m.index + m[0].length;
    if (m[0].length === 0) re.lastIndex++;
  }
  out.push(text.slice(last));
  return out;
}

/** Page numbers to show: first, last, and a window around the current page, with gaps as null. */
function windowed(cur: number, total: number): (number | null)[] {
  const keep = new Set([1, total, cur - 2, cur - 1, cur, cur + 1, cur + 2].filter((n) => n >= 1 && n <= total));
  const sorted = Array.from(keep).sort((a, b) => a - b);
  const out: (number | null)[] = [];
  sorted.forEach((n, i) => { if (i && n - sorted[i - 1] > 1) out.push(null); out.push(n); });
  return out;
}

export default function PageViewer({ docId, fileType, jump }: { docId: string; fileType: string; jump: { page: number; n: number } | null }) {
  const [metas, setMetas] = useState<Meta[]>([]);
  const [page, setPage] = useState(1);
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [dq, setDq] = useState("");
  const [mode, setMode] = useState<Mode>("text");
  const [size, setSize] = useState(13);
  const [wrap, setWrap] = useState(true);
  const [goto, setGoto] = useState("");
  const [copied, setCopied] = useState(false);
  const [imgState, setImgState] = useState<"loading" | "ok" | "error">("loading");
  const cache = useRef<Record<number, string>>({});
  const hasImage = fileType === "pdf" || fileType === "image";
  const total = metas.length;
  const meta = metas.find((m) => m.page === page);

  useEffect(() => { const t = setTimeout(() => setDq(q), 300); return () => clearTimeout(t); }, [q]);

  useEffect(() => {
    let stop = false;
    api(`documents/${docId}/pages${dq ? `?q=${encodeURIComponent(dq)}` : ""}`)
      .then((r) => { if (!stop) { setMetas(r.pages); setError(""); } })
      .catch((e) => !stop && setError(e.message));
    return () => { stop = true; };
  }, [docId, dq]);

  useEffect(() => { if (total && page > total) setPage(total); }, [total, page]);
  useEffect(() => { if (jump) setPage(jump.page); }, [jump]);

  useEffect(() => {
    if (!total) return;
    if (cache.current[page] !== undefined) { setText(cache.current[page]); return; }
    let stop = false;
    setText(null);
    api(`documents/${docId}/pages/${page}`)
      .then((r) => { cache.current[page] = r.text; if (!stop) setText(r.text); })
      .catch((e) => !stop && setError(e.message));
    return () => { stop = true; };
  }, [docId, page, total]);

  useEffect(() => { setImgState("loading"); }, [docId, page]);

  const go = useCallback((n: number) => setPage(Math.min(Math.max(1, n), Math.max(total, 1))), [total]);
  const matchPages = useMemo(() => metas.filter((m) => (m.matches || 0) > 0), [metas]);
  const nextMatch = () => { const n = matchPages.find((m) => m.page > page) || matchPages[0]; if (n) go(n.page); };

  function onKey(e: React.KeyboardEvent) {
    if ((e.target as HTMLElement).tagName === "INPUT") return;
    if (e.key === "ArrowLeft") { e.preventDefault(); go(page - 1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); go(page + 1); }
    else if (e.key === "Home") { e.preventDefault(); go(1); }
    else if (e.key === "End") { e.preventDefault(); go(total); }
  }

  async function copy() {
    if (text == null) return;
    await navigator.clipboard.writeText(text);
    setCopied(true); setTimeout(() => setCopied(false), 1200);
  }
  function downloadPage() {
    if (text == null) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    a.download = `page-${page}.txt`; a.click(); URL.revokeObjectURL(a.href);
  }

  const conf = meta?.ocr_confidence;
  const confCls = conf == null ? "" : conf >= 90 ? "ok" : conf >= 75 ? "warn" : "bad";
  const empty = text !== null && text.trim() === "";
  const matchesHere = dq && text ? (text.match(new RegExp(dq.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi")) || []).length : 0;
  const unit = fileType === "spreadsheet" ? "Sheet" : "Page";

  const textPane = (
    <div className="vtext-wrap">
      {text === null ? <div className="skeleton" style={{ height: 220 }} /> :
        empty ? (
          <div className="vempty">
            <b>No text found on this {unit.toLowerCase()}.</b>
            <div className="muted small">{meta?.method === "ocr" ? "It is probably blank or too faint/blurred for OCR to read." : "The page has no text."}</div>
          </div>
        ) : (
          <pre className="vtext" style={{ fontSize: size, whiteSpace: wrap ? "pre-wrap" : "pre" }}>{highlight(text, dq)}</pre>
        )}
    </div>
  );
  const imagePane = (
    <div className="vimg-wrap">
      {imgState === "loading" && <div className="skeleton" style={{ height: 220 }} />}
      {imgState === "error" && <div className="vempty muted">The original page could not be rendered.</div>}
      <img key={`${docId}-${page}`} className="vimg" alt={`Original ${unit.toLowerCase()} ${page}`}
        style={{ display: imgState === "ok" ? "block" : "none" }}
        src={`/api/proxy/documents/${docId}/pages/${page}/image`}
        onLoad={() => setImgState("ok")} onError={() => setImgState("error")} />
    </div>
  );

  if (error && !total) return <div className="card" id="viewer"><h2>Extracted text</h2><p className="err">{error}</p></div>;
  if (!total) return <div className="card" id="viewer"><h2>Extracted text</h2><div className="skeleton" style={{ height: 120 }} /></div>;

  return (
    <div className="card viewer" id="viewer" tabIndex={0} onKeyDown={onKey}>
      <div className="card-head">
        <h2>Extracted text <span className="muted small">· {total} {unit.toLowerCase()}{total === 1 ? "" : "s"}</span></h2>
        <div className="row">
          <a className="btn secondary" href={`/api/proxy/documents/${docId}/text`} download={`document-${docId.slice(0, 8)}.txt`}>⤓ All text</a>
        </div>
      </div>

      <div className="vbar">
        <div className="pager">
          <button className="secondary" disabled={page <= 1} onClick={() => go(1)} title="First (Home)">«</button>
          <button className="secondary" disabled={page <= 1} onClick={() => go(page - 1)} title="Previous (←)">‹ Prev</button>
          {windowed(page, total).map((n, i) => n === null
            ? <span key={`g${i}`} className="muted">…</span>
            : <button key={n} className={`pg ${n === page ? "cur" : ""} ${(metas[n - 1]?.matches || 0) > 0 ? "hit" : ""}`} onClick={() => go(n)}>{n}</button>)}
          <button className="secondary" disabled={page >= total} onClick={() => go(page + 1)} title="Next (→)">Next ›</button>
          <button className="secondary" disabled={page >= total} onClick={() => go(total)} title="Last (End)">»</button>
          <form className="goto" onSubmit={(e) => { e.preventDefault(); const n = parseInt(goto, 10); if (n) go(n); setGoto(""); }}>
            <input value={goto} onChange={(e) => setGoto(e.target.value.replace(/\D/g, ""))} placeholder={`Go to (1–${total})`} inputMode="numeric" />
          </form>
        </div>
      </div>

      <div className="vbar vtools">
        <div className="row">
          <span className="chip muted">{unit} {page} of {total}{meta?.label ? ` · ${meta.label}` : ""}</span>
          {meta && <span className="chip info">{METHOD[meta.method] || meta.method}</span>}
          {conf != null && <span className={`chip ${confCls}`} title="Mean OCR word confidence">OCR {Math.round(conf)}%</span>}
          {meta && <span className="chip muted">{meta.chars.toLocaleString()} chars</span>}
        </div>
        <div className="row">
          {hasImage && (
            <div className="seg">
              {(["text", "split", "image"] as Mode[]).map((m) => (
                <button key={m} className={mode === m ? "on" : ""} onClick={() => setMode(m)}>{m === "text" ? "Text" : m === "split" ? "Side by side" : "Original"}</button>
              ))}
            </div>
          )}
          <button className="secondary" onClick={() => setSize((s) => Math.max(10, s - 1))} title="Smaller text">A−</button>
          <button className="secondary" onClick={() => setSize((s) => Math.min(22, s + 1))} title="Larger text">A+</button>
          <button className="secondary" onClick={() => setWrap(!wrap)}>{wrap ? "No wrap" : "Wrap"}</button>
          <button className="secondary" onClick={copy} disabled={!text}>{copied ? "Copied ✓" : "Copy"}</button>
          <button className="secondary" onClick={downloadPage} disabled={!text}>⤓ Page</button>
        </div>
      </div>

      <div className="vsearch">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find in this document…" />
        {dq && (
          <span className="small muted">
            {matchPages.length ? `${matchPages.reduce((a, m) => a + (m.matches || 0), 0)} match(es) on ${matchPages.length} ${unit.toLowerCase()}(s)` : "no matches"}
            {matchesHere > 0 && ` · ${matchesHere} here`}
          </span>
        )}
        {matchPages.length > 0 && <button className="secondary" onClick={nextMatch}>Next match ›</button>}
        {q && <button className="secondary" onClick={() => setQ("")}>Clear</button>}
      </div>
      {matchPages.length > 0 && (
        <div className="hits">
          {matchPages.slice(0, 20).map((m) => (
            <button key={m.page} className={`chipbtn ${m.page === page ? "on" : ""}`} onClick={() => go(m.page)}>{m.page} <i>×{m.matches}</i></button>
          ))}
          {matchPages.length > 20 && <span className="small muted">+{matchPages.length - 20} more</span>}
        </div>
      )}

      {error && <p className="err small">{error}</p>}
      <div className={`vbody ${mode === "split" && hasImage ? "split" : ""}`}>
        {(mode === "text" || !hasImage) && textPane}
        {mode === "image" && hasImage && imagePane}
        {mode === "split" && hasImage && <>{imagePane}{textPane}</>}
      </div>
      <div className="small muted" style={{ marginTop: 8 }}>Tip: click here, then use ← / → to change {unit.toLowerCase()}, Home / End for first / last.</div>
    </div>
  );
}
