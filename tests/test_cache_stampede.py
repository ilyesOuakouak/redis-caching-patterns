import asyncio
from app.api import products as products_api
from app.repositories import product as product_repo


async def test_concurrent_requests_on_empty_cache_cause_one_db_read(client, product, monkeypatch):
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