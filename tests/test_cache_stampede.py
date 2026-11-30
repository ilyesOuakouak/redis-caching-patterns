import asyncio

from app.api import products as products_api
from app.core.cache import (
    product_cache_key,
    CACHE_TTL_SECONDS,
    CACHE_TTL_JITTER_SECONDS,
)
from app.repositories import product as product_repo

from decimal import Decimal
from app.core.database import SessionLocal
from app.models import Product


async def test_concurrent_requests_on_empty_cache_cause_one_db_read(
    client, product, monkeypatch
):
    real_read = product_repo.get_product_from_db

    async def slow_read(session, product_id):
        await asyncio.sleep(0.3)
        return await real_read(session, product_id)

    monkeypatch.setattr(products_api, "get_product_from_db", slow_read)

    responses = await asyncio.gather(
        *[client.get(f"/products/{product.id}") for _ in range(80)]
    )

    for response in responses:
        assert response.status_code == 200

    assert product_repo.db_reads == 1


async def test_cached_products_get_different_ttls(client, redis):
    async with SessionLocal() as session:
        products = [
            Product(name=f"Product {i}", price=Decimal("10.00"), description=None)
            for i in range(20)
        ]
        session.add_all(products)
        await session.commit()

    ttls = []

    for product in products:
        response = await client.get(f"/products/{product.id}")

        assert response.status_code == 200

        ttl = await redis.ttl(product_cache_key(product.id))
        ttls.append(ttl)

    lowest = CACHE_TTL_SECONDS - CACHE_TTL_JITTER_SECONDS - 1
    highest = CACHE_TTL_SECONDS + CACHE_TTL_JITTER_SECONDS

    for ttl in ttls:
        assert lowest <= ttl <= highest

    assert len(set(ttls)) > 1
