export function getToken(): string | null {
  try {
    return localStorage.getItem("kos_token");
  } catch {
    return null;
  }
}

export function setToken(t: string | null) {
  try {
    if (t) localStorage.setItem("kos_token", t);
    else localStorage.removeItem("kos_token");
  } catch {}
}

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  // same origin: next.config.ts proxies /api/v1 to the backend
  const res = await fetch(path, {
    method: opts.method || (opts.body !== undefined || opts.form ? "POST" : "GET"),
    headers,
    body: opts.form ?? (opts.body !== undefined ? JSON.stringify(opts.body) : undefined),
  });
  if (res.status === 401 && path !== "/api/v1/auth/login") {
    setToken(null);
    if (location.pathname !== "/") location.href = "/";
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.error?.message || `Request failed (${res.status})`);
  return data as T;
}

export type Role = "admin" | "manager" | "member" | "evaluator";
export type Citation = { chunk_id: string; document_id: string; filename: string; page_number: number | null; section: string; score: number };
