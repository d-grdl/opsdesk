from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import literal, select, union_all

from opsdesk.auth import operator
from opsdesk.db import Db
from opsdesk.models import Capture, Delivery, Hook

router = APIRouter(prefix="/api", dependencies=[Depends(operator)], tags=["activity"])


class ActivityItem(BaseModel):
    id: UUID
    time: datetime
    hook_id: UUID
    name: str
    kind: Literal["capture", "delivery"]
    detail: str


@router.get("/activity")
async def activity(db: Db) -> list[ActivityItem]:
    captures = (
        select(
            Capture.id,
            Capture.received_at.label("time"),
            Capture.hook_id,
            Hook.name,
            literal("capture").label("kind"),
            Capture.method.label("detail"),
        )
        .join(Hook, Hook.id == Capture.hook_id)
        .order_by(Capture.received_at.desc())
        .limit(12)
    )
    deliveries = (
        select(
            Delivery.id,
            Delivery.created_at.label("time"),
            Capture.hook_id,
            Hook.name,
            literal("delivery").label("kind"),
            Delivery.state.label("detail"),
        )
        .join(Capture, Capture.id == Delivery.capture_id)
        .join(Hook, Hook.id == Capture.hook_id)
        .order_by(Delivery.created_at.desc())
        .limit(12)
    )
    recent = union_all(captures, deliveries).subquery()
    result = await db.execute(select(recent).order_by(recent.c.time.desc()).limit(12))
    return [ActivityItem.model_validate(item) for item in result.mappings()]
