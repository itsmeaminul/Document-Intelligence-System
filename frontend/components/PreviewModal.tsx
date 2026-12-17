"use client";
import { useEffect, useState } from "react";
import { extOf, humanSize, kindOf } from "@/lib/format";
import FileIcon from "./FileIcon";

export default function PreviewModal({ file, url, onClose }: { file: File; url: string; onClose: () => void }) {
  const kind = kindOf(file.name);
  const ext = extOf(file.name);
  const [rows, setRows] = useState<string[][] | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    if (ext !== "csv") return;
    file.slice(0, 20000).text().then((t) =>
      setRows(t.split(/\r?\n/).filter(Boolean).slice(0, 12).map((l) => l.split(",").slice(0, 10))));
  }, [file, ext]);

  const browserImage = ["jpg", "jpeg", "png"].includes(ext);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div><b>{file.name}</b><div className="small muted">{humanSize(file.size)} · {ext.toUpperCase()}</div></div>
          <button className="secondary" onClick={onClose}>Close</button>
        </div>
        <div className="modal-body">
          {kind === "pdf" && <iframe src={url} title={file.name} />}
          {browserImage && <img src={url} alt={file.name} />}
          {ext === "csv" && rows && (
            <div className="csv-wrap"><table><tbody>
              {rows.map((r, i) => <tr key={i}>{r.map((c, j) => i === 0 ? <th key={j}>{c}</th> : <td key={j}>{c}</td>)}</tr>)}
            </tbody></table><p className="small muted">First {rows.length} rows</p></div>
          )}
          {!(kind === "pdf" || browserImage || ext === "csv") && (
            <div className="no-preview">
              <FileIcon kind={kind} ext={ext} />
              <p>This browser cannot preview .{ext} files.</p>
              <p className="small muted">The file will still be processed normally after upload.</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
