"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import Chat from "@/components/Chat";
import Documents from "@/components/Documents";
import Evaluation from "@/components/Evaluation";
import Inspector from "@/components/Inspector";
import Members from "@/components/Members";
import { api, Role } from "@/lib/api";

export default function WorkspacePage() {
  const { id } = useParams<{ id: string }>();
  const [ws, setWs] = useState<{ name: string; role: Role } | null>(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState("chat");
  const [inspectId, setInspectId] = useState<string | null>(null);

  useEffect(() => {
    api<{ id: string; name: string; role: Role }[]>("/api/v1/workspaces")
      .then((l) => { const w = l.find((x) => x.id === id); w ? setWs(w) : setErr("Workspace not found"); })
      .catch((e) => setErr(e.message));
  }, [id]);

  if (err) return <main className="wrap"><div className="error">{err}</div><Link href="/">Back</Link></main>;
  if (!ws) return null;
  const canEval = ws.role === "admin" || ws.role === "evaluator";
  const tabs: [string, string][] = [["chat", "Ask"], ["docs", "Documents"], ["inspect", "Retrieval inspector"],
    ...(canEval ? [["eval", "Evaluation"] as [string, string]] : []), ["members", "Members"]];

  return (
    <>
      <header className="top">
        <div className="row"><Link className="brand" href="/">KnowledgeOS</Link><span className="muted">/ {ws.name}</span></div>
        <span className="badge">{ws.role}</span>
      </header>
      <main className="wrap">
        <div className="tabs" role="tablist">
          {tabs.map(([k, label]) => (
            <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{label}</button>
          ))}
        </div>
        {tab === "chat" && <Chat wsId={id} onInspect={(rid) => { setInspectId(rid); setTab("inspect"); }} />}
        {tab === "docs" && <Documents wsId={id} role={ws.role} />}
        {tab === "inspect" && <Inspector wsId={id} selected={inspectId} onSelect={setInspectId} />}
        {tab === "eval" && canEval && <Evaluation wsId={id} />}
        {tab === "members" && <Members wsId={id} role={ws.role} />}
      </main>
    </>
  );
}
