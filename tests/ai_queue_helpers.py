"""Drive the durable `wows_ai_summary` queue in tests the way WorkerRunner does."""

from __future__ import annotations

from typing import Any


async def drain_ai_queue(dbm: Any, svc: Any, accounts: Any, events: Any = None, *, worker_id: str = "test-ai") -> int:
    """Run every ready AI summary job once (ack or retry like the worker); returns how many ran."""
    q = dbm.ai_summary_queue
    ran = 0
    while (job := q.claim_one(worker_id)) is not None:
        ran += 1
        action, delay = await svc.run_queued_job(
            job.payload or {}, accounts_repo=accounts, events=events,
            attempt=int(job.attempts or 1), max_attempts=int(job.max_attempts or 1),
        )
        if action == "retry":
            job.retry(int(delay), "transient_llm")
        else:
            job.ack()
    return ran
