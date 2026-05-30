import asyncio
import base64
import hashlib
import re
import secrets
from datetime import datetime
from typing import Annotated
from uuid import UUID

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import defer
from starlette.requests import ClientDisconnect

from opsdesk.auth import operator
from opsdesk.cache import limited
from opsdesk.config import config
from opsdesk.db import Db, now
from opsdesk.events import publish
from opsdesk.models import Capture, Delivery, Hook
from opsdesk.outbound import DestinationBlocked, OutboundError, parse_url, request
from opsdesk.schemas import Input, Label

router = APIRouter(prefix="/api/hooks", dependencies=[Depends(operator)], tags=["webhooks"])
ingress = APIRouter(prefix="/hooks", tags=["webhook ingress"])
METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
MAX_BYTES = 256 * 1024
PRIVATE_HEADER = re.compile(
    r"authorization|cookie|token|signature|secret|password|credential|api[-_]?key", re.I
)
CONTENT_ENCODING = {"gzip", "deflate", "br", "identity", "zstd"}
REPLAY_HEADERS = {"content-type", "content-encoding"}


class HookInput(Input):
    name: Label
    enabled: bool = True
    replay_url: str | None = Field(None, max_length=2048)


class HookView(HookInput):
    id: UUID
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class HookCreated(HookView):
    token: str


class CaptureSummary(BaseModel):
    id: UUID
    hook_id: UUID
    method: str
    content_type: str
    size: int
    received_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CapturePage(BaseModel):
    items: list[CaptureSummary]
    next_cursor: UUID | None


class DeliveryView(BaseModel):
    id: UUID
    destination: str
    state: str
    status_code: int | None
    duration_ms: int | None
    error: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CaptureDetails(CaptureSummary):
    headers: list[tuple[str, str]]
    query: str
    body_base64: str
    deliveries: list[DeliveryView]


class ReplayInput(Input):
    delivery_id: UUID
    destination: str = Field(max_length=2048)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def find_hook(db: Db, id: UUID, lock: bool = False) -> Hook:
    item = await db.get(Hook, id, with_for_update=lock)
    if item is None:
        raise HTTPException(404, "Webhook endpoint not found")
    return item


async def find_capture(db: Db, id: UUID, capture_id: UUID) -> Capture:
    item = await db.get(Capture, capture_id)
    if item is None or item.hook_id != id:
        raise HTTPException(404, "Captured request not found")
    return item


def replay_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(parse_url(value))
    except OutboundError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("", response_model=list[HookView])
async def list_hooks(db: Db) -> list[Hook]:
    return list(await db.scalars(select(Hook).order_by(Hook.name, Hook.id)))


@router.post("", status_code=201)
async def create_hook(data: HookInput, db: Db) -> HookCreated:
    token = secrets.token_urlsafe(32)
    item = Hook(
        name=data.name,
        token_hash=token_hash(token),
        enabled=data.enabled,
        replay_url=replay_url(data.replay_url),
    )
    db.add(item)
    await db.commit()
    return HookCreated(**HookView.model_validate(item).model_dump(), token=token)


@router.put("/{id}", response_model=HookView)
async def edit_hook(id: UUID, data: HookInput, db: Db) -> Hook:
    item = await find_hook(db, id, lock=True)
    item.name, item.enabled, item.replay_url = data.name, data.enabled, replay_url(data.replay_url)
    await db.commit()
    return item


@router.post("/{id}/rotate")
async def rotate_token(id: UUID, db: Db) -> HookCreated:
    item = await find_hook(db, id, lock=True)
    token = secrets.token_urlsafe(32)
    item.token_hash = token_hash(token)
    await db.commit()
    return HookCreated(**HookView.model_validate(item).model_dump(), token=token)


@router.delete("/{id}", status_code=204)
async def delete_hook(id: UUID, db: Db) -> None:
    await db.delete(await find_hook(db, id, lock=True))
    await db.commit()


