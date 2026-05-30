import asyncio
import logging
from contextlib import suppress
from typing import Literal
from uuid import UUID

import asyncssh
from fastapi import WebSocket, WebSocketDisconnect
from pydantic import Field, ValidationError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from opsdesk.auth import websocket_authorized
from opsdesk.db import sessions
from opsdesk.models import Target
from opsdesk.schemas import Input
from opsdesk.ssh import SSHError, connect

log = logging.getLogger(__name__)
slots = asyncio.Semaphore(4)


class TerminalMessage(Input):
    type: Literal["input", "resize"]
    data: str = Field("", max_length=16384)
    cols: int = Field(80, ge=2, le=500)
    rows: int = Field(24, ge=2, le=300)


async def terminal(socket: WebSocket, target_id: UUID) -> None:
    try:
        if not await websocket_authorized(socket):
            await socket.close(1008)
            return
        async with sessions()() as db:
            target = await db.get(Target, target_id)
    except (RedisError, SQLAlchemyError):
        log.warning("Terminal dependency unavailable")
        await socket.close(1013)
        return
    if target is None or target.kind != "server":
        await socket.close(1008)
        return

    await socket.accept()
    if slots.locked():
        await socket.send_json({"error": "All terminal slots are in use"})
        await socket.close(1013)
        return
    async with slots:
        try:
            async with (
                asyncio.timeout(3600),
                connect(target) as connection,
                connection.create_process(
                    term_type="xterm-256color",
                    term_size=(80, 24),
                    encoding=None,
                    stderr=asyncssh.STDOUT,
                ) as process,
            ):
                log.info("Terminal opened for target %s", target_id)
                await socket.send_json({"ready": True})

                async def output() -> None:
                    while chunk := await process.stdout.read(8192):
                        async with asyncio.timeout(10):
                            await socket.send_bytes(chunk)

                async def input_stream() -> None:
                    while True:
                        frame = await socket.receive()
                        if frame["type"] == "websocket.disconnect":
                            raise WebSocketDisconnect(frame["code"])
                        if (text := frame.get("text")) is None:
                            raise SSHError("Expected a text message")
                        message = TerminalMessage.model_validate_json(text)
                        if message.type == "resize":
                            process.change_terminal_size(message.cols, message.rows)
                        else:
                            process.stdin.write(message.data.encode())
                            await process.stdin.drain()

                async def authorize() -> None:
                    while True:
                        await asyncio.sleep(10)
                        if not await websocket_authorized(socket):
                            raise SSHError("Session expired")

                tasks = [asyncio.create_task(fn()) for fn in (output, input_stream, authorize)]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except WebSocketDisconnect:
            return
        except SSHError as exc:
            with suppress(WebSocketDisconnect, OSError):
                await socket.send_json({"error": str(exc)})
        except (asyncssh.Error, OSError, RedisError, TimeoutError, ValidationError):
            with suppress(WebSocketDisconnect, OSError):
                await socket.send_json({"error": "Terminal session ended"})
        finally:
            log.info("Terminal closed for target %s", target_id)
    with suppress(WebSocketDisconnect, OSError):
        await socket.close()
