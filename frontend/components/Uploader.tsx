"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ALLOWED, MAX_MB, extOf, humanSize, kindOf, shortError } from "@/lib/format";
import FileIcon from "./FileIcon";
import PreviewModal from "./PreviewModal";

type Staged = {
  key: string; file: File; url: string;
  state: "ready" | "uploading" | "queued" | "error";
  error?: string; progress: number;
};

function xhrUpload(files: File[], onProgress: (p: number) => void): Promise<any> {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    const x = new XMLHttpRequest();
    x.open("POST", "/api/proxy/documents");
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      try {
        const b = JSON.parse(x.responseText);
        if (x.status < 300) resolve(b);
        else reject(new Error(typeof b.detail === "string" ? b.detail : `Upload failed (${x.status})`));
      } catch { reject(new Error(`Upload failed (${x.status})`)); }
    };
    x.onerror = () => reject(new Error("Network error"));
    x.send(fd);
  });
}

export default function Uploader({ onUploaded }: { onUploaded: () => void }) {
  const [items, setItems] = useState<Staged[]>([]);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<Staged | null>(null);
  const [summary, setSummary] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const urls = useRef<string[]>([]);

  useEffect(() => () => urls.current.forEach(URL.revokeObjectURL), []);

  const add = useCallback((list: FileList | File[]) => {
    setSummary("");
    setItems((cur) => {
      const have = new Set(cur.map((c) => `${c.file.name}|${c.file.size}`));
      const next: Staged[] = [];
      for (const f of Array.from(list)) {
        const id = `${f.name}|${f.size}`;
        if (have.has(id)) continue;          // same file picked twice
        have.add(id);
        const url = URL.createObjectURL(f);
        urls.current.push(url);
        let error: string | undefined;
        if (!ALLOWED.includes(extOf(f.name))) error = "Unsupported file type";
        else if (f.size === 0) error = "File is empty";
        else if (f.size > MAX_MB * 1024 * 1024) error = `Too large (max ${MAX_MB} MB)`;
        next.push({ key: `${id}|${Math.random()}`, file: f, url, state: error ? "error" : "ready", error, progress: 0 });
      }
      return [...cur, ...next];
    });
  }, []);

  const remove = (key: string) => setItems((cur) => cur.filter((c) => c.key !== key));
  const patch = (keys: string[], p: Partial<Staged>) =>
    setItems((cur) => cur.map((c) => (keys.includes(c.key) ? { ...c, ...p } : c)));

  const ready = items.filter((i) => i.state === "ready");
  const failed = items.filter((i) => i.state === "error");

  async function upload() {
    const todo = items.filter((i) => i.state === "ready" || (i.state === "error" && !i.error?.startsWith("Unsupported") &&
      !i.error?.startsWith("Too large") && i.error !== "File is empty"));
    if (!todo.length) return;
    setBusy(true); setSummary("");
    let ok = 0, bad = 0;
    for (let i = 0; i < todo.length; i += 5) {
      const batch = todo.slice(i, i + 5);
      const keys = batch.map((b) => b.key);
      patch(keys, { state: "uploading", progress: 0, error: undefined });
      try {
        const r = await xhrUpload(batch.map((b) => b.file), (p) => patch(keys, { progress: p }));
        r.results.forEach((res: any, j: number) => {
          if (res.accepted) { ok++; patch([batch[j].key], { state: "queued", progress: 1 }); }
          else { bad++; patch([batch[j].key], { state: "error", error: shortError(res.error) }); }
        });
      } catch (e: any) {
        bad += batch.length;
        patch(keys, { state: "error", error: shortError(e.message) });
      }
    }
    setBusy(false);
    setSummary(`${ok} uploaded${bad ? `, ${bad} failed` : ""}`);
    onUploaded();
    // successful cards disappear after a moment; failed ones stay so the reason can be read
    setTimeout(() => setItems((cur) => cur.filter((c) => c.state !== "queued")), 1800);
  }

  return (
    <div className="card up">
      <div
        className={`dropzone ${over ? "over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); add(e.dataTransfer.files); }}
        onClick={() => input.current?.click()}
      >
        <div className="dz-icon">⬆</div>
        <div><b>Drop documents here</b> or <span className="link">browse</span></div>
        <div className="small muted">PDF · JPG · PNG · TIFF · XLSX · XLS · CSV &nbsp;—&nbsp; up to {MAX_MB} MB each</div>
        <input ref={input} type="file" multiple hidden accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv"
          onChange={(e) => { if (e.target.files) add(e.target.files); e.target.value = ""; }} />
      </div>

      {items.length > 0 && (
        <>
          <div className="stage-head">
            <div><b>{items.length}</b> selected
              {failed.length > 0 && <span className="err"> · {failed.length} with problems</span>}</div>
            <div className="row">
              <button className="secondary" disabled={busy} onClick={() => setItems([])}>Clear all</button>
              <button disabled={busy || (!ready.length && !failed.some((f) => f.error && !/Unsupported|Too large|empty/.test(f.error)))} onClick={upload}>
                {busy ? "Uploading…" : `Upload ${ready.length || ""} file${ready.length === 1 ? "" : "s"}`}
              </button>
            </div>
          </div>
          <div className="filegrid">
            {items.map((it) => {
              const kind = kindOf(it.file.name);
              const img = ["jpg", "jpeg", "png"].includes(extOf(it.file.name));
              return (
                <div key={it.key} className={`fcard ${it.state}`}>
                  <button className="x" title="Remove" onClick={() => remove(it.key)} disabled={it.state === "uploading"}>✕</button>
                  <div className="thumb" onClick={() => setPreview(it)} title="Click to preview">
                    {img ? <img src={it.url} alt="" /> : <FileIcon kind={kind} ext={extOf(it.file.name)} />}
                    <span className="eye">Preview</span>
                  </div>
                  <div className="fname" title={it.file.name}>{it.file.name}</div>
                  <div className="small muted">{humanSize(it.file.size)}</div>
                  {it.state === "uploading" && <div className="bar"><i style={{ width: `${Math.round(it.progress * 100)}%` }} /></div>}
                  {it.state === "queued" && <div className="pill ok">✓ Queued</div>}
                  {it.state === "error" && <div className="pill bad" title={it.error}>✕ {it.error}</div>}
                </div>
              );
            })}
          </div>
        </>
      )}
      {summary && <div className={`toast ${summary.includes("failed") ? "warn" : "ok"}`}>{summary}</div>}
      {preview && <PreviewModal file={preview.file} url={preview.url} onClose={() => setPreview(null)} />}
    </div>
  );
}
