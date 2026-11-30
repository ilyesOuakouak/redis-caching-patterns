# redis-caching-patterns

```mermaid
flowchart TD
    A([GET /products/id]) --> B{Valid id?}
    B -- no --> R422[422 invalid id]
    B -- yes --> C[Read product:id<br/>from Redis]
    C --> D{What is in<br/>the cache?}
    D -- product JSON --> HIT[200 from Redis<br/>cache hit]
    D -- __not_found__ --> NHIT[404 from Redis<br/>negative hit]
    D -- nothing --> L[Try to take the lock<br/>SET lock:product:id token NX PX 5000]
    L --> G{Got the lock?}

    subgraph WINNER [" Winner: only one request "]
        W[Read PostgreSQL] --> F{Product<br/>found?}
        F -- yes --> S1[Cache product<br/>TTL 600 s ± 60 s]
        F -- no --> S2[Cache __not_found__<br/>TTL 60 s]
        S1 --> REL[Release the lock<br/>only if the token is mine]
        S2 --> REL
    end

    subgraph WAITERS [" Everyone else "]
        WAIT[Wait 50 ms] --> RE[Read product:id<br/>from Redis again]
        RE --> E{What is in<br/>the cache?}
        E -- nothing --> T{Waited<br/>1 s?}
        T -- no --> WAIT
    end

    G -- yes --> W
    G -- no --> WAIT
    REL --> OK[200 or 404]
    E -- product JSON --> OK2[200 from Redis]
    E -- __not_found__ --> NF2[404 from Redis]
    T -- yes --> R503[503 try again]

    classDef start fill:#1F2937,stroke:#1F2937,color:#FFFFFF,font-weight:bold
    classDef redis fill:#FFEDD5,stroke:#EA580C,stroke-width:2px,color:#7C2D12
    classDef pg fill:#DBEAFE,stroke:#2563EB,stroke-width:2px,color:#1E3A8A
    classDef lock fill:#EDE9FE,stroke:#7C3AED,stroke-width:2px,color:#4C1D95
    classDef decision fill:#FFFFFF,stroke:#6B7280,stroke-width:1.5px,color:#111827
    classDef ok fill:#DCFCE7,stroke:#16A34A,stroke-width:2px,color:#14532D
    classDef err fill:#FEE2E2,stroke:#DC2626,stroke-width:2px,color:#7F1D1D

    class A start
    class C,RE,S1,S2,WAIT redis
    class W pg
    class L,REL lock
    class B,D,G,F,E,T decision
    class HIT,OK,OK2 ok
    class R422,NHIT,NF2,R503 err

    style WINNER fill:#FFF7ED,stroke:#EA580C,stroke-width:1px,stroke-dasharray:5 5,color:#9A3412
    style WAITERS fill:#F9FAFB,stroke:#9CA3AF,stroke-width:1px,stroke-dasharray:5 5,color:#374151
```

```mermaid
flowchart TD
    A([PUT /products/id]) --> B{Valid id<br/>and body?}
    B -- no --> R422[422 invalid input]
    B -- yes --> C[1. Update the row<br/>in PostgreSQL]
    C --> D{Product<br/>exists?}
    D -- no --> R404[404 not found]
    D -- yes --> E[2. Delete product:id<br/>from Redis]
    E --> R200[200 with the new product]

    classDef start fill:#1F2937,stroke:#1F2937,color:#FFFFFF,font-weight:bold
    classDef redis fill:#FFEDD5,stroke:#EA580C,stroke-width:2px,color:#7C2D12
    classDef pg fill:#DBEAFE,stroke:#2563EB,stroke-width:2px,color:#1E3A8A
    classDef decision fill:#FFFFFF,stroke:#6B7280,stroke-width:1.5px,color:#111827
    classDef ok fill:#DCFCE7,stroke:#16A34A,stroke-width:2px,color:#14532D
    classDef err fill:#FEE2E2,stroke:#DC2626,stroke-width:2px,color:#7F1D1D

    class A start
    class E redis
    class C pg
    class B,D decision
    class R200 ok
    class R422,R404 err
```

