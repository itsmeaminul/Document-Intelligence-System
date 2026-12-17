"use client";
import Link from "next/link";
import { useState } from "react";
import { api, statusClass } from "@/lib/api";

export default function Search() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [supplier, setSupplier] = useState("");
  const [currency, setCurrency] = useState("");
  const [minTotal, setMinTotal] = useState("");
  const [maxTotal, setMaxTotal] = useState("");
  const [res, setRes] = useState<any>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function run(e: React.FormEvent) {
    e.preventDefault();
    if (!q.trim()) return;
    setLoading(true); setError("");
    const p = new URLSearchParams({ q, mode });
    if (supplier) p.set("supplier", supplier);
    if (currency) p.set("currency", currency);
    if (minTotal) p.set("min_total", minTotal);
    if (maxTotal) p.set("max_total", maxTotal);
    try { setRes(await api(`search?${p}`)); } catch (e: any) { setError(e.message); setRes(null); }
    setLoading(false);
  }

  return (
    <>
      <h1>Search</h1>
      <form className="card" onSubmit={run}>
        <div className="row">
          <input style={{ flex: 1 }} placeholder="Search text, invoice number, supplier… (English or বাংলা)" value={q} onChange={(e) => setQ(e.target.value)} />
          <select value={mode} onChange={(e) => setMode(e.target.value)} style={{ width: 130 }}>
            <option value="hybrid">hybrid</option><option value="keyword">keyword</option><option value="semantic">semantic</option>
          </select>
          <button disabled={loading}>Search</button>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <input placeholder="supplier contains" value={supplier} onChange={(e) => setSupplier(e.target.value)} style={{ width: 180 }} />
          <input placeholder="currency (USD)" value={currency} onChange={(e) => setCurrency(e.target.value)} style={{ width: 130 }} />
          <input placeholder="min total" type="number" value={minTotal} onChange={(e) => setMinTotal(e.target.value)} style={{ width: 130 }} />
          <input placeholder="max total" type="number" value={maxTotal} onChange={(e) => setMaxTotal(e.target.value)} style={{ width: 130 }} />
        </div>
      </form>
      {error && <p className="err">{error}</p>}
      {res && (
        <div className="card">
          <h2>{res.count} result(s)</h2>
          <table>
            <thead><tr><th>Document</th><th>Status</th><th>Matched by</th><th>Snippet</th></tr></thead>
            <tbody>
              {res.results.map((r: any) => (
                <tr key={r.id}>
                  <td><Link href={`/documents/${r.id}`}>{r.filename}</Link></td>
                  <td><span className={`chip ${statusClass(r.status)}`}>{r.status}</span></td>
                  <td className="small">{r.matched_by.join(", ")}</td>
                  <td className="small muted" dangerouslySetInnerHTML={{ __html: escapeSnippet(r.snippet || "") }} />
                </tr>
              ))}
              {!res.results.length && <tr><td colSpan={4} className="muted">No matches.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

// Postgres ts_headline wraps hits in <b>…</b>. Escape everything, then restore only those tags.
function escapeSnippet(s: string) {
  const esc = s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return esc.replace(/&lt;b&gt;/g, "<b>").replace(/&lt;\/b&gt;/g, "</b>");
}
