"""WebSocket endpoint streaming live task events."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from codesentinel.api.access import allowed
from codesentinel.core.errors import NotFoundError

router = APIRouter(tags=["websocket"])


@router.websocket("/api/v1/ws/tasks/{task_id}")
async def task_events_ws(websocket: WebSocket, task_id: str, after_id: int | None = None) -> None:
    container = websocket.app.state.container
    if not allowed(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        container.audits.get(task_id)
    except NotFoundError:
        await websocket.send_json(
            {"kind": "error", "code": "not_found", "message": f"task not found: {task_id}"}
        )
        await websocket.close(code=4404)
        return
    sub = container.events.subscribe(task_id)
    disconnect = asyncio.create_task(websocket.receive())
    try:
        backlog = container.audits.events(task_id, after_id=after_id, limit=500)
        for event in backlog:
            await websocket.send_json({"kind": "event", **event})
        last_id = int(backlog[-1]["id"] or 0) if backlog else int(after_id or 0)
        await websocket.send_json({"kind": "ready", "task_id": task_id, "last_event_id": last_id})
        # SQLite/PostgreSQL are authoritative: queue delivery is only a wakeup.
        idle = 0
        while True:
            if disconnect.done():
                if disconnect.result()["type"] == "websocket.disconnect":
                    break
                disconnect = asyncio.create_task(websocket.receive())
            if len(backlog) < 500:
                try:
                    await asyncio.wait_for(sub.queue.get(), timeout=0.75)
                except TimeoutError:
                    idle += 1
            backlog = container.audits.events(task_id, after_id=last_id, limit=500)
            for event in backlog:
                await websocket.send_json({"kind": "event", **event})
                last_id = int(event["id"])
                idle = 0
            if idle >= 25:
                await websocket.send_json(
                    {"kind": "heartbeat", "ts": datetime.now(UTC).isoformat()}
                )
                idle = 0
    except WebSocketDisconnect:
        pass
    finally:
        container.events.unsubscribe(sub)
        disconnect.cancel()
        await asyncio.gather(disconnect, return_exceptions=True)