## What it does

This is a cache-aside project built with FastAPI, PostgreSQL and Redis. The goal is to limit the number of requests that reach the database. When `GET /products/{id}` receives a request, the app first checks Redis for the key `product:{id}`, whose value is a JSON copy of the product. If the key exists, the response comes straight from the cache. If not, the app reads the product from the database, stores it in Redis for about 10 minutes, and returns it.

When a product is updated with `PUT /products/{id}`, its cache key is deleted, so the next `GET` reads the new version from the database. Ids that don't exist are also cached for a short time, so repeated requests for them don't reach the database either.

When many requests ask for the same product at the same moment and it isn't cached, only one of them reads the database. The others wait for its result.

## How to run

Prerequisites: Python 3.13, Docker Desktop, Git.

Ports 5432 and 6379 must be free. If PostgreSQL or Redis is installed locally (for example with Homebrew), stop it first: `brew services stop redis`.

```bash
# 1. Clone
git clone https://github.com/ilyesOuakouak/redis-caching-patterns.git
cd redis-caching-patterns

# 2. Virtual environment, dependencies, settings
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# 3. Start PostgreSQL and Redis
docker compose up -d

# 4. Create the test database, then the tables in both databases
docker exec cache-pg psql -U app -d cache_demo -c "CREATE DATABASE cache_demo_test;"
alembic upgrade head
DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/cache_demo_test alembic upgrade head

# 5. Run the tests
pytest -v

# 6. Add a product to the dev database
docker exec cache-pg psql -U app -d cache_demo -c \
  "INSERT INTO product (name, price, description) VALUES ('Claude AI', 19.99, 'Best AI assistant');"

# 7. Start the API
uvicorn app.main:app --reload
```

Then try it:

```bash
# Caching
curl http://localhost:8000/products/1               # 1st call: miss, read from PostgreSQL
docker exec redis_cache redis-cli TTL product:1     # the key now exists, TTL between 540 and 660 seconds
curl http://localhost:8000/products/1               # 2nd call: served from Redis

# Invalidation
curl -X PUT http://localhost:8000/products/1 \
  -H "Content-Type: application/json" \
  -d '{"name": "Claude AI", "price": "24.99", "description": "New price"}'
docker exec redis_cache redis-cli EXISTS product:1  # 0: the key was deleted
curl http://localhost:8000/products/1               # the new price, read from PostgreSQL

# Negative caching
curl http://localhost:8000/products/9999            # 404, read from PostgreSQL
docker exec redis_cache redis-cli GET product:9999  # "__not_found__"
docker exec redis_cache redis-cli TTL product:9999  # 60 seconds or less
```

## Design

- **Key:** `product:{id}`. **Value:** the product as JSON.
- **TTL:** 10 minutes plus a random number between -60 and +60 seconds, set in the same command as the value. Redis deletes the key itself when the TTL runs out, so the app only checks whether the key exists.
- **Hit:** the key exists, so the product is returned from Redis and the database is not touched.
- **Miss:** the product is read from PostgreSQL, stored in Redis with the TTL, then returned.
- **Update (`PUT`):** the database is updated **first**, then the key is deleted. Deleting first would let a `GET` arriving in between read the old row and cache it again for 10 minutes. The key is deleted, not overwritten, so `GET` stays the only place that fills the cache.
- **Not found:** the app stores the marker `__not_found__` under the same key, with a TTL of 60 seconds, and returns 404. The next requests for that id get their 404 from Redis. The TTL is short so that a product created later isn't hidden for long, and so that requests for many random ids don't fill Redis.
- **Stampede:** when a key is missing and many requests arrive at once, they would all go to the database. So on a miss, each request first tries to take a lock with `SET lock:product:{id} <token> NX PX 5000`. Only one gets it, because `NX` only writes if the key doesn't exist and Redis runs commands one at a time. That request reads PostgreSQL, fills the cache, and releases the lock in a `finally`. The others check the cache every 50 ms for up to 1 second, then return 503 if it's still empty, instead of all going to the database.
- **Lock safety:** the lock expires after 5 seconds, so a request that crashes can't block the product forever. Each request puts a random token in the lock, and only deletes it if the token is still its own. That check and the delete run together in a small Lua script, because with two separate commands the lock could expire and be taken by another request in between.
- **Why the random TTL:** products cached at the same moment (after a deploy or a Redis restart, for example) would otherwise all expire in the same second and hit the database together. The random part spreads them over two minutes.

