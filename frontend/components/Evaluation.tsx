"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Summary = Record<string, any>;
type Run = { id: string; status: string; error?: string; dataset_version: string; config: any; summary?: Summary; started_at: string;
  items?: { case_id: string; mode: string; metrics: any; output: any }[] };
const METRICS = ["recall", "precision", "mrr", "ndcg", "hit", "abstention_correct", "gate_abstention_correct", "citation_precision", "answer_match"];
const fmt = (v: any) => (v === null || v === undefined ? "—" : typeof v === "number" ? v.toFixed(3) : String(v));

export default function Evaluation({ wsId }: { wsId: string }) {
  const [datasets, setDatasets] = useState<{ name: string; cases: number }[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [run, setRun] = useState<Run | null>(null);
  const [cfg, setCfg] = useState({ dataset: "", modes: ["dense", "hybrid"], top_k: 8, split: "", generate: false });
  const [err, setErr] = useState("");

  const loadRuns = () => api<Run[]>(`/api/v1/workspaces/${wsId}/evaluations`).then(setRuns).catch((e) => setErr(e.message));
  useEffect(() => {
    api("/api/v1/evaluations/datasets").then((d) => { setDatasets(d); if (d[0]) setCfg((c) => ({ ...c, dataset: d[0].name })); });
    loadRuns();
  }, [wsId]);
  const openRun = (id: string) => api<Run>(`/api/v1/evaluations/runs/${id}`).then(setRun);
  useEffect(() => {
    if (!run || !["queued", "running"].includes(run.status)) return;
    const t = setInterval(() => openRun(run.id).then(loadRuns).catch((e) => setErr(e.message)), 3000);
    return () => clearInterval(t);
  }, [run?.id, run?.status]);

  const start = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr("");
    try {
      const r = await api(`/api/v1/evaluations/runs`, { body: { workspace_id: wsId, ...cfg, split: cfg.split || null } });
      await openRun(r.id);
      loadRuns();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const toggle = (m: string) => setCfg((c) => ({ ...c, modes: c.modes.includes(m) ? c.modes.filter((x) => x !== m) : [...c.modes, m] }));

  return (
    <div className="stack">
      <form className="panel row" onSubmit={start}>
        <label>Dataset
          <select value={cfg.dataset} onChange={(e) => setCfg({ ...cfg, dataset: e.target.value })}>
            {datasets.map((d) => <option key={d.name} value={d.name}>{d.name} ({d.cases})</option>)}
          </select>
        </label>
        <label>Split
          <select value={cfg.split} onChange={(e) => setCfg({ ...cfg, split: e.target.value })}>
            <option value="">all</option><option value="dev">dev</option><option value="test">test (held out)</option>
          </select>
        </label>
        <label>Top K<input type="number" min={1} max={50} value={cfg.top_k} onChange={(e) => setCfg({ ...cfg, top_k: +e.target.value })} style={{ width: 70 }} /></label>
        <fieldset className="row" style={{ border: 0, padding: 0 }}>
          <legend className="muted" style={{ fontSize: ".85rem" }}>Modes</legend>
          {["dense", "hybrid", "hybrid_rerank"].map((m) => (
            <label key={m} className="row" style={{ color: "var(--ink)" }}><input type="checkbox" checked={cfg.modes.includes(m)} onChange={() => toggle(m)} />{m}</label>
          ))}
        </fieldset>
        <label className="row" style={{ color: "var(--ink)" }} title="Also generate answers to score abstention, citations and answer match. Much slower on CPU.">
          <input type="checkbox" checked={cfg.generate} onChange={(e) => setCfg({ ...cfg, generate: e.target.checked })} />generate answers
        </label>
        <button className="primary" disabled={!cfg.dataset || !cfg.modes.length}>Run evaluation</button>
      </form>
      {err && <div className="error" role="alert">{err}</div>}

      <div className="panel">
        <table>
          <thead><tr><th>Started</th><th>Dataset</th><th>Modes</th><th>Status</th></tr></thead>
          <tbody>
            {runs.length === 0 && <tr><td colSpan={4} className="muted">No runs yet.</td></tr>}
            {runs.map((r) => (
              <tr key={r.id} onClick={() => openRun(r.id)} style={{ cursor: "pointer", background: run?.id === r.id ? "var(--accent-soft)" : undefined }}>
                <td>{new Date(r.started_at + (r.started_at.endsWith("Z") ? "" : "Z")).toLocaleString()}</td>
                <td><code>{r.dataset_version}</code>{r.config.split ? ` · ${r.config.split}` : ""}</td>
                <td>{r.config.modes.join(", ")}{r.config.generate ? " + answers" : ""}</td>
                <td><span className={`badge ${r.status}`}>{r.status}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {run && (
        <div className="panel stack">
          <div className="row"><h2>Run results</h2><span className={`badge ${run.status}`}>{run.status}</span>
            {["queued", "running"].includes(run.status) && <span className="muted">{run.items?.length ?? 0} cases scored…</span>}</div>
          {run.error && <div className="error">{run.error}</div>}
          <div className="muted">
            embedding <code>{run.config.embedding_model}</code> · chat <code>{run.config.chat_model}</code> · chunk {run.config.chunk_words}/{run.config.chunk_overlap_words} words ·
            min_score {run.config.min_score} · top_k {run.config.top_k}{run.config.code_version && <> · code <code>{run.config.code_version}</code></>}
          </div>
          {run.summary && Object.keys(run.summary).length > 0 && (
            <>
              <table>
                <thead><tr><th>Mode</th><th>n</th>{METRICS.map((m) => <th key={m}>{m.replace(/_/g, " ")}</th>)}<th>p50 ms</th><th>p95 ms</th></tr></thead>
                <tbody>
                  {Object.entries(run.summary).map(([mode, s]: [string, any]) => (
                    <tr key={mode}><td><strong>{mode}</strong></td><td>{s.n}{s.errors ? ` (${s.errors} err)` : ""}</td>
                      {METRICS.map((m) => <td key={m} className="metric">{fmt(s[m])}</td>)}
                      <td className="metric">{s.latency_ms.p50}</td><td className="metric">{s.latency_ms.p95}</td></tr>
                  ))}
                </tbody>
              </table>
              {Object.entries(run.summary).map(([mode, s]: [string, any]) => (
                <details key={mode}>
                  <summary>{mode}: by category, failures</summary>
                  <table>
                    <thead><tr><th>Category</th><th>n</th><th>recall</th><th>mrr</th><th>hit</th><th>abstention</th><th>answer match</th></tr></thead>
                    <tbody>{Object.entries(s.by_category).map(([c, v]: [string, any]) => (
                      <tr key={c}><td>{c}</td><td>{v.n}</td><td>{fmt(v.recall)}</td><td>{fmt(v.mrr)}</td><td>{fmt(v.hit)}</td><td>{fmt(v.abstention_correct)}</td><td>{fmt(v.answer_match)}</td></tr>
                    ))}</tbody>
                  </table>
                  <p className="muted">Failed cases (no relevant chunk in top K, or wrong abstention): {s.failures.length ? s.failures.join(", ") : "none"}</p>
                </details>
              ))}
            </>
          )}
          {!!run.items?.length && (
            <details>
              <summary>All {run.items.length} case results</summary>
              <table>
                <thead><tr><th>Case</th><th>Mode</th><th>Status</th><th>hit</th><th>mrr</th><th>Answer</th></tr></thead>
                <tbody>{run.items.map((i) => (
                  <tr key={i.case_id + i.mode}><td>{i.case_id}<div className="muted">{i.output.category}</div></td><td>{i.mode}</td>
                    <td>{i.metrics.error ? <span className="badge error" title={i.metrics.error}>error</span> : <span className={`badge ${i.output.status}`}>{i.output.status}</span>}</td>
                    <td>{fmt(i.metrics.hit)}</td><td>{fmt(i.metrics.mrr)}</td><td style={{ maxWidth: 380 }}>{i.output.answer}</td></tr>
                ))}</tbody>
              </table>
            </details>
          )}
          <p className="muted">Scores are automated and deterministic (label matching), not an LLM judge. Review failed examples by hand before drawing conclusions, and only report the held-out test split.</p>
        </div>
      )}
    </div>
  );
}
