"use client";
import { useEffect, useState } from "react";
import { api, Role } from "@/lib/api";

type Member = { user_id: string; email: string; display_name: string; role: Role };

export default function Members({ wsId, role }: { wsId: string; role: Role }) {
  const [list, setList] = useState<Member[]>([]);
  const [f, setF] = useState({ email: "", role: "member" });
  const [err, setErr] = useState("");
  const load = () => api<Member[]>(`/api/v1/workspaces/${wsId}/members`).then(setList).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [wsId]);
  const run = async (fn: () => Promise<unknown>) => {
    setErr("");
    try { await fn(); load(); } catch (e: any) { setErr(e.message); }
  };
  const isAdmin = role === "admin";

  return (
    <div className="stack" style={{ maxWidth: 720 }}>
      {err && <div className="error" role="alert">{err}</div>}
      <div className="panel">
        <table>
          <thead><tr><th>Name</th><th>Email</th><th>Role</th><th /></tr></thead>
          <tbody>
            {list.map((m) => (
              <tr key={m.user_id}>
                <td>{m.display_name}</td><td>{m.email}</td>
                <td>{isAdmin ? (
                  <select aria-label={`Role for ${m.email}`} value={m.role} onChange={(e) => run(() => api(`/api/v1/workspaces/${wsId}/members`, { body: { email: m.email, role: e.target.value } }))}>
                    {["admin", "manager", "member", "evaluator"].map((r) => <option key={r}>{r}</option>)}
                  </select>) : <span className="badge">{m.role}</span>}</td>
                <td>{isAdmin && <button className="link danger" onClick={() => run(() => api(`/api/v1/workspaces/${wsId}/members/${m.user_id}`, { method: "DELETE" }))}>Remove</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {isAdmin && (
        <form className="panel row" onSubmit={(e) => { e.preventDefault(); run(() => api(`/api/v1/workspaces/${wsId}/members`, { body: f })).then(() => setF({ ...f, email: "" })); }}>
          <input type="email" required aria-label="Email" placeholder="colleague@company.com" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />
          <select aria-label="Role" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>
            {["member", "manager", "evaluator", "admin"].map((r) => <option key={r}>{r}</option>)}
          </select>
          <button className="primary">Add member</button>
          <span className="muted">They need to register first.</span>
        </form>
      )}
    </div>
  );
}
