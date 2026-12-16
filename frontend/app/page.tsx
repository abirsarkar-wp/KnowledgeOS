"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, getToken, setToken } from "@/lib/api";

type Ws = { id: string; name: string; role: string };

export default function Home() {
  const [authed, setAuthed] = useState<boolean | null>(null);
  useEffect(() => { setAuthed(!!getToken()); }, []);
  if (authed === null) return null;
  return authed ? <Workspaces onLogout={() => { setToken(null); setAuthed(false); }} /> : <Login onDone={() => setAuthed(true)} />;
}

function Login({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [f, setF] = useState({ email: "", password: "", display_name: "" });
  const [err, setErr] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr("");
    try {
      const r = await api(`/api/v1/auth/${mode}`, { body: mode === "login" ? { email: f.email, password: f.password } : f });
      setToken(r.token);
      onDone();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <main className="wrap" style={{ maxWidth: 420, marginTop: "10vh" }}>
      <div className="panel stack">
        <div>
          <h1>KnowledgeOS</h1>
          <p className="muted">Answers from your documents, with the evidence to check them.</p>
        </div>
        <form className="stack" onSubmit={submit}>
          {mode === "register" && (
            <label>Name<input required value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} /></label>
          )}
          <label>Email<input type="email" required autoComplete="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
          <label>Password<input type="password" required minLength={mode === "register" ? 8 : undefined}
            autoComplete={mode === "login" ? "current-password" : "new-password"} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
          {err && <div className="error" role="alert">{err}</div>}
          <button className="primary" type="submit">{mode === "login" ? "Sign in" : "Create account"}</button>
        </form>
        <button className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "No account? Register" : "Have an account? Sign in"}
        </button>
      </div>
    </main>
  );
}

function Workspaces({ onLogout }: { onLogout: () => void }) {
  const [list, setList] = useState<Ws[]>([]);
  const [name, setName] = useState("");
  const [err, setErr] = useState("");
  const load = () => api<Ws[]>("/api/v1/workspaces").then(setList).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api("/api/v1/workspaces", { body: { name } });
      setName("");
      load();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <>
      <header className="top"><span className="brand">KnowledgeOS</span><button onClick={onLogout}>Sign out</button></header>
      <main className="wrap stack" style={{ maxWidth: 640 }}>
        <h1>Workspaces</h1>
        {err && <div className="error" role="alert">{err}</div>}
        <div className="panel stack">
          {list.length === 0 && <p className="muted">No workspaces yet. Create one, or ask an admin to add you.</p>}
          {list.map((w) => (
            <div key={w.id} className="row" style={{ justifyContent: "space-between" }}>
              <Link href={`/w/${w.id}`}>{w.name}</Link><span className="badge">{w.role}</span>
            </div>
          ))}
        </div>
        <form className="row" onSubmit={create}>
          <input aria-label="New workspace name" placeholder="New workspace name" required value={name} onChange={(e) => setName(e.target.value)} />
          <button className="primary">Create</button>
        </form>
      </main>
    </>
  );
}
