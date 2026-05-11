from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk.auth import operator
from opsdesk.db import Db
from opsdesk.models import Command, Preferences
from opsdesk.schemas import CommandInput, CommandView, SettingsInput

router = APIRouter(prefix="/api", dependencies=[Depends(operator)], tags=["settings"])


async def preferences(db: AsyncSession) -> SettingsInput:
    item = await db.get(Preferences, 1)
    return SettingsInput.model_validate(item.values) if item else SettingsInput.model_validate({})


@router.get("/settings")
async def read_settings(db: Db) -> SettingsInput:
    return await preferences(db)


@router.put("/settings")
async def write_settings(data: SettingsInput, db: Db) -> SettingsInput:
    values = data.model_dump()
    await db.execute(
        insert(Preferences)
        .values(id=1, values=values)
        .on_conflict_do_update(index_elements=[Preferences.id], set_={"values": values})
    )
    await db.commit()
    return data


@router.get("/commands", response_model=list[CommandView])
async def commands(db: Db) -> list[Command]:
    return list(await db.scalars(select(Command).order_by(Command.name)))


async def save_command(db: Db, item: Command, data: CommandInput) -> Command:
    item.name = data.name
    item.text = data.text
    try:
        await db.commit()
    except IntegrityError as exc:
        raise HTTPException(409, "A command with that name already exists") from exc
    return item


@router.post("/commands", response_model=CommandView, status_code=201)
async def create_command(data: CommandInput, db: Db) -> Command:
    item = Command()
    db.add(item)
    return await save_command(db, item, data)


@router.put("/commands/{command_id}", response_model=CommandView)
async def edit_command(command_id: UUID, data: CommandInput, db: Db) -> Command:
    item = await db.get(Command, command_id, with_for_update=True)
    if item is None:
        raise HTTPException(404, "Command not found")
    return await save_command(db, item, data)


@router.delete("/commands/{command_id}", status_code=204)
async def delete_command(command_id: UUID, db: Db) -> None:
    item = await db.get(Command, command_id, with_for_update=True)
    if item is None:
        raise HTTPException(404, "Command not found")
    await db.delete(item)
    await db.commit()
