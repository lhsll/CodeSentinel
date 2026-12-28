"""In-process event bus with optional persistence and async subscriptions (WebSocket)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact_obj

_log = get_logger(__name__)


@dataclass
class Event:
    type: str
    task_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    id: int | None = None
    ts: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "task_id": self.task_id,
            "payload": self.payload,
            "ts": self.ts,
        }


@dataclass
class Subscription:
    task_id: str | None
    queue: asyncio.Queue[Event]
    loop: asyncio.AbstractEventLoop


PersistFn = Callable[[str, str | None, dict[str, Any]], int | None]


class EventBus:
    def __init__(self, persist: PersistFn | None = None, *, history_limit: int = 500) -> None:
        self._persist = persist
        self._history: deque[Event] = deque(maxlen=history_limit)
        self._subs: list[Subscription] = []
        self._lock = threading.Lock()

    def publish(
        self, event_type: str, task_id: str | None = None, payload: dict[str, Any] | None = None
    ) -> Event:
        safe_payload = redact_obj(payload or {})
        assert isinstance(safe_payload, dict)
        event = Event(type=event_type, task_id=task_id, payload=safe_payload)
        if self._persist is not None:
            try:
                event.id = self._persist(event_type, task_id, safe_payload)
            except Exception as exc:  # persistence failure must never break the workflow
                event.id = None
                _log.warning("event persistence failed for %s: %s", event_type, exc)
        with self._lock:
            self._history.append(event)
            subs = list(self._subs)
        for sub in subs:
            if sub.task_id is not None and task_id != sub.task_id:
                continue
            try:
                sub.loop.call_soon_threadsafe(_push, sub.queue, event)
            except RuntimeError:
                # Loop closed: subscriber is gone.
                self.unsubscribe(sub)
        return event

    def subscribe(
        self, task_id: str | None = None, *, loop: asyncio.AbstractEventLoop | None = None
    ) -> Subscription:
        sub = Subscription(
            task_id=task_id,
            queue=asyncio.Queue(maxsize=1000),
            loop=loop or asyncio.get_running_loop(),
        )
        with self._lock:
            self._subs.append(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    def history(self, task_id: str | None = None, limit: int = 200) -> list[Event]:
        with self._lock:
            items = [e for e in self._history if task_id is None or e.task_id == task_id]
        return items[-limit:]


def _push(queue: asyncio.Queue[Event], event: Event) -> None:
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(event)
        return
    with contextlib.suppress(asyncio.QueueEmpty):
        queue.get_nowait()
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(event)