Invalid ids (`0`, negative numbers, numbers above the PostgreSQL `integer` limit, non-integers) are rejected with 422 before any query runs. Invalid bodies on `PUT` (wrong types, missing fields, an empty name or one over 100 characters, a price of 0 or less, too many digits) are rejected with 422 the same way.

## Proof

There are 28 tests. They run against a separate test database (`cache_demo_test`) and Redis database 1, both emptied before each test, so they never touch dev data.

A counter, `db_reads`, goes up each time the app reads a product from PostgreSQL. The tests check it:

- **1st request:** `db_reads == 1`, and the product is now in Redis with a TTL.
- **2nd request for the same product:** `db_reads` is still `1`, so the database was not touched, and the response is identical.
- **After the key expires:** `db_reads == 2`, and the product is cached again.
- **After a `PUT`:** the key is gone, and the next `GET` returns the new data.
- **2nd request for an id that doesn't exist:** still a 404, and `db_reads` is still `1`.
- **80 requests at the same time on an empty cache:** all 80 get a 200, and `db_reads == 1`. Without the lock, the same test gives 80. In this test the database read is slowed down to 300 ms, so that all 80 requests arrive while the first one is still reading.
- **20 cached products:** every TTL is between 540 and 660 seconds, and they are not all the same.

## Known limitations

- **Redis down:** if Redis is unreachable, requests fail with a 500 even though PostgreSQL is fine. Redis errors are not caught, and there is no timeout on Redis calls.
- **Unreadable cache value:** if the value under `product:{id}` can't be parsed as a product (broken JSON, or a format from an older version of the schema), the request fails with a 500 instead of being treated as a miss.
- **Stale value after a `PUT`:** deleting the key after the database update covers most cases, but one race is left. A `GET` that missed the cache can read the old row, then the `PUT` commits and deletes the key, then that `GET` writes the old row back into Redis. The old version then stays cached until its TTL runs out (about 10 minutes). The `PUT` doesn't take the lock, so the lock doesn't prevent this.
- **Lock time vs wait time:** the lock lasts 5 seconds, but waiting requests give up after 1 second. If the database read takes longer than 1 second, the waiting requests get a 503 while the first request is still loading the product. This is a choice (fail fast instead of piling up), not an accident, but the two values should be tuned together.
- **Redis client not closed:** the app creates one Redis client at import time and never closes it on shutdown.
- **Test counter in app code:** `db_reads` is a global counter inside the repository, only there for the tests. It would be cleaner to count database reads from the tests (for example with `monkeypatch`), and a global counter doesn't work with several worker processes anyway.
- **No CI:** the tests only run locally.

## Next steps

1. Catch Redis errors with a short timeout and fall back to PostgreSQL, so Redis being down only makes the app slower, not broken. Then do the same for an unreadable cache value: log it, delete the key, and read from the database.
2. Close the stale-value race after a `PUT`: delete the key a second time shortly after the update, or store a version number with the cached value and refuse to write an older version.
3. Add a FastAPI `lifespan` handler that closes the Redis client on shutdown.
4. Move the read counter out of the app code and into the tests.
5. Add a GitHub Actions workflow that starts PostgreSQL and Redis as services and runs `pytest` on every push and pull request.