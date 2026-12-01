import { Cpu, KeyRound, Moon, Plus, ReceiptText, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { getSession, getWorkers, listCases, openCase, since, pod } from "./api";
import type { CaseRow, Session } from "./api";
import { CaseView, stageTone } from "./components/CaseView";
import { Badge, Code, Spinner } from "./components/ui";

function useRoute(): [string, (p: string) => void] {
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const f = () => setPath(window.location.pathname);
    window.addEventListener("popstate", f);
    return () => window.removeEventListener("popstate", f);
  }, []);
  return [path, (p: string) => { window.history.pushState({}, "", p); setPath(p); }];
}

export default function App() {
  const [session, setSession] = useState<Session | undefined>();
  const [theme, setTheme] = useState<"dark" | "light">(() => { try { return localStorage.getItem("theme") === "light" ? "light" : "dark"; } catch { return "dark"; } });
  const [path, go] = useRoute();
  useEffect(() => { document.documentElement.classList.toggle("dark", theme === "dark"); try { localStorage.setItem("theme", theme); } catch { /* */ } }, [theme]);
  useEffect(() => { getSession().then(setSession).catch(() => setSession({ user: null, temporal_ui: "", namespace: "" })); }, []);

  if (!session) return <div className="grid h-full place-items-center text-mut">loading…</div>;
  if (!session.user) {
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="rise w-full max-w-[540px] rounded-2xl border border-line bg-card p-8">
          <div className="flex items-center gap-3"><ReceiptText className="h-6 w-6 text-ok" /><h1 className="m-0 text-2xl font-semibold">Refund desk</h1></div>
          <p className="text-soft">Each refund case is a durable Temporal workflow. Four A2A agents triage it, look the order up, decide by policy and draft the reply; large refunds wait for a person. Workers can die at any step — the case carries on, and money moves once.</p>
          <a href="/login" className="inline-flex items-center gap-2 rounded-xl bg-acc px-5 py-2.5 font-semibold text-white no-underline"><KeyRound className="h-4 w-4" /> Sign in with Keycloak</a>
        </div>
      </div>
    );
  }
  const m = path.match(/^\/cases\/(refund-[a-z0-9-]+)/);
  return (
    <div className="min-h-full bg-bg">
      <header className="flex items-center gap-3 border-b border-line bg-side px-5 py-3">
        <button onClick={() => go("/")} className="flex items-center gap-2 text-[16px] font-semibold text-fg"><ReceiptText className="h-5 w-5 text-ok" /> Refund desk</button>
        <span className="text-[12px] text-mut">AI platform · project 5 · Temporal + A2A</span>
        <span className="ml-auto text-[13px] text-soft">{session.user.name} {session.user.roles.map((r) => <Badge key={r} tone={r === "mcp-admin" ? "vio" : "acc"} className="ml-1">{r}</Badge>)}</span>
        <button className="rounded-lg p-1.5 text-mut hover:text-fg" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="theme">{theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}</button>
        <a href="/logout" className="text-[13px] text-mut">sign out</a>
      </header>
      <Workers />
      {m ? <CaseView id={m[1]} onBack={() => go("/")} admin={session.user.roles.includes("mcp-admin")} /> : <Home go={go} />}
    </div>
  );
}

function Workers() {
  const [w, setW] = useState<{ workflow: string[]; activity: string[] } | null>(null);
  useEffect(() => {
    const load = () => getWorkers().then(setW).catch(() => setW(null));
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, []);
  const all = Array.from(new Set([...(w?.workflow ?? []), ...(w?.activity ?? [])])).sort();
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-line bg-side/60 px-5 py-1.5 text-[12.5px]">
      <Cpu className="h-3.5 w-3.5 text-mut" /><span className="text-mut">workers polling task queue <Code>refunds</Code></span>
      {w === null ? <Spinner /> : all.length === 0 ? <Badge tone="bad">none</Badge> : all.map((p) => <Badge key={p} tone="ok"><span className="pulse inline-block h-1.5 w-1.5 rounded-full bg-ok" />{pod(p)}</Badge>)}
    </div>
  );
}

const PRESETS = [
  { label: "Damaged, small order", order_id: 81, name: "Asha Rao", message: "Hi, my order 81 arrived with the screen cracked. I would like my money back please. You can reach me at asha.rao@example.com." },
  { label: "Not delivered, large order", order_id: 477, name: "Rahul Mehta", message: "Order 477 shows delivered but nothing reached me. It's a big order, I need a refund urgently. Call me on +91 98200 11223." },
  { label: "Already returned", order_id: 257, name: "Neha Iyer", message: "I want a refund for order 257, I changed my mind about it." },
];

