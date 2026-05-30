from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Interval, func, literal, select, update
from sqlalchemy.exc import IntegrityError

from opsdesk.auth import operator
from opsdesk.cache import redis
from opsdesk.db import Db, now
from opsdesk.models import Hook, Incident, Sample, Target
from opsdesk.outbound import OutboundError, parse_url
from opsdesk.schemas import IncidentView, SampleView, ServerInput, TargetInput, TargetView
from opsdesk.ssh import SSHError, credentials

router = APIRouter(prefix="/api", dependencies=[Depends(operator)], tags=["infrastructure"])


async def get_target(db: Db, target_id: UUID, lock: bool = False) -> Target:
    target = await db.get(Target, target_id, with_for_update=lock)
    if target is None:
        raise HTTPException(404, "Target not found")
    return target


async def configure(db: Db, data: TargetInput, target: Target | None) -> Target:
    if target and target.kind != data.kind:
        raise HTTPException(422, "Target type cannot change")
    if isinstance(data, ServerInput):
        try:
            secret = credentials(data, target)
        except SSHError as exc:
            raise HTTPException(422, str(exc)) from exc
        values = data.model_dump(include={"host", "port", "username", "host_key", "auth_method"})
        server_id = None
    else:
        try:
            values = {"url": str(parse_url(data.url)), "expected_status": data.expected_status}
        except OutboundError as exc:
            raise HTTPException(422, str(exc)) from exc
        secret = None
        server_id = data.server_id
        if server_id:
            parent = await get_target(db, server_id)
            if parent.kind != "server":
                raise HTTPException(422, "Select an SSH server")
    if target is None:
        target = Target(kind=data.kind)
        db.add(target)
    elif not data.enabled or target.config != values or target.credential != secret:
        await db.execute(
            update(Incident)
            .where(Incident.target_id == target.id, Incident.resolved_at.is_(None))
            .values(resolved_at=now())
        )
        target.latest = None
        target.checked_at = None
    target.config = values
    target.credential = secret
    target.server_id = server_id
    target.name = data.name
    target.interval = data.interval
    target.enabled = data.enabled
    target.lease = None
    target.next_check = now()
    try:
        await db.commit()
    except IntegrityError as exc:
        if server_id and getattr(exc.orig, "sqlstate", None) == "23503":
            raise HTTPException(409, "The selected SSH server was deleted") from exc
        raise
    return target


@router.get("/targets", response_model=list[TargetView])
async def list_targets(db: Db) -> list[Target]:
    return list(await db.scalars(select(Target).order_by(Target.name, Target.id)))


@router.post("/targets", response_model=TargetView, status_code=201)
async def create_target(data: TargetInput, db: Db) -> Target:
    return await configure(db, data, None)


@router.put("/targets/{target_id}", response_model=TargetView)
async def edit_target(target_id: UUID, data: TargetInput, db: Db) -> Target:
    return await configure(db, data, await get_target(db, target_id, lock=True))


@router.delete("/targets/{target_id}", status_code=204)
async def delete_target(target_id: UUID, db: Db) -> None:
    await db.delete(await get_target(db, target_id, lock=True))
    await db.commit()


@router.post("/targets/{target_id}/check", status_code=204)
async def check_now(target_id: UUID, db: Db) -> None:
    target = await get_target(db, target_id, lock=True)
    if not target.enabled:
        raise HTTPException(409, "Monitoring is paused")
    if target.lease is not None and target.next_check > now():
        return
    target.next_check = now()
    await db.commit()


@router.get("/targets/{target_id}/samples", response_model=list[SampleView])
async def samples(target_id: UUID, db: Db, hours: int = Query(24, ge=1, le=168)) -> list[Sample]:
    await get_target(db, target_id)
    bucket = func.date_bin(
        literal(timedelta(seconds=max(1, hours * 3600 // 480)), type_=Interval()),
        Sample.time,
        datetime(2000, 1, 1, tzinfo=UTC),
    )
    rows = await db.scalars(
        select(Sample)
        .where(Sample.target_id == target_id, Sample.time >= now() - timedelta(hours=hours))
        .distinct(bucket)
        .order_by(bucket, Sample.time.desc())
    )
    return list(rows)


@router.get("/incidents", response_model=list[IncidentView])
async def incidents(
    db: Db,
    target_id: UUID | None = None,
    active: bool = False,
) -> list[Incident]:
    query = select(Incident).order_by(Incident.opened_at.desc()).limit(200)
    if active:
        query = query.where(Incident.resolved_at.is_(None))
    if target_id is not None:
        query = query.where(Incident.target_id == target_id)
    return list(await db.scalars(query))


@router.post("/incidents/{incident_id}/acknowledge", status_code=204)
async def acknowledge(incident_id: UUID, db: Db) -> None:
    incident = await db.get(Incident, incident_id, with_for_update=True)
    if not incident:
        raise HTTPException(404, "Incident not found")
    if incident.acknowledged_at is None:
        incident.acknowledged_at = now()
        await db.commit()


@router.get("/overview")
async def overview(db: Db) -> dict[str, int | bool]:
    return {
        "servers": int(
            await db.scalar(select(func.count()).select_from(Target).where(Target.kind == "server"))
            or 0
        ),
        "endpoints": int(
            await db.scalar(select(func.count()).select_from(Target).where(Target.kind == "http"))
            or 0
        ),
        "hooks": int(await db.scalar(select(func.count()).select_from(Hook)) or 0),
        "active_incidents": int(
            await db.scalar(
                select(func.count()).select_from(Incident).where(Incident.resolved_at.is_(None))
            )
            or 0
        ),
        "worker_online": bool(await redis().exists("opsdesk:worker")),
    }
