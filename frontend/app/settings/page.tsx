"use client";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";

type Prov = { id: string; label: string; needs_key: boolean; needs_url: boolean; local: boolean; default_model: string; default_url: string; default_has_key: boolean };

const HINT: Record<string, string> = {
  gemini: "Free key from Google AI Studio. Example model: gemini-3.5-flash-lite.",
  openai: "Works with any OpenAI-compatible server. Examples: https://api.openai.com/v1 · https://api.groq.com/openai/v1 · https://openrouter.ai/api/v1 · LM Studio http://host.docker.internal:1234/v1",
  anthropic: "Claude API key from console.anthropic.com. Example model: claude-haiku-4-5.",
  ollama: "Runs on your machine. From inside Docker use http://host.docker.internal:11434 (not localhost).",
  rules: "No LLM is called. Missing fields stay empty and are flagged for review.",
};

export default function Settings() {
  const [data, setData] = useState<any>(null);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [test, setTest] = useState<any>(null);

  const apply = useCallback((d: any) => {
    setData(d);
    const o = d.override;
    setProvider(o?.provider || d.effective.provider);
    setModel(o?.model || "");
    setBaseUrl(o?.base_url || "");
    setApiKey(""); setClearKey(false);
  }, []);

  useEffect(() => { api("settings/llm").then(apply).catch((e) => setMsg({ ok: false, text: e.message })); }, [apply]);

  if (!data) return <><h1>Settings</h1>{msg ? <p className="err">{msg.text}</p> : <div className="skeleton" style={{ height: 160 }} />}</>;

  const provs: Prov[] = data.providers;
  const cur = provs.find((p) => p.id === provider)!;
  const eff = data.effective;
  const effLabel = provs.find((p) => p.id === eff.provider)?.label || eff.provider;
  const saved = data.override?.has_key && data.override?.provider === provider;
  const showKey = cur.needs_key || provider === "openai";
  const cloud = !cur.local && !(provider === "openai" && /localhost|127\.0\.0\.1|host\.docker\.internal|192\.168\./.test(baseUrl || cur.default_url));

  async function run<T>(name: string, fn: () => Promise<T>, okText?: string) {
    setBusy(name); setMsg(null); setTest(null);
    try { const r = await fn(); if (okText) setMsg({ ok: true, text: okText }); return r; }
    catch (e: any) { setMsg({ ok: false, text: e.message }); }
    finally { setBusy(""); }
  }
  const save = () => run("save", async () => {
    const d = await api("settings/llm", { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, model, base_url: baseUrl, api_key: apiKey || null, clear_api_key: clearKey }) });
    apply(d);
  }, "Saved. New documents will use these settings.");
  const reset = () => run("reset", async () => { apply(await api("settings/llm", { method: "DELETE" })); }, "Back to the defaults from .env.");
  const runTest = async () => { const r: any = await run("test", () => api("settings/llm/test", { method: "POST" })); if (r) setTest(r); };

  return (
    <>
      <h1>Settings</h1>
      <p className="muted">Choose which LLM fills fields the rules could not find. Anything you set here overrides the defaults in <code>.env</code>; reset to go back.</p>

      <div className="card">
        <div className="card-head"><h2>LLM provider</h2>
          <span className={`chip ${data.effective.uses_override ? "info" : "muted"}`} style={{ textTransform: "none" }}>{data.effective.uses_override ? "using your override" : "using .env defaults"}</span></div>

        <div className="setnow">
          <div><span className="muted small">Active now</span><div><b>{effLabel}</b>{eff.provider !== "rules" && <> · <code>{eff.model}</code></>}</div></div>
          {eff.provider !== "rules" && <div><span className="muted small">API key</span>
            <div>{eff.has_key ? (eff.key_source === "override" ? `saved ${eff.key_hint || ""}` : "from .env") : <span className="warn-t">not set</span>}</div></div>}
          <div><span className="muted small">Default (.env)</span>
            <div>{provs.find((p) => p.id === data.default.provider)?.label.split(" (")[0]} {data.default.provider !== "rules" && <>· <code>{data.default.model}</code></>}</div></div>
        </div>

        <div className="setform">
          <label>Provider
            <select value={provider} onChange={(e) => { setProvider(e.target.value); setModel(""); setBaseUrl(""); setApiKey(""); setClearKey(false); setTest(null); }}>
              {provs.map((p) => <option key={p.id} value={p.id}>{p.label}{p.id === data.default.provider ? "  — default" : ""}</option>)}
            </select>
          </label>
          <p className="muted small" style={{ margin: "-4px 0 6px" }}>{HINT[provider]}</p>

          {provider !== "rules" && <>
            <label>Model
              <input value={model} onChange={(e) => setModel(e.target.value)} placeholder={cur.default_model || "model name"} />
              <span className="small muted">Leave empty to use the default ({cur.default_model || "none"}).</span>
            </label>
            {cur.needs_url && (
              <label>Base URL
                <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder={cur.default_url} />
                <span className="small muted">Leave empty to use {cur.default_url}.</span>
              </label>)}
            {showKey && (
              <label>API key
                <input type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)}
                  placeholder={saved ? `saved ${data.effective.key_hint || ""} — leave empty to keep` : cur.default_has_key ? "using the key from .env — type to replace" : cur.needs_key ? "paste your API key" : "optional"} />
                <span className="small muted">Stored encrypted on the server and never shown again. {data.encryption === "none" && <b className="err">Set SETTINGS_SECRET or API_KEY in .env first.</b>}</span>
                {saved && <span className="small"><label style={{ display: "inline-flex", gap: 6, alignItems: "center" }}><input type="checkbox" style={{ width: "auto" }} checked={clearKey} onChange={(e) => setClearKey(e.target.checked)} /> remove the saved key</label></span>}
              </label>)}
            {cloud && <div className="notice">⚠ Invoice text is sent to this provider. Pick Ollama or a local OpenAI-compatible server to keep documents on your machine.</div>}
          </>}

          <div className="row" style={{ marginTop: 8 }}>
            <button onClick={save} disabled={!!busy}>{busy === "save" ? "Saving…" : "Save"}</button>
            <button className="secondary" onClick={runTest} disabled={!!busy}>{busy === "test" ? "Testing…" : "Test connection"}</button>
            <button className="secondary" onClick={reset} disabled={!!busy || !data.override}>Reset to default</button>
          </div>
          {msg && <p className={msg.ok ? "okmsg" : "err"} style={{ margin: "10px 0 0" }}>{msg.text}</p>}
          {test && (
            <div className={`testres ${test.ok ? "good" : "badr"}`}>
              {test.ok ? <>
                <b>✓ Connected</b>{test.ms != null && <> in {test.ms} ms</>}{test.provider !== "rules" && <> · {test.provider} / <code>{test.model}</code></>}
                {test.message && <div>{test.message}</div>}
                {test.sample_result && <div className="small">Sample invoice → {JSON.stringify(test.sample_result)} {test.looks_right ? "" : "(unexpected result: check the model)"}</div>}
              </> : <><b>✕ Failed</b>{test.ms != null && <> after {test.ms} ms</>}<div className="small">{test.error}</div></>}
            </div>)}
          <p className="small muted" style={{ marginBottom: 0 }}>Test connection checks the <b>saved</b> settings. Save first. Settings apply to the next document processed; running jobs keep what they started with.</p>
        </div>
      </div>
    </>
  );
}
