from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from opsdesk.config import config


def now() -> datetime:
    return datetime.now(UTC)


@lru_cache
def engine() -> AsyncEngine:
    return create_async_engine(
        config().database_url.get_secret_value(),
        pool_pre_ping=True,
        hide_parameters=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=10,
        connect_args={"timeout": 8, "command_timeout": 20},
    )


@lru_cache
def sessions() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine(), expire_on_commit=False)


async def session() -> AsyncIterator[AsyncSession]:
    async with sessions()() as db:
        yield db


Db = Annotated[AsyncSession, Depends(session)]
