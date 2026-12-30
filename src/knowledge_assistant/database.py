from contextlib import AbstractContextManager
from threading import Lock

import psycopg
from psycopg_pool import ConnectionPool

from knowledge_assistant.config import Settings


_POOLS: dict[str, ConnectionPool] = {}
_POOLS_LOCK = Lock()


def postgres_connection(settings: Settings) -> AbstractContextManager[psycopg.Connection]:
    """Borrow a short-lived connection from the process-wide pool."""
    with _POOLS_LOCK:
        pool = _POOLS.get(settings.database_url)
        if pool is None:
            pool = ConnectionPool(
                conninfo=settings.database_url,
                min_size=1,
                max_size=10,
                timeout=settings.health_timeout_seconds,
                open=True,
            )
            _POOLS[settings.database_url] = pool
    return pool.connection()


def close_connection_pools() -> None:
    with _POOLS_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()
    for pool in pools:
        pool.close()
