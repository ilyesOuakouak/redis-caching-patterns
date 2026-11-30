import random

from redis.asyncio import Redis
from app.core.config import settings

CACHE_TTL_SECONDS = 10 * 60
CACHE_NOT_FOUND = "__not_found__"
CACHE_NOT_FOUND_TTL_SECONDS = 1 * 60

LOCK_TTL_MS = 5000
LOCK_WAIT_STEP_SECONDS = 0.05
LOCK_MAX_WAIT_SECONDS = 1.0

CACHE_TTL_JITTER_SECONDS = 60

RELEASE_LOCK_SCRIPT = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""

redis_client = Redis.from_url(settings.redis_url, decode_responses=True)


def get_redis() -> Redis:
    return redis_client


def product_cache_key(product_id: int) -> str:
    return f"product:{product_id}"


def product_lock_key(product_id: int) -> str:
    return f"lock:product:{product_id}"


async def release_lock(redis: Redis, lock_key: str, token: str) -> None:
    await redis.eval(RELEASE_LOCK_SCRIPT, 1, lock_key, token)


def cache_ttl_with_jitter() -> int:
    return CACHE_TTL_SECONDS + random.randint(
        -CACHE_TTL_JITTER_SECONDS, CACHE_TTL_JITTER_SECONDS
    )
