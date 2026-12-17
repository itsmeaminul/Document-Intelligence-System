"use client";
import { useEffect, useRef, useState } from "react";

const MIN = 0.5, MAX = 4, STEP = 0.25;

/** The original page, kept next to the form so a reviewer can compare without scrolling. Zoom + drag to pan. */
export default function OriginalPane({ docId, fileType, pageCount, page, onPage }: {
  docId: string; fileType: string; pageCount: number; page: number; onPage: (p: number) => void;
}) {
  const [state, setState] = useState<"loading" | "ok" | "err">("loading");
  const [goto, setGoto] = useState("");
  const [zoom, setZoom] = useState(1);
  const body = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; l: number; t: number } | null>(null);
  const [grabbing, setGrabbing] = useState(false);

  useEffect(() => setState("loading"), [docId, page]);
  useEffect(() => setZoom(1), [docId]);

  const src = `/api/proxy/documents/${docId}/pages/${page}/image`;
  const go = (p: number) => onPage(Math.min(Math.max(1, p), pageCount));
  const clamp = (z: number) => Math.min(MAX, Math.max(MIN, Math.round(z * 100) / 100));

  // Ctrl/Cmd + wheel zooms the page instead of the whole browser (needs a non-passive listener).
  useEffect(() => {
    const el = body.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      setZoom((z) => clamp(z + (e.deltaY < 0 ? STEP : -STEP)));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  function down(e: React.MouseEvent) {
    const el = body.current;
    if (!el || zoom <= 1) return;
    drag.current = { x: e.clientX, y: e.clientY, l: el.scrollLeft, t: el.scrollTop };
    setGrabbing(true);
  }
  function move(e: React.MouseEvent) {
    const d = drag.current, el = body.current;
    if (!d || !el) return;
    el.scrollLeft = d.l - (e.clientX - d.x);
    el.scrollTop = d.t - (e.clientY - d.y);
  }
  const up = () => { drag.current = null; setGrabbing(false); };

  return (
    <div className="panecol">
      <aside className="pane card">
        <div className="pane-head">
          <b>Original</b>
          <div className="pager">
            <button className="secondary" disabled={page <= 1} onClick={() => go(page - 1)} aria-label="Previous page">‹</button>
            <span className="small">Page {page} / {pageCount}</span>
            <button className="secondary" disabled={page >= pageCount} onClick={() => go(page + 1)} aria-label="Next page">›</button>
            {pageCount > 5 && (
              <form onSubmit={(e) => { e.preventDefault(); const n = parseInt(goto, 10); if (n) go(n); setGoto(""); }}>
                <input className="gopage" value={goto} onChange={(e) => setGoto(e.target.value.replace(/\D/g, ""))} placeholder="Go to" aria-label="Go to page" />
              </form>
            )}
          </div>
        </div>

        <div className="zoombar" role="group" aria-label="Zoom">
          <button className="secondary" onClick={() => setZoom(clamp(zoom - STEP))} disabled={zoom <= MIN} aria-label="Zoom out" title="Zoom out">−</button>
          <button className="secondary zval" onClick={() => setZoom(1)} title="Reset to fit width">{Math.round(zoom * 100)}%</button>
          <button className="secondary" onClick={() => setZoom(clamp(zoom + STEP))} disabled={zoom >= MAX} aria-label="Zoom in" title="Zoom in">+</button>
          <button className="secondary" onClick={() => setZoom(1)} disabled={zoom === 1}>Fit</button>
          <span className="small muted zhint">{zoom > 1 ? "Drag to move" : "Ctrl + scroll to zoom"}</span>
          {state === "ok" && <a className="small zopen" href={src} target="_blank" rel="noreferrer">Open full size ↗</a>}
        </div>

        <div ref={body} className={`pane-body ${zoom > 1 ? (grabbing ? "grabbing" : "grab") : ""}`}
          onMouseDown={down} onMouseMove={move} onMouseUp={up} onMouseLeave={up}
          onDoubleClick={() => setZoom(zoom === 1 ? 2 : 1)}>
          {state === "loading" && <div className="skeleton" style={{ height: 320 }} />}
          {state === "err" && <div className="vempty">Preview not available for this {fileType === "pdf" ? "page" : "file"}.</div>}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img key={src} src={src} alt={`Page ${page} of the original document`} className="vimg" draggable={false}
            style={{ display: state === "ok" ? "block" : "none", width: `${zoom * 100}%`, maxWidth: "none" }}
            onLoad={() => setState("ok")} onError={() => setState("err")} />
        </div>
      </aside>
    </div>
  );
}
