import uuid
import asyncio
from fastapi import HTTPException, APIRouter, Depends, Path
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.cache import (
    get_redis,
    product_cache_key,
    CACHE_NOT_FOUND,
    CACHE_NOT_FOUND_TTL_SECONDS,
    product_lock_key,
    LOCK_TTL_MS,
    release_lock,
    LOCK_MAX_WAIT_SECONDS,
    LOCK_WAIT_STEP_SECONDS,
    cache_ttl_with_jitter,
)
from app.repositories.product import get_product_from_db, update_product_in_db
from app.schemas.product import ProductRead, ProductUpdate

INT_MAX = 2_147_483_647

router = APIRouter(prefix="/products", tags=["products"])


@router.get("/{product_id}", response_model=ProductRead)
async def get_product(
    product_id: int = Path(gt=0, le=INT_MAX),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    key = product_cache_key(product_id)
    cached = await redis.get(key)

    if cached == CACHE_NOT_FOUND:
        raise HTTPException(status_code=404, detail="Product not found")

    if cached is not None:
        return ProductRead.model_validate_json(cached)

    lock_key = product_lock_key(product_id)
    token = str(uuid.uuid4())

    acquired = await redis.set(lock_key, token, nx=True, px=LOCK_TTL_MS)

    if acquired:
        try:
            product = await get_product_from_db(session, product_id)

            if product is None:
                await redis.set(key, CACHE_NOT_FOUND, ex=CACHE_NOT_FOUND_TTL_SECONDS)
                raise HTTPException(status_code=404, detail="Product not found")

            product_read = ProductRead.model_validate(product)

            await redis.set(
                key, product_read.model_dump_json(), ex=cache_ttl_with_jitter()
            )

            return product_read
        finally:
            await release_lock(redis, lock_key, token)

    for _ in range(int(LOCK_MAX_WAIT_SECONDS / LOCK_WAIT_STEP_SECONDS)):
        await asyncio.sleep(LOCK_WAIT_STEP_SECONDS)
        cached = await redis.get(key)

        if cached == CACHE_NOT_FOUND:
            raise HTTPException(status_code=404, detail="Product not found")

        if cached is not None:
            return ProductRead.model_validate_json(cached)

    raise HTTPException(status_code=503, detail="Product is being loaded, try again")


@router.put("/{product_id}", response_model=ProductRead)
async def put_product(
    data: ProductUpdate,
    product_id: int = Path(gt=0, le=INT_MAX),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    key = product_cache_key(product_id)

    product = await update_product_in_db(session, product_id, data)

    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    await redis.delete(key)

    return ProductRead.model_validate(product)