@ingress.api_route("/{id}", methods=METHODS, status_code=202, include_in_schema=False)
async def ingest(id: UUID, incoming: Request, db: Db) -> dict[str, str]:
    client = incoming.client.host if incoming.client else "unknown"
    if await limited(f"ingress:{client}", 600, 60):
        raise HTTPException(429, "Ingress rate limit reached", headers={"Retry-After": "60"})
    supplied = incoming.headers.get("x-opsdesk-token", "")
    if len(supplied) != 43:
        raise HTTPException(404, "Webhook endpoint not found")
    hook = await db.get(Hook, id)
    if (
        not hook
        or not hook.enabled
        or not secrets.compare_digest(token_hash(supplied), hook.token_hash)
    ):
        raise HTTPException(404, "Webhook endpoint not found")
    await db.rollback()  # Release the database connection before reading an untrusted stream.
    if await limited(f"hook:{id}", 120, 60):
        raise HTTPException(429, "Endpoint rate limit reached", headers={"Retry-After": "60"})

    body = bytearray()
    try:
        async with asyncio.timeout(10):
            async for chunk in incoming.stream():
                if len(body) + len(chunk) > MAX_BYTES:
                    raise HTTPException(413, "Webhook body exceeds 256 KiB")
                body.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Webhook body timed out") from exc
    except ClientDisconnect as exc:
        raise HTTPException(400, "Incomplete webhook body") from exc

    incoming_headers = sorted(
        incoming.headers.items(), key=lambda pair: pair[0] not in REPLAY_HEADERS
    )
    headers = [
        (
            name,
            "[redacted]" if PRIVATE_HEADER.search(name) else value[:1024].replace("\0", "\ufffd"),
        )
        for name, value in incoming_headers[:64]
    ]
    current = await db.scalar(select(Hook).where(Hook.id == id).with_for_update(read=True))
    if (
        not current
        or not current.enabled
        or not secrets.compare_digest(token_hash(supplied), current.token_hash)
    ):
        raise HTTPException(404, "Webhook endpoint not found")
    item = Capture(
        hook_id=id,
        method=incoming.method,
        size=len(body),
        content_type=incoming.headers.get("content-type", "")[:256].replace("\0", "\ufffd"),
        headers=headers,
        query=incoming.scope["query_string"][:4096].decode("latin-1").replace("\0", "\ufffd"),
        body=config().cipher.encrypt(bytes(body)),
    )
    db.add(item)
    await db.commit()
    await publish(f"hook:{id}")
    return {"id": str(item.id)}


@router.get("/{id}/captures")
async def list_captures(
    id: UUID,
    db: Db,
    method: Annotated[str | None, Query(max_length=8)] = None,
    content_type: Annotated[str | None, Query(max_length=100)] = None,
    after: datetime | None = None,
    cursor: UUID | None = None,
) -> CapturePage:
    await find_hook(db, id)
    query = (
        select(Capture)
        .options(defer(Capture.body), defer(Capture.headers), defer(Capture.query))
        .where(Capture.hook_id == id)
    )
    if method:
        query = query.where(Capture.method == method.upper())
    if content_type:
        query = query.where(Capture.content_type.icontains(content_type, autoescape=True))
    if after:
        if after.tzinfo is None:
            raise HTTPException(422, "Include a timezone for the start date")
        query = query.where(Capture.received_at >= after)
    if cursor:
        boundary = (
            await db.execute(
                select(Capture.received_at, Capture.id).where(
                    Capture.hook_id == id, Capture.id == cursor
                )
            )
        ).one_or_none()
        if boundary is None:
            raise HTTPException(404, "History cursor expired")
        query = query.where(tuple_(Capture.received_at, Capture.id) < tuple_(*boundary))
    rows = (
        await db.scalars(query.order_by(Capture.received_at.desc(), Capture.id.desc()).limit(51))
    ).all()
    return CapturePage(
        items=[CaptureSummary.model_validate(row) for row in rows[:50]],
        next_cursor=rows[49].id if len(rows) > 50 else None,
    )


