import clsx from "clsx";
import { ArrowLeft, Banknote, Bot, Check, Clock, ExternalLink, ShieldCheck, UserCheck, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { clock, decide, getCase, money, pod, since } from "../api";
import type { CaseDetail, HistoryRow, Step } from "../api";
import { Badge, Code, Spinner, type Tone } from "./ui";

export function stageTone(s: string): Tone {
  if (s === "done") return "ok";
  if (s === "awaiting_approval") return "warn";
  if (s === "refunding") return "vio";
  if (s === "failed" || s === "terminated" || s === "timed_out") return "bad";
  return "acc";
}

const PIPE = [
  { key: "triage", label: "triage-agent", sub: "classify (masked)", stage: "triage" },
  { key: "ledger", label: "ledger-agent", sub: "order via MCP", stage: "lookup" },
  { key: "policy", label: "policy-agent", sub: "rules + why", stage: "decide" },
  { key: "human", label: "a person", sub: "if policy says so", stage: "awaiting_approval" },
  { key: "refund", label: "issue_refund", sub: "idempotent, heartbeats", stage: "refunding" },
  { key: "comms", label: "comms-agent", sub: "customer reply", stage: "notify" },
];

export function CaseView({ id, onBack, admin }: { id: string; onBack: () => void; admin: boolean }) {
  const [c, setC] = useState<CaseDetail | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let live = true;
    const load = () => getCase(id).then((d) => live && setC(d)).catch((e) => live && setErr(String(e.message)));
    load();
    const t = setInterval(load, 1500);
    return () => { live = false; clearInterval(t); };
  }, [id]);
  if (err && !c) return <div className="p-6 text-bad">{err}</div>;
  if (!c) return <div className="p-6 text-mut"><Spinner /> loading…</div>;
  const steps = Object.fromEntries(c.state.steps.filter((s) => s.step !== "reminder").map((s) => [s.step, s]));
  const reminders = c.state.steps.filter((s) => s.step === "reminder");
  const policy = steps.policy?.result;
  const stage = c.state.stage;
  const order = PIPE.findIndex((p) => p.stage === stage);
  return (
    <div className="mx-auto max-w-[1240px] px-5 py-5">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <button onClick={onBack} className="rounded-lg border border-line p-1.5 text-mut hover:text-fg"><ArrowLeft className="h-4 w-4" /></button>
        <h1 className="m-0 font-mono text-[19px] font-semibold">{c.id}</h1>
        <Badge tone={stageTone(stage)}>{stage.replace("_", " ")}</Badge>
        <span className="text-[13px] text-mut">workflow {c.status.toLowerCase()} · {since(c.started, c.closed)}</span>
        {c.temporal_ui && <a href={c.temporal_ui} target="_blank" className="ml-auto inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[13px] text-soft no-underline hover:text-fg">Temporal UI <ExternalLink className="h-3.5 w-3.5" /></a>}
      </div>

      <div className="mb-5 grid grid-cols-2 gap-2 md:grid-cols-6">
        {PIPE.map((p, i) => {
          const done = !!steps[p.key] || (p.key === "human" && policy && policy.decision !== "human" && i < order + 1 && order > 3) ;
          const skipped = (p.key === "human" && policy && policy.decision !== "human") || (p.key === "refund" && (stage === "notify" || stage === "done") && !steps.refund);
          const active = stage === p.stage && c.status === "RUNNING";
          return (
            <div key={p.key} className={clsx("rounded-xl border px-3 py-2.5 transition-colors", active ? "border-acc bg-acc/10" : steps[p.key] ? "border-ok/50 bg-ok/5" : "border-line bg-card", skipped && "opacity-45")}>
              <div className="flex items-center gap-1.5 text-[13px] font-semibold">
                {active ? <Spinner /> : steps[p.key] ? <Check className="h-3.5 w-3.5 text-ok" /> : p.key === "human" ? <UserCheck className="h-3.5 w-3.5 text-mut" /> : p.key === "refund" ? <Banknote className="h-3.5 w-3.5 text-mut" /> : <Bot className="h-3.5 w-3.5 text-mut" />}
                {p.label}
              </div>
              <div className="text-[11.5px] text-mut">{skipped ? "skipped" : done && !steps[p.key] ? "—" : p.sub}</div>
            </div>
          );
        })}
      </div>

      {stage === "awaiting_approval" && <Approval id={c.id} admin={admin} policy={policy} reminders={reminders.length} />}

      <div className="grid gap-5 lg:grid-cols-[1fr_440px]">
        <div className="space-y-3">
          {c.state.steps.map((s, i) => <StepCard key={i} s={s} />)}
          {c.state.steps.length === 0 && <div className="rounded-xl border border-line bg-card p-5 text-mut"><Spinner /> waiting for the first agent…</div>}
        </div>
        <div className="space-y-4">
          <Money c={c} />
          <History rows={c.history} />
        </div>
      </div>
    </div>
  );
}

