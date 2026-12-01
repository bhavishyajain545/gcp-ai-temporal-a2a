"""Temporal worker for task queue `refunds`: RefundWorkflow + its activities. Two replicas; either can die."""
from __future__ import annotations

import asyncio
import os

from temporalio.client import Client
from temporalio.worker import Worker

import activities
from workflows import RefundWorkflow

TEMPORAL = os.environ.get("TEMPORAL_ADDRESS", "temporal-frontend.temporal.svc.cluster.local:7233")
NAMESPACE = os.environ.get("TEMPORAL_NAMESPACE", "refunds")


async def main() -> None:
    await activities.ensure_schema()
    client = await Client.connect(TEMPORAL, namespace=NAMESPACE)
    worker = Worker(client, task_queue="refunds", workflows=[RefundWorkflow],
                    activities=[activities.call_agent, activities.issue_refund, activities.record_reminder],
                    identity=f"refund-worker@{os.environ.get('HOSTNAME', 'local')}")
    print(f"worker {worker} polling task queue refunds on {TEMPORAL}/{NAMESPACE}", flush=True)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
