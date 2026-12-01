"""RefundWorkflow: a refund case as a durable Temporal workflow.

triage (A2A) → ledger (A2A) → policy (A2A) → [a person approves when policy says so; reminders while waiting]
→ issue refund (idempotent on the workflow id; heartbeats) → comms (A2A) → done.
Every step's result is kept in the workflow state, which the desk reads with a query. A worker can die at any point:
Temporal replays the history on another worker and continues from the last completed step.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    import activities

AGENT_RETRY = RetryPolicy(initial_interval=timedelta(seconds=2), backoff_coefficient=2.0, maximum_interval=timedelta(seconds=30), maximum_attempts=6)
REFUND_RETRY = RetryPolicy(initial_interval=timedelta(seconds=1), maximum_interval=timedelta(seconds=10), maximum_attempts=10)


@workflow.defn
class RefundWorkflow:
    def __init__(self) -> None:
        self.stage = "received"
        self.steps: list[dict[str, Any]] = []
        self.human: dict[str, Any] | None = None
        self.result: dict[str, Any] = {}

    def _step(self, name: str, out: dict[str, Any]) -> None:
        self.steps.append({"step": name, "at": workflow.now().isoformat(), "result": out})

    async def _agent(self, agent: str, data: dict) -> dict:
        out = await workflow.execute_activity(activities.call_agent, args=[agent, data], start_to_close_timeout=timedelta(minutes=2),
                                              retry_policy=AGENT_RETRY)
        if out.get("error"):
            raise ApplicationError(f"{agent}: {out['error']}", non_retryable=True)
        return out

    @workflow.run
    async def run(self, case: dict) -> dict:
        cfg = case.get("config", {})
        self.stage = "triage"
        t = await self._agent("triage", {"message": case["message"]})
        self._step("triage", t)

        self.stage = "lookup"
        o = await self._agent("ledger", {"order_id": case["order_id"]})
        self._step("ledger", o)

        self.stage = "decide"
        d = await self._agent("policy", {"triage": t, "order": o})
        self._step("policy", d)
        decision = d["decision"]

        if decision == "human":
            self.stage = "awaiting_approval"
            remind_every = timedelta(minutes=float(cfg.get("remind_minutes", 60)))
            deadline = workflow.now() + timedelta(hours=float(cfg.get("approval_hours", 72)))
            reminders = 0
            while self.human is None and workflow.now() < deadline:
                # a durable timer: the worker can restart; the wait (and the reminder schedule) survives
                try:
                    await workflow.wait_condition(lambda: self.human is not None, timeout=remind_every)
                except asyncio.TimeoutError:
                    reminders += 1
                    await workflow.execute_activity(activities.record_reminder, args=[workflow.info().workflow_id, reminders],
                                                    start_to_close_timeout=timedelta(seconds=30))
                    self._step("reminder", {"n": reminders, "note": "still waiting for a person"})
            h = self.human or {"approve": False, "by": "deadline", "note": "no decision within the approval window"}
            self._step("human", h)
            decision = "approve" if h.get("approve") else "deny"

        refund: dict = {}
        if decision == "approve":
            self.stage = "refunding"
            refund = await workflow.execute_activity(
                activities.issue_refund, args=[workflow.info().workflow_id, case["order_id"], d["refund_amount"], float(cfg.get("payment_seconds", 20))],
                start_to_close_timeout=timedelta(minutes=3), heartbeat_timeout=timedelta(seconds=8), retry_policy=REFUND_RETRY)
            self._step("refund", refund)

        self.stage = "notify"
        c = await self._agent("comms", {"outcome": "refunded" if refund else "declined", "refund_amount": refund.get("amount", 0),
                                        "order_id": case["order_id"], "category": t.get("category"), "explanation": d.get("explanation")})
        first = (case.get("name") or "there").split(" ")[0]
        c["body"] = str(c.get("body", "")).replace("<PERSON>", first)  # re-identified here, never by the model
        self._step("comms", c)
        self.stage = "done"
        self.result = {"decision": decision, "refund": refund, "reply": {"subject": c.get("subject"), "body": c.get("body")}}
        return self.result

    @workflow.signal
    def decide(self, decision: dict) -> None:
        if self.stage == "awaiting_approval" and self.human is None:
            self.human = decision

    @workflow.query
    def status(self) -> dict:
        return {"stage": self.stage, "steps": self.steps, "result": self.result, "human": self.human}
