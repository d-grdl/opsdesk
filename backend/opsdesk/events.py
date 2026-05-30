import asyncio
import logging
from contextlib import suppress

from fastapi import WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError

from opsdesk.auth import websocket_authorized
from opsdesk.cache import redis

CHANNEL = "opsdesk:events"
log = logging.getLogger(__name__)


async def publish(topic: str) -> None:
    try:
        await redis().publish(CHANNEL, topic)
    except RedisError:
        log.warning("Live update unavailable")


async def feed(socket: WebSocket) -> None:
    try:
        if not await websocket_authorized(socket):
            await socket.close(1008)
            return
        async with redis().pubsub() as stream:
            await stream.subscribe(CHANNEL)
            await socket.accept()
            await socket.send_text("ready")

            async def forward() -> None:
                while True:
                    event = await stream.get_message(ignore_subscribe_messages=True, timeout=5)
                    if event:
                        async with asyncio.timeout(10):
                            await socket.send_text(event["data"].decode())

            async def receive() -> None:
                while (await socket.receive())["type"] != "websocket.disconnect":
                    pass
                raise WebSocketDisconnect()

            async def watchdog() -> None:
                while True:
                    await asyncio.sleep(15)
                    if not await websocket_authorized(socket):
                        return

            tasks = [asyncio.create_task(fn()) for fn in (forward, receive, watchdog)]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                await socket.close(1008)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except (WebSocketDisconnect, OSError):
        pass
    except (RedisError, TimeoutError):
        log.warning("Live update connection lost")
        with suppress(WebSocketDisconnect, OSError):
            await socket.close(1011)
