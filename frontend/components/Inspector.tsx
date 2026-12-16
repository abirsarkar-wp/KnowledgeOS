"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Row = { rank: number; chunk_id: string; score: number; filename: string | null; page_number: number | null; snippet: string | null };
type Meta = { code_version?: string; embedding_model?: string; vector_dim?: number; chat_model?: string | null; prompt_version?: string | null;
  rerank_model?: string | null; acl?: { active_versions: number }; context?: { passages: number; words: number };
  tokens?: { prompt_tokens: number | null; answer_tokens: number | null } | null };
type Trace = { request_id: string; question: string; retrieval_query: string; mode: string; top_k: number; status: string; flags: string[]; meta: Meta;
  timing_ms: Record<string, number>; stage_ms?: Record<string, number>; stages: Record<string, Row[]> };
const STAGES: [string, string][] = [["dense", "Dense (vector)"], ["sparse", "Sparse (BM25)"], ["fused", "Fused (RRF)"], ["reranked", "Reranked"]];

export default function Inspector({ wsId, selected, onSelect }: { wsId: string; selected: string | null; onSelect: (id: string) => void }) {
  const [list, setList] = useState<{ request_id: string; question: string; mode: string; status: string }[]>([]);
  const [trace, setTrace] = useState<Trace | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => { api(`/api/v1/workspaces/${wsId}/retrieval`).then(setList).catch((e) => setErr(e.message)); }, [wsId]);
  useEffect(() => {
    if (!selected) return;
    setErr("");
    api<Trace>(`/api/v1/retrieval/${selected}`).then(setTrace).catch((e) => { setTrace(null); setErr(e.message); });
  }, [selected]);

  return (
    <div className="stack">
      <div className="panel">
        <label>Query
          <select value={selected ?? ""} onChange={(e) => onSelect(e.target.value)}>
            <option value="" disabled>Choose a recent query…</option>
            {list.map((r) => <option key={r.request_id} value={r.request_id}>[{r.mode}] {r.question.slice(0, 90)} ({r.status})</option>)}
          </select>
        </label>
      </div>
      {err && <div className="error" role="alert">{err}</div>}
      {trace && (
        <>
          <div className="panel stack">
            <div className="row"><strong>{trace.question}</strong><span className={`badge ${trace.status}`}>{trace.status}</span>{trace.flags.map((f) => <span key={f} className="badge failed">{f}</span>)}</div>
            {trace.retrieval_query !== trace.question && <div className="muted">Retrieval query (with conversation context): {trace.retrieval_query}</div>}
            <div className="muted">
              mode <code>{trace.mode}</code> · top_k {trace.top_k} · {Object.entries(trace.timing_ms).map(([k, v]) => `${k} ${v} ms`).join(" · ")} · <code>{trace.request_id}</code>
            </div>
            {trace.meta?.embedding_model && (
              <div className="muted">
                embedding <code>{trace.meta.embedding_model}</code> ({trace.meta.vector_dim}d)
                {trace.meta.chat_model && <> · chat <code>{trace.meta.chat_model}</code> · prompt <code>{trace.meta.prompt_version}</code></>}
                {trace.meta.rerank_model && <> · rerank <code>{trace.meta.rerank_model}</code></>}
                {" "}· searched {trace.meta.acl?.active_versions} document versions you can access · code <code>{trace.meta.code_version}</code>
              </div>
            )}
            {(trace.stage_ms && Object.keys(trace.stage_ms).length > 0 || trace.meta?.context) && (
              <div className="muted">
                {trace.stage_ms && Object.entries(trace.stage_ms).map(([k, v]) => `${k} ${v} ms`).join(" · ")}
                {trace.meta?.context && <> · model saw {trace.meta.context.passages} passages ({trace.meta.context.words} words)</>}
                {trace.meta?.tokens?.prompt_tokens != null && <> · {trace.meta.tokens.prompt_tokens} prompt tokens, {trace.meta.tokens.answer_tokens} answer tokens</>}
              </div>
            )}
          </div>
          <div className="stages">
            {STAGES.filter(([k]) => trace.stages[k]?.length).map(([k, label]) => (
              <div key={k} className="panel">
                <h3>{label}</h3>
                <table>
                  <thead><tr><th>#</th><th>Source</th><th>Score</th></tr></thead>
                  <tbody>
                    {trace.stages[k].slice(0, 15).map((r) => (
                      <tr key={r.chunk_id} title={r.snippet ?? ""}>
                        <td>{r.rank}</td>
                        <td>{r.filename ?? <em className="muted">deleted</em>}{r.page_number ? ` p.${r.page_number}` : ""}<div className="muted" style={{ fontSize: ".78rem" }}>{r.snippet?.slice(0, 90)}…</div></td>
                        <td className="metric">{r.score}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