function Approval({ id, admin, policy, reminders }: { id: string; admin: boolean; policy?: Record<string, any>; reminders: number }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<"" | "a" | "d">("");
  const [err, setErr] = useState("");
  async function go(approve: boolean) {
    setBusy(approve ? "a" : "d"); setErr("");
    try { await decide(id, approve, note); } catch (e) { setErr(String((e as Error).message)); } finally { setBusy(""); }
  }
  return (
    <div className="rise mb-5 rounded-2xl border border-warn/60 bg-warn/10 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <ShieldCheck className="h-5 w-5 text-warn" />
        <span className="font-semibold">Needs a person: refund {money(policy?.refund_amount)}</span>
        <span className="text-[13px] text-soft">rule <Code>{policy?.rule}</Code> — the workflow is parked on a durable timer{reminders ? `; ${reminders} reminder${reminders > 1 ? "s" : ""} sent` : ""}.</span>
      </div>
      {admin ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="note (optional)" className="min-w-[260px] flex-1 rounded-lg border border-line bg-bg px-3 py-1.5 text-[14px] outline-none focus:border-acc" />
          <button onClick={() => go(true)} disabled={!!busy} className="inline-flex items-center gap-1.5 rounded-lg bg-ok px-4 py-1.5 font-semibold text-white">{busy === "a" ? <Spinner /> : <Check className="h-4 w-4" />} Approve</button>
          <button onClick={() => go(false)} disabled={!!busy} className="inline-flex items-center gap-1.5 rounded-lg bg-bad px-4 py-1.5 font-semibold text-white">{busy === "d" ? <Spinner /> : <X className="h-4 w-4" />} Deny</button>
          {err && <span className="text-[13px] text-bad">{err}</span>}
        </div>
      ) : <div className="mt-2 text-[13px] text-mut">Only an <Code>mcp-admin</Code> can decide. The signal goes straight to the workflow.</div>}
    </div>
  );
}

function kv(o: Record<string, any>, keys: string[]) {
  return keys.filter((k) => o[k] !== undefined && o[k] !== "" && o[k] !== null).map((k) => (
    <div key={k} className="flex gap-2 text-[13px]"><span className="w-[110px] shrink-0 text-mut">{k.replace(/_/g, " ")}</span><span className="break-words text-fg">{typeof o[k] === "object" ? JSON.stringify(o[k]) : String(o[k])}</span></div>
  ));
}

function StepCard({ s }: { s: Step }) {
  const r = s.result || {};
  const meta = r.agent ? <span className="text-[12px] text-mut">A2A · {r.agent} · {r.ms} ms{r.usage?.model ? ` · ${r.usage.model}` : ""}</span> : null;
  let body;
  if (s.step === "triage") body = kv({ ...r, pii_masked: r.pii_masked && Object.keys(r.pii_masked).length ? Object.entries(r.pii_masked).map(([k, v]) => `${k}×${v}`).join(", ") : "none" }, ["category", "urgency", "wants", "summary", "pii_masked"]);
  else if (s.step === "ledger") body = kv({ ...r, amount: money(r.amount) }, ["order_id", "found", "amount", "status", "age_days", "source"]);
  else if (s.step === "policy") body = <>{kv({ ...r, refund_amount: money(r.refund_amount) }, ["decision", "rule", "refund_amount"])}<p className="mb-0 mt-1.5 text-[13.5px] text-soft">{r.explanation}</p></>;
  else if (s.step === "human") body = kv(r, ["approve", "by", "note"]);
  else if (s.step === "reminder") body = <span className="text-[13px] text-soft">Reminder #{r.n}: still waiting for a person (durable timer fired).</span>;
  else if (s.step === "refund") body = kv({ ...r, amount: money(r.amount), worker: pod(r.worker), checked_by: r.checked_by ? pod(r.checked_by) : undefined }, ["amount", "worker", "attempt", "idempotent_replay", "checked_by", "checked_on_attempt"]);
  else if (s.step === "comms") body = <div><div className="text-[13px] font-semibold">{r.subject}</div><p className="m-0 mt-1 whitespace-pre-wrap text-[13.5px] text-soft">{r.body}</p></div>;
  else body = <pre className="m-0 text-[12px]">{JSON.stringify(r, null, 1)}</pre>;
  const tone: Tone = s.step === "reminder" ? "warn" : s.step === "refund" ? "vio" : s.step === "human" ? (r.approve ? "ok" : "bad") : "acc";
  return (
    <div className="rise rounded-xl border border-line bg-card p-3.5">
      <div className="mb-1.5 flex flex-wrap items-center gap-2"><Badge tone={tone}>{s.step}</Badge>{meta}<span className="ml-auto text-[12px] text-mut">{clock(s.at)}</span></div>
      {body}
    </div>
  );
}