function Home({ go }: { go: (p: string) => void }) {
  const [rows, setRows] = useState<CaseRow[] | null>(null);
  const [f, setF] = useState({ order_id: "81", name: PRESETS[0].name, message: PRESETS[0].message, payment_seconds: "20", remind_minutes: "2" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => {
    const load = () => listCases().then((r) => setRows(r.cases)).catch(() => setRows([]));
    load();
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, []);
  async function submit() {
    setBusy(true); setErr("");
    try {
      const r = await openCase({ order_id: Number(f.order_id), name: f.name, message: f.message, payment_seconds: Number(f.payment_seconds), remind_minutes: Number(f.remind_minutes) });
      go(`/cases/${r.id}`);
    } catch (e) { setErr(String((e as Error).message)); } finally { setBusy(false); }
  }
  const inp = "w-full rounded-lg border border-line bg-bg px-3 py-2 text-[14px] text-fg outline-none focus:border-acc";
  return (
    <div className="mx-auto grid max-w-[1240px] gap-5 px-5 py-6 lg:grid-cols-[400px_1fr]">
      <section className="rise h-fit rounded-2xl border border-line bg-card p-5">
        <h2 className="m-0 mb-1 text-[17px] font-semibold">New refund case</h2>
        <p className="m-0 mb-3 text-[12.5px] text-mut">Starts a <Code>RefundWorkflow</Code> on task queue <Code>refunds</Code>.</p>
        <div className="mb-3 flex flex-wrap gap-1.5">
          {PRESETS.map((p) => (
            <button key={p.label} onClick={() => setF({ ...f, order_id: String(p.order_id), name: p.name, message: p.message })}
              className="rounded-full border border-line px-2.5 py-0.5 text-[12px] text-soft hover:border-acc hover:text-fg">{p.label}</button>
          ))}
        </div>
        <label className="mb-2 block text-[12px] text-mut">Order<input className={inp} value={f.order_id} onChange={(e) => setF({ ...f, order_id: e.target.value })} /></label>
        <label className="mb-2 block text-[12px] text-mut">Customer<input className={inp} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        <label className="mb-2 block text-[12px] text-mut">Message<textarea rows={4} className={inp} value={f.message} onChange={(e) => setF({ ...f, message: e.target.value })} /></label>
        <div className="mb-3 grid grid-cols-2 gap-2">
          <label className="block text-[12px] text-mut">Payment provider (s)<input className={inp} value={f.payment_seconds} onChange={(e) => setF({ ...f, payment_seconds: e.target.value })} /></label>
          <label className="block text-[12px] text-mut">Remind every (min)<input className={inp} value={f.remind_minutes} onChange={(e) => setF({ ...f, remind_minutes: e.target.value })} /></label>
        </div>
        <button onClick={submit} disabled={busy} className="inline-flex items-center gap-2 rounded-xl bg-acc px-4 py-2 font-semibold text-white disabled:opacity-60">{busy ? <Spinner /> : <Plus className="h-4 w-4" />} Open case</button>
        {err && <div className="mt-2 text-[13px] text-bad">{err}</div>}
      </section>
      <section>
        <h2 className="m-0 mb-3 text-[17px] font-semibold">Cases <span className="text-[12.5px] font-normal text-mut">from Temporal visibility</span></h2>
        {rows === null ? <div className="text-mut">loading…</div> : rows.length === 0 ? <div className="rounded-xl border border-line bg-card p-6 text-mut">No cases yet.</div> : (
          <div className="overflow-hidden rounded-2xl border border-line">
            <table className="w-full border-collapse text-[14px]">
              <thead><tr className="bg-side text-left text-[12px] uppercase tracking-wider text-mut">{["case", "order", "stage", "workflow", "age"].map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} onClick={() => go(`/cases/${r.id}`)} className="cursor-pointer border-t border-line bg-card hover:bg-user/40">
                    <td className="px-3 py-2.5"><Code>{r.id}</Code></td>
                    <td className="px-3 py-2.5">#{r.order_id ?? "?"}</td>
                    <td className="px-3 py-2.5"><Badge tone={stageTone(r.stage)}>{r.stage.replace("_", " ")}</Badge></td>
                    <td className="px-3 py-2.5 text-[12.5px] text-mut">{r.status.toLowerCase()}</td>
                    <td className="px-3 py-2.5 text-[13px] text-soft">{since(r.started, r.closed)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
