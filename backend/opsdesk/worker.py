import asyncio
import contextlib
import logging
import signal
from datetime import timedelta
from uuid import uuid4

from prometheus_client import Counter, Histogram, start_http_server
from redis.exceptions import RedisError
from sqlalchemy import delete, select, tuple_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk.cache import redis
from opsdesk.config import config
from opsdesk.db import engine, now, sessions
from opsdesk.events import publish
from opsdesk.logging import configure_logging
from opsdesk.models import Capture, Delivery, Incident, Sample, Target
from opsdesk.outbound import OutboundError, request
from opsdesk.schemas import Reading, SettingsInput
from opsdesk.settings import preferences
from opsdesk.ssh import collect

log = logging.getLogger(__name__)
checks = Counter("opsdesk_checks_total", "Completed infrastructure checks", ["kind", "outcome"])
check_time = Histogram("opsdesk_check_seconds", "Infrastructure check execution time", ["kind"])


async def claim() -> list[Target]:
    async with sessions().begin() as db:
        time = now()
        jobs = list(
            await db.scalars(
                select(Target)
                .where(Target.enabled, Target.next_check <= time)
                .order_by(Target.next_check)
                .limit(config().worker_concurrency)
                .with_for_update(skip_locked=True)
            )
        )
        for target in jobs:
            target.lease = uuid4()
            target.next_check = time + timedelta(seconds=60)
        return jobs


async def check(target: Target) -> Reading:
    if target.kind == "server":
        return await collect(target)
    try:
        code, elapsed, expiry = await request(str(target.config["url"]), "GET", check_tls=True)
    except OutboundError as exc:
        return Reading(ok=False, error=str(exc))
    expected = target.config["expected_status"]
    return Reading(
        ok=code == expected,
        status_code=code,
        duration_ms=elapsed,
        tls_expires_at=expiry,
        error=None if code == expected else f"Expected HTTP {expected}, received {code}",
    )


async def reconcile(
    db: AsyncSession,
    target: Target,
    result: Reading,
    options: SettingsInput,
) -> None:
    time = now()
    conditions: dict[str, str | None] = {
        "availability": None
        if result.ok or not options.availability_alerts
        else (result.error or "Target unavailable"),
    }
    for rule, value, threshold in (
        ("cpu", result.cpu, options.cpu_threshold),
        ("ram", result.ram, options.ram_threshold),
        ("disk", result.disk, options.disk_threshold),
    ):
        if value is not None or not threshold:
            conditions[rule] = (
                f"{rule.upper()} usage is {value:g}%"
                if value is not None and threshold and value >= threshold
                else None
            )
    if result.tls_expires_at or not options.tls_warning_days:
        conditions["tls"] = (
            "TLS certificate approaching expiration"
            if result.tls_expires_at
            and options.tls_warning_days
            and result.tls_expires_at - time <= timedelta(days=options.tls_warning_days)
            else None
        )

    active = {
        item.rule: item
        for item in await db.scalars(
            select(Incident).where(Incident.target_id == target.id, Incident.resolved_at.is_(None))
        )
    }
    for rule, message in conditions.items():
        if message and rule not in active:
            db.add(Incident(target_id=target.id, rule=rule, summary=message, opened_at=time))
        elif message is None and rule in active:
            active[rule].resolved_at = time


async def execute(job: Target) -> None:
    try:
        with check_time.labels(job.kind).time():
            result = await check(job)
        async with sessions().begin() as db:
            target = await db.get(Target, job.id, with_for_update=True)
            if not target or target.lease != job.lease:
                return
            finished = now()
            target.latest = result.model_dump(mode="json")
            target.checked_at = finished
            target.next_check = finished + timedelta(seconds=target.interval)
            target.lease = None
            db.add(Sample(target_id=target.id, time=finished, result=target.latest))
            await reconcile(db, target, result, await preferences(db))
        checks.labels(job.kind, "ok" if result.ok else "failed").inc()
        await publish("infrastructure")
    except Exception:
        log.exception("Check failed before results could be saved")


async def retention() -> None:
    async with sessions().begin() as db:
        options = await preferences(db)
        time = now()
        samples_before = time - timedelta(days=options.sample_retention_days)
        captures_before = time - timedelta(days=options.capture_retention_days)
        await db.execute(
            delete(Sample).where(
                tuple_(Sample.time, Sample.target_id).in_(
                    select(Sample.time, Sample.target_id)
                    .where(Sample.time < samples_before)
                    .order_by(Sample.time, Sample.target_id)
                    .limit(10000)
                )
            )
        )
        await db.execute(
            delete(Capture).where(
                Capture.id.in_(
                    select(Capture.id)
                    .where(Capture.received_at < captures_before)
                    .order_by(Capture.received_at)
                    .limit(5000)
                )
            )
        )
        await db.execute(
            update(Delivery)
            .where(Delivery.state == "pending", Delivery.created_at < time - timedelta(minutes=2))
            .values(state="unknown", error="Delivery outcome could not be recorded")
        )


async def work() -> None:
    cleanup_due = now()
    heartbeat_due = now()
    try:
        while True:
            try:
                if now() >= heartbeat_due:
                    try:
                        await redis().setex("opsdesk:worker", 45, "online")
                    except RedisError:
                        log.warning("Worker heartbeat unavailable")
                    heartbeat_due = now() + timedelta(seconds=10)
                if now() >= cleanup_due:
                    await retention()
                    cleanup_due = now() + timedelta(minutes=5)
                jobs = await claim()
                if jobs:
                    await asyncio.gather(*(execute(job) for job in jobs))
                else:
                    await asyncio.sleep(2)
            except (SQLAlchemyError, RedisError, OSError):
                log.exception("Worker dependency unavailable")
                await asyncio.sleep(5)
    finally:
        await redis().aclose()
        await engine().dispose()


async def run_until_shutdown() -> None:
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(work())
    with contextlib.suppress(NotImplementedError):
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    await task


def main() -> None:
    configure_logging()
    start_http_server(9101, addr=config().worker_metrics_host)
    with contextlib.suppress(KeyboardInterrupt, asyncio.CancelledError):
        asyncio.run(run_until_shutdown())


if __name__ == "__main__":
    main()
