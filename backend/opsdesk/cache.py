from functools import lru_cache

from redis.asyncio import Redis

from opsdesk.config import config

RATE_LIMIT = """
local hits = redis.call('INCR', KEYS[1])
if hits == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return hits
"""


@lru_cache
def redis() -> Redis:
    return Redis.from_url(
        config().redis_url.get_secret_value(), socket_connect_timeout=3, socket_timeout=5
    )


async def limited(key: str, maximum: int, seconds: int) -> bool:
    hits: int = await redis().eval(RATE_LIMIT, 1, f"opsdesk:rate:{key}", seconds)
    return hits > maximum