function Money({ c }: { c: CaseDetail }) {
  return (
    <div className="rounded-2xl border border-line bg-card p-4">
      <div className="mb-2 flex items-center gap-2 font-semibold"><Banknote className="h-4 w-4 text-vio" /> Money ledger <span className="text-[12px] font-normal text-mut">table refunds (PRIMARY KEY case_id)</span></div>
      {c.refunds.length === 0 ? <div className="text-[13px] text-mut">no refund row</div> : c.refunds.map((r) => (
        <div key={r.case_id} className="flex items-center gap-2 text-[13.5px]"><Badge tone="vio">{money(r.amount)}</Badge> by {pod(r.worker)} · attempt {r.attempt} · {clock(r.issued_at)}</div>
      ))}
      <div className="mt-3 text-[12px] uppercase tracking-wider text-mut">payment attempts</div>
      {c.attempts.length === 0 ? <div className="text-[13px] text-mut">—</div> : (
        <table className="mt-1 w-full text-[12.5px]"><tbody>
          {c.attempts.map((a, i) => (
            <tr key={i} className="border-t border-line"><td className="py-1 pr-2">#{a.attempt}</td><td className="pr-2">{pod(a.worker)}</td><td className="pr-2 text-mut">{clock(a.started_at)}</td>
              <td className={clsx(a.outcome?.startsWith("already") || a.outcome?.startsWith("conflict") ? "text-warn" : a.outcome === "refunded" ? "text-ok" : "text-soft")}>{a.outcome}</td></tr>
          ))}
        </tbody></table>
      )}
    </div>
  );
}

const LABEL: Record<string, string> = {
  workflow_execution_started: "workflow started", workflow_execution_completed: "workflow completed", workflow_execution_failed: "workflow failed",
  activity_task_scheduled: "scheduled", activity_task_started: "started", activity_task_completed: "completed", activity_task_failed: "failed",
  activity_task_timed_out: "TIMED OUT", timer_started: "timer started", timer_fired: "timer fired", workflow_execution_signaled: "signal",
  workflow_task_timed_out: "workflow task timed out", workflow_task_failed: "workflow task failed",
};

function History({ rows }: { rows: HistoryRow[] }) {
  const acts: Record<number, string> = {};
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { if (box.current) box.current.scrollTop = box.current.scrollHeight; }, [rows.length]);
  return (
    <div className="rounded-2xl border border-line bg-card p-4">
      <div className="mb-2 flex items-center gap-2 font-semibold"><Clock className="h-4 w-4 text-acc" /> Event history <span className="text-[12px] font-normal text-mut">what Temporal persisted · {rows.length} shown</span></div>
      <div ref={box} className="max-h-[520px] overflow-auto">
        <table className="w-full text-[12.5px]"><tbody>
          {rows.map((r) => {
            if (r.activity) acts[r.id] = r.activity;
            const bad = r.type.includes("timed_out") || r.type.includes("failed");
            return (
              <tr key={r.id} className="border-t border-line align-top">
                <td className="py-1 pr-2 text-mut">{r.id}</td>
                <td className="pr-2 text-mut">{clock(r.at)}</td>
                <td className={clsx("pr-2", bad ? "font-semibold text-bad" : r.type === "workflow_execution_signaled" ? "text-warn" : "text-fg")}>{LABEL[r.type] ?? r.type.replace(/_/g, " ")}</td>
                <td className="text-soft">{r.activity ?? ""}{r.worker ? <>attempt {r.attempt} on <b>{pod(r.worker)}</b></> : null}{r.signal ? <Code>{r.signal}</Code> : null}{r.timeout ? <span className="text-bad">{r.timeout}</span> : null}</td>
              </tr>
            );
          })}
        </tbody></table>
      </div>
    </div>
  );
}
