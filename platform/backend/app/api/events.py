"""SSE endpoint for test progress events."""

import asyncio
import json
from fastapi import APIRouter
from sse_starlette.sse import EventSourceResponse
from app.services.test_manager import get_test_manager

router = APIRouter()
manager = get_test_manager()


@router.get("/run/{run_id}")
async def stream_events(run_id: str):
    """SSE stream for a test run's progress."""

    async def event_generator():
        last_idx = 0
        while True:
            events = manager.get_events(run_id)
            while last_idx < len(events):
                evt = events[last_idx]
                yield {"event": "progress", "data": json.dumps(evt, default=str)}
                last_idx += 1
            if manager.is_finished(run_id):
                break
            await asyncio.sleep(0.5)

    return EventSourceResponse(event_generator())
