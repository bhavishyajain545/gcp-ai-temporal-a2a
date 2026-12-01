export type Session = { user: { name: string; email: string; roles: string[] } | null; temporal_ui: string; namespace: string };
export type CaseRow = { id: string; status: string; stage: string; started: string; closed: string | null; order_id?: number };
export type Step = { step: string; at: string; result: Record<string, any> };
export type HistoryRow = { id: number; at: string; type: string; activity?: string; attempt?: number; worker?: string; timeout?: string; signal?: string };
export type CaseDetail = {
  id: string; status: string; started: string; closed: string | null; temporal_ui: string;
  state: { stage: string; steps: Step[]; result: Record<string, any>; human: Record<string, any> | null };
  history: HistoryRow[];
  refunds: { case_id: string; order_id: number; amount: number; issued_at: string; worker: string; attempt: number }[];
  attempts: { attempt: number; worker: string; started_at: string; outcome: string }[];
};

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, { headers: { "content-type": "application/json" }, ...init });
  if (!r.ok) {
    let t = await r.text();
    try { t = JSON.parse(t).detail ?? t; } catch { /* text */ }
    throw new Error(String(t).slice(0, 300));
  }
  return r.json() as Promise<T>;
}

export const getSession = () => api<Session>("/api/session");
export const listCases = () => api<{ cases: CaseRow[] }>("/api/cases");
export const getCase = (id: string) => api<CaseDetail>(`/api/cases/${id}`);
export const getWorkers = () => api<{ workflow: string[]; activity: string[] }>("/api/workers");
export const openCase = (b: { order_id: number; name: string; message: string; payment_seconds: number; remind_minutes: number }) =>
  api<{ id: string }>("/api/cases", { method: "POST", body: JSON.stringify(b) });
export const decide = (id: string, approve: boolean, note: string) =>
  api<{ ok: boolean }>(`/api/cases/${id}/decision`, { method: "POST", body: JSON.stringify({ approve, note }) });

export function since(a?: string | null, b?: string | null): string {
  if (!a) return "—";
  const ms = (b ? new Date(b).getTime() : Date.now()) - new Date(a).getTime();
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 90 ? `${s} s` : s < 5400 ? `${Math.floor(s / 60)} m ${s % 60} s` : `${(s / 3600).toFixed(1)} h`;
}
export const clock = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata" }) : "—");
export const money = (v?: number) => (v == null ? "—" : `$${Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
export const pod = (w?: string) => (w ? w.replace(/^.*@/, "").replace(/^\d+@/, "").replace(/^worker-[a-z0-9]+-/, "worker-") : "—");
