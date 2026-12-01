"""Workflow logic against Temporal's time-skipping test server, agents mocked (no cluster needed).
   pip install temporalio==1.37.0 a2a-sdk==1.4.0 httpx psycopg[binary] pytest pytest-asyncio
   pytest -q e2e/test_workflow.py"""
from __future__ import annotations

import os
import sys
import uuid

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "orchestrator"), os.path.join(ROOT, "agents")]
from workflows import RefundWorkflow  # noqa: E402

ORDERS = {1: {"found": True, "order_id": 1, "amount": 120.0, "status": "delivered", "age_days": 5},
          2: {"found": True, "order_id": 2, "amount": 9000.0, "status": "delivered", "age_days": 5},
          3: {"found": True, "order_id": 3, "amount": 50.0, "status": "returned", "age_days": 5}}
REFUNDS: dict[str, float] = {}
REMINDERS: list[int] = []


@activity.defn(name="call_agent")
async def fake_agent(agent: str, data: dict) -> dict:
    if agent == "triage":
        return {"category": "damaged", "wants": "refund"}
    if agent == "ledger":
        return ORDERS[int(data["order_id"])]
    if agent == "policy":
        o = data["order"]
        d = "deny" if o["status"] == "returned" else "human" if o["amount"] > 5000 else "approve"
        return {"decision": d, "refund_amount": 0 if d == "deny" else o["amount"], "explanation": "rules"}
    return {"subject": "Your refund", "body": "Hi <PERSON>, done."}


@activity.defn(name="issue_refund")
async def fake_refund(case_id: str, order_id: int, amount: float, payment_seconds: float) -> dict:
    replay = case_id in REFUNDS
    REFUNDS.setdefault(case_id, amount)
    return {"amount": REFUNDS[case_id], "worker": "test", "attempt": activity.info().attempt, "idempotent_replay": replay}


@activity.defn(name="record_reminder")
async def fake_reminder(case_id: str, n: int) -> None:
    REMINDERS.append(n)


@pytest.fixture
async def env():
    async with await WorkflowEnvironment.start_time_skipping() as e:
        async with Worker(e.client, task_queue="refunds", workflows=[RefundWorkflow], activities=[fake_agent, fake_refund, fake_reminder]):
            yield e


def case(order: int, **cfg) -> dict:
    return {"order_id": order, "name": "Asha Rao", "message": "arrived broken", "config": {"payment_seconds": 2, **cfg}}


async def test_small_refund_is_automatic(env):
    r = await env.client.execute_workflow(RefundWorkflow.run, case(1), id=f"t-{uuid.uuid4()}", task_queue="refunds")
    assert r["decision"] == "approve" and r["refund"]["amount"] == 120.0
    assert r["reply"]["body"].startswith("Hi Asha")


async def test_returned_order_is_denied_without_refund(env):
    r = await env.client.execute_workflow(RefundWorkflow.run, case(3), id=f"t-{uuid.uuid4()}", task_queue="refunds")
    assert r["decision"] == "deny" and r["refund"] == {}


async def test_large_refund_waits_for_a_person_with_reminders(env):
    REMINDERS.clear()
    h = await env.client.start_workflow(RefundWorkflow.run, case(2, remind_minutes=30), id=f"t-{uuid.uuid4()}", task_queue="refunds")
    await env.sleep(95 * 60)  # 3 reminders in 95 minutes
    s = await h.query(RefundWorkflow.status)
    assert s["stage"] == "awaiting_approval" and len(REMINDERS) == 3
    await h.signal(RefundWorkflow.decide, {"approve": True, "by": "admin"})
    r = await h.result()
    assert r["decision"] == "approve" and r["refund"]["amount"] == 9000.0


async def test_no_decision_within_the_window_denies(env):
    h = await env.client.start_workflow(RefundWorkflow.run, case(2, remind_minutes=600, approval_hours=24), id=f"t-{uuid.uuid4()}", task_queue="refunds")
    r = await h.result()
    assert r["decision"] == "deny"
    assert any(s["step"] == "human" and s["result"]["by"] == "deadline" for s in (await h.query(RefundWorkflow.status))["steps"])


async def test_agent_error_fails_the_case(env):
    ORDERS[4] = {"error": "ledger down"}
    with pytest.raises(WorkflowFailureError):
        await env.client.execute_workflow(RefundWorkflow.run, case(4), id=f"t-{uuid.uuid4()}", task_queue="refunds")
