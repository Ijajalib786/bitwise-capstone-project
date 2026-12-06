"""Live event stream (server-sent events). Events come from the audit store, so a client that
connects late, or reconnects with Last-Event-ID, sees every step in order."""

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_service
from app.api.service import ApiService
from app.models.state import RunStatus

router = APIRouter()
POLL_SECONDS = 0.5
FINISHED = {
    RunStatus.APPROVED.value,
    RunStatus.REJECTED.value,
    RunStatus.CLARIFICATION_SENT.value,
    RunStatus.FAILED.value,
}


@router.get("/requests/{run_id}/events")
async def events(
    run_id: str,
    request: Request,
    service: Annotated[ApiService, Depends(get_service)],
    follow: bool = True,
    last_event_id: Annotated[str | None, Header()] = None,
    after: int | None = Query(default=None, ge=0),
) -> EventSourceResponse:
    await run_in_threadpool(service.request_status, run_id)  # 404 for an unknown run
    start = (
        after
        if after is not None
        else (int(last_event_id) if (last_event_id or "").isdigit() else 0)
    )

    async def stream():
        seq, last_status = start, None
        while True:
            rows = await run_in_threadpool(service.events_after, run_id, seq)
            for row in rows:
                seq = row["seq"]
                yield {"id": str(seq), "event": "step", "data": json.dumps(row)}
            status = await run_in_threadpool(service.request_status, run_id)
            if status != last_status:
                last_status = status
                yield {"event": "status", "data": json.dumps({"status": status})}
            if not follow or (status in FINISHED and not rows):
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(POLL_SECONDS)

    return EventSourceResponse(stream(), ping=15)
