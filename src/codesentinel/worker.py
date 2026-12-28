"""Single-host worker: immutable queue requests, cooperative shutdown and explicit recovery."""

from __future__ import annotations

import argparse
import asyncio
import signal

from sqlalchemy import select

from codesentinel.core.errors import ConflictError
from codesentinel.core.logging import get_logger
from codesentinel.services.container import AppContainer, build_container
from codesentinel.storage.models import AuditTask


async def claim_one(app: AppContainer, *, recover: bool = False) -> str | None:
    with app.db.session() as s:
        tasks = s.scalars(
            select(AuditTask)
            .where(AuditTask.status.in_(["pending", "running"] if recover else ["pending"]))
            .order_by(AuditTask.created_at)
        ).all()
    for task in tasks:
        key, status, config = task.id, task.status, task.config_json
        if status == "pending" and not (config or {}).get("queued"):
            continue
        try:
            await app.workflow.run(key, resume=status == "running", expected=status)
        except ConflictError:
            continue
        return str(key)
    return None


async def serve(*, once: bool, recover: bool) -> None:
    app = build_container()
    done = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, done.set)
    try:
        while not done.is_set():
            key = await claim_one(app, recover=recover)
            if key:
                get_logger(__name__).info("worker processed %s", key)
            if once:
                break
            if key is None:
                try:
                    await asyncio.wait_for(done.wait(), timeout=1)
                except TimeoutError:
                    continue
    finally:
        app.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Process at most one job")
    parser.add_argument(
        "--recover",
        action="store_true",
        help="Include interrupted running jobs without a live lease",
    )
    args = parser.parse_args()
    asyncio.run(serve(once=args.once, recover=args.recover))


if __name__ == "__main__":
    main()
