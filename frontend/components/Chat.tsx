"use client";
import { useEffect, useRef, useState } from "react";
import { api, Citation } from "@/lib/api";

type Msg = { id: string; role: "user" | "assistant"; content: string; status?: string; citations?: Citation[]; request_id?: string; feedback?: string | null };
type Passage = { chunk_id: string; text: string; filename: string; page_number: number | null; section_path: string[]; version_no: number; is_active_version: boolean; document_id: string };

export default function Chat({ wsId, onInspect }: { wsId: string; onInspect: (rid: string) => void }) {
  const [convs, setConvs] = useState<{ id: string; title: string }[]>([]);
  const [convId, setConvId] = useState<string | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [topK, setTopK] = useState(8);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [passage, setPassage] = useState<Passage | null>(null);
  const end = useRef<HTMLDivElement>(null);

  const loadConvs = () => api(`/api/v1/workspaces/${wsId}/conversations`).then(setConvs).catch(() => {});
  useEffect(() => { loadConvs(); }, [wsId]);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs]);

  const open = async (id: string | null) => {
    setConvId(id);
    setPassage(null);
    try {
      setMsgs(id ? (await api(`/api/v1/conversations/${id}`)).messages : []);
    } catch (e: any) {
      setErr(`Could not open that conversation: ${e.message}`);
    }
  };

  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    const question = q.trim();
    if (question.length < 2 || busy) return;
    setBusy(true);
    setErr("");
    setQ("");
    setMsgs((m) => [...m, { id: "pending", role: "user", content: question }]);
    try {
      const r = await api(`/api/v1/workspaces/${wsId}/chat/query`, { body: { question, conversation_id: convId, retrieval: { mode, top_k: topK } } });
      if (!convId) { setConvId(r.conversation_id); loadConvs(); }
      setMsgs((m) => [...m.slice(0, -1), { id: "u-" + r.message_id, role: "user", content: question },
        { id: r.message_id, role: "assistant", content: r.answer, status: r.status, citations: r.citations, request_id: r.request_id }]);
    } catch (e: any) {
      setErr(e.message);
      setMsgs((m) => m.slice(0, -1));
      setQ(question);
    } finally {
      setBusy(false);
    }
  };

  const rate = async (m: Msg, rating: "helpful" | "not_helpful") => {
    const reason = rating === "not_helpful" ? window.prompt("What was wrong with this answer? (optional)") ?? undefined : undefined;
    try {
      await api(`/api/v1/messages/${m.id}/feedback`, { body: { rating, reason } });
      setMsgs((all) => all.map((x) => (x.id === m.id ? { ...x, feedback: rating } : x)));
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const showPassage = async (chunkId: string) => {
    try {
      setPassage(await api(`/api/v1/chunks/${chunkId}`));
    } catch (e: any) {
      setErr(`Could not open that passage: ${e.message}`);
    }
  };

  return (
    <div className="chat">
      <aside className="panel convs">
        <button onClick={() => open(null)} style={{ fontWeight: 600 }}>+ New conversation</button>
        {convs.map((c) => <button key={c.id} aria-current={c.id === convId} onClick={() => open(c.id)} title={c.title}>{c.title}</button>)}
      </aside>

      <section className="panel stack" style={{ alignContent: "start" }}>
        <div className="msgs" aria-live="polite">
          {msgs.length === 0 && <p className="muted">Ask a question about this workspace's documents. Answers cite the passages they use; if the documents don't cover it, you'll be told.</p>}
          {msgs.map((m) => (
            <div key={m.id} className={`msg ${m.role}`}>
              {m.role === "assistant" && m.status !== "answered" && <div><span className={`badge ${m.status}`}>{m.status === "abstained" ? "no supporting evidence" : m.status}</span></div>}
              {m.content}
              {m.role === "assistant" && (
                <>
                  {!!m.citations?.length && (
                    <div className="cites">
                      {m.citations.map((c, i) => (
                        <button key={c.chunk_id} className="cite" onClick={() => showPassage(c.chunk_id)}>
                          [{i + 1}] {c.filename}{c.page_number ? ` p.${c.page_number}` : ""}{c.section ? ` · ${c.section}` : ""}
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="row muted" style={{ marginTop: ".5rem", fontSize: ".8rem" }}>
                    <button className="link" aria-pressed={m.feedback === "helpful"} onClick={() => rate(m, "helpful")}>{m.feedback === "helpful" ? "✓ Helpful" : "Helpful"}</button>
                    <button className="link" aria-pressed={m.feedback === "not_helpful"} onClick={() => rate(m, "not_helpful")}>{m.feedback === "not_helpful" ? "✓ Not helpful" : "Not helpful"}</button>
                    {m.request_id && <button className="link" onClick={() => onInspect(m.request_id!)}>Inspect retrieval</button>}
                  </div>
                </>
              )}
            </div>
          ))}
          {busy && <p className="muted">Searching documents and writing an answer… (local models can take a while on CPU)</p>}
          <div ref={end} />
        </div>
        {err && <div className="error" role="alert">{err}</div>}
        <form className="stack" onSubmit={send}>
          <textarea aria-label="Question" rows={2} placeholder="e.g. How many days of annual leave do I get?" value={q}
            onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) send(e); }} />
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div className="row">
              <label className="row">Retrieval
                <select value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="dense">Dense</option><option value="hybrid">Hybrid (dense + BM25)</option><option value="hybrid_rerank">Hybrid + rerank</option>
                </select>
              </label>
              <label className="row">Top K<input type="number" min={1} max={50} value={topK} onChange={(e) => setTopK(+e.target.value)} style={{ width: 70 }} /></label>
            </div>
            <button className="primary" disabled={busy || q.trim().length < 2}>Ask</button>
          </div>
        </form>
      </section>

      <aside className="panel stack" style={{ alignContent: "start" }}>
        <h2>Evidence</h2>
        {!passage && <p className="muted">Click a citation to see the exact passage it came from.</p>}
        {passage && (
          <>
            <div><strong>{passage.filename}</strong></div>
            <div className="muted">
              {[passage.page_number && `Page ${passage.page_number}`, passage.section_path.join(" › "), `version ${passage.version_no}`].filter(Boolean).join(" · ")}
              {!passage.is_active_version && <span className="badge abstained" style={{ marginLeft: 6 }}>older version</span>}
            </div>
            <div className="passage">{passage.text}</div>
          </>
        )}
      </aside>
    </div>
  );
}