@router.get("/{id}/captures/{capture_id}")
async def capture_details(id: UUID, capture_id: UUID, db: Db) -> CaptureDetails:
    item = await find_capture(db, id, capture_id)
    deliveries = await db.scalars(
        select(Delivery)
        .where(Delivery.capture_id == item.id)
        .order_by(Delivery.created_at.desc())
        .limit(100)
    )
    try:
        body = config().cipher.decrypt(item.body)
    except InvalidToken as exc:
        raise HTTPException(503, "Capture encryption key unavailable") from exc
    return CaptureDetails(
        **CaptureSummary.model_validate(item).model_dump(),
        headers=item.headers,
        query=item.query,
        body_base64=base64.b64encode(body).decode(),
        deliveries=[DeliveryView.model_validate(delivery) for delivery in deliveries],
    )


def replay_headers(item: Capture) -> dict[str, str]:
    types = [value for name, value in item.headers if name.lower() == "content-type"]
    encodings = [value for name, value in item.headers if name.lower() == "content-encoding"]
    content_type = types[0] if types else item.content_type
    if (
        len(types) > 1
        or len(content_type) >= 1024
        or any(not (" " <= char <= "~" or char == "\t") for char in content_type)
    ):
        raise HTTPException(422, "Captured Content-Type cannot be replayed safely")
    codings = [coding.strip().lower() for value in encodings for coding in value.split(",")]
    if any(len(value) >= 1024 for value in encodings) or any(
        coding not in CONTENT_ENCODING for coding in codings
    ):
        raise HTTPException(422, "Captured Content-Encoding is unsupported")
    headers = {"Content-Type": content_type} if content_type else {}
    if codings:
        headers["Content-Encoding"] = ", ".join(codings)
    return headers


@router.post("/{id}/captures/{capture_id}/replay", response_model=DeliveryView)
async def replay(id: UUID, capture_id: UUID, data: ReplayInput, db: Db) -> Delivery:
    hook = await find_hook(db, id, lock=True)
    item = await find_capture(db, id, capture_id)
    previous = await db.get(Delivery, data.delivery_id)
    if previous:
        if previous.capture_id == capture_id and previous.destination == data.destination:
            return previous
        raise HTTPException(409, "Delivery ID is unavailable")
    if not hook.enabled or not hook.replay_url or hook.replay_url != data.destination:
        raise HTTPException(409, "Confirm the current replay destination")
    if await limited("replay", 30, 60):
        raise HTTPException(429, "Replay rate limit reached", headers={"Retry-After": "60"})
    try:
        body = config().cipher.decrypt(item.body)
    except InvalidToken as exc:
        raise HTTPException(503, "Capture encryption key unavailable") from exc
    headers = replay_headers(item)

    delivery_id = await db.scalar(
        insert(Delivery)
        .values(
            id=data.delivery_id,
            capture_id=item.id,
            destination=hook.replay_url,
            state="pending",
            created_at=now(),
        )
        .on_conflict_do_nothing(index_elements=[Delivery.id])
        .returning(Delivery.id)
    )
    await db.commit()
    delivery = await db.get(Delivery, data.delivery_id)
    if (
        delivery is None
        or delivery.capture_id != capture_id
        or delivery.destination != data.destination
    ):
        raise HTTPException(409, "Delivery ID is unavailable")
    if delivery_id is None:
        return delivery

    # Release the read transaction before network I/O. The recorded pending row survives crashes.
    destination, method = delivery.destination, item.method
    db.expunge(delivery)
    await db.rollback()
    try:
        code, duration, _ = await request(destination, method, data=body, headers=headers)
        values: dict[str, object] = {
            "state": "delivered" if 200 <= code < 300 else "failed",
            "status_code": code,
            "duration_ms": duration,
        }
    except DestinationBlocked as exc:
        values = {"state": "failed", "error": str(exc)}
    except OutboundError as exc:
        values = {"state": "unknown", "error": str(exc)}
    delivery = await db.get(Delivery, data.delivery_id, with_for_update=True)
    if delivery is None:
        raise HTTPException(409, "Capture was deleted during delivery")
    for key, result_value in values.items():
        setattr(delivery, key, result_value)
    await db.commit()
    await publish(f"hook:{id}")
    return delivery
