"use client";
import { useEffect, useState } from "react";
import { api, getToken, Role } from "@/lib/api";

type Doc = { id: string; filename: string; status: string; latest_version: { version_no: number; status: string; error: string | null; chunk_count: number } | null };
type ChunkRow = { chunk_id: string; index: number; page: number | null; section: string[]; text: string };
const BUSY = new Set(["uploaded", "extracting", "chunking", "embedding", "indexing", "processing"]);

export default function Documents({ wsId, role }: { wsId: string; role: Role }) {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [err, setErr] = useState("");
  const [uploading, setUploading] = useState(false);
  const [chunks, setChunks] = useState<{ doc: Doc; rows: ChunkRow[] } | null>(null);
  const canWrite = role === "admin" || role === "manager";

  const load = () => api<Doc[]>(`/api/v1/workspaces/${wsId}/documents`).then(setDocs).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [wsId]);
  const busy = docs.some((d) => BUSY.has(d.status) || BUSY.has(d.latest_version?.status || ""));
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [busy]);

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    setErr("");
    const errors: string[] = [];
    const limitMb = Number(process.env.NEXT_PUBLIC_UPLOAD_LIMIT_MB);
    for (const f of Array.from(files)) {
      if (f.size > limitMb * 1024 * 1024) {
        errors.push(`${f.name}: larger than ${limitMb} MB, the most this app can receive`);
        continue;
      }
      const form = new FormData();
      form.append("file", f);
      try {
        await api(`/api/v1/workspaces/${wsId}/documents`, { form });
      } catch (e: any) {
        errors.push(`${f.name}: ${e.message}`);
      }
    }
    setUploading(false);
    if (errors.length) setErr(errors.join("\n"));
    load();
  };

  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); } catch (e: any) { setErr(e.message); }
    load();
  };

  const download = async (d: Doc) => {
    const r = await fetch(`/api/v1/documents/${d.id}/file`, { headers: { Authorization: `Bearer ${getToken()}` } });
    if (!r.ok) return setErr("Download failed");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = d.filename;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  return (
    <div className="stack">
      {canWrite && (
        <div className="panel row">
          <label className="row">Upload PDF, DOCX, TXT, Markdown or CSV
            <input type="file" multiple accept=".pdf,.docx,.txt,.md,.csv" disabled={uploading} onChange={(e) => { upload(e.target.files); e.target.value = ""; }} />
          </label>
          {uploading && <span className="muted">Uploading…</span>}
          <span className="muted">Re-uploading a file with the same name creates a new version.</span>
        </div>
      )}
      {err && <div className="error" role="alert" style={{ whiteSpace: "pre-wrap" }}>{err}</div>}
      <div className="panel">
        <table>
          <thead><tr><th>File</th><th>Status</th><th>Version</th><th>Chunks</th><th /></tr></thead>
          <tbody>
            {docs.length === 0 && <tr><td colSpan={5} className="muted">No documents yet.</td></tr>}
            {docs.map((d) => {
              const v = d.latest_version;
              return (
                <tr key={d.id}>
                  <td>{d.filename}</td>
                  <td>
                    <span className={`badge ${d.status}`}>{d.status}</span>
                    {v && v.status !== d.status && v.status !== "ready" && <> <span className={`badge ${v.status}`}>v{v.version_no}: {v.status}</span></>}
                    {v?.error && <div className="muted" style={{ color: "var(--bad)" }}>{v.error}</div>}
                  </td>
                  <td>v{v?.version_no}</td>
                  <td>{v?.chunk_count ?? 0}</td>
                  <td><div className="row" style={{ justifyContent: "flex-end" }}>
                    <button className="link" disabled={d.status !== "ready"} onClick={async () => setChunks({ doc: d, rows: await api(`/api/v1/documents/${d.id}/chunks`) })}>Chunks</button>
                    <button className="link" disabled={d.status !== "ready"} onClick={() => download(d)}>Download</button>
                    {canWrite && (
                      <>
                        <button className="link" onClick={() => act(() => api(`/api/v1/documents/${d.id}/reindex`, { method: "POST" }))}>Reindex</button>
                        <button className="link" onClick={() => act(() => api(`/api/v1/documents/${d.id}`, { method: "DELETE" }))}>Archive</button>
                        <button className="link danger" onClick={() => confirm(`Permanently delete ${d.filename}, all its versions and vectors? This cannot be undone.`) &&
                          act(() => api(`/api/v1/documents/${d.id}?hard=true`, { method: "DELETE" }))}>Delete</button>
                      </>
                    )}
                  </div></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {chunks && (
        <div className="panel stack">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>{chunks.doc.filename}: {chunks.rows.length} chunks</h2><button onClick={() => setChunks(null)}>Close</button>
          </div>
          {chunks.rows.map((c) => (
            <div key={c.chunk_id} className="stack" style={{ gap: ".3rem" }}>
              <div className="muted">#{c.index}{c.page ? ` · page ${c.page}` : ""}{c.section.length ? ` · ${c.section.join(" › ")}` : ""} · <code>{c.chunk_id.slice(0, 8)}</code></div>
              <div className="passage">{c.text}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
