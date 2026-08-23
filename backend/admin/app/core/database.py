import logging
import os

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from app.core.config import settings

logger = logging.getLogger(__name__)

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    future=True,
    # SQLite specific connect args if needed
    connect_args={"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {}
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Data-plane engine → agent_client.db (provider_connections, client_mcp_access).
# Both backends share this module, so both get the second engine. Control-plane
# reads (MCPServer/ClientCredential/...) stay on `engine`; per-client runtime
# state is routed to `engine_client` via get_client_db by the data-plane routes.
engine_client = create_async_engine(
    settings.DATABASE_URL_CLIENT,
    echo=False,
    future=True,
    connect_args={"check_same_thread": False} if settings.DATABASE_URL_CLIENT.startswith("sqlite") else {}
)

ClientSessionLocal = async_sessionmaker(
    bind=engine_client,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

class Base(DeclarativeBase):
    pass

async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()

async def get_client_db():
    async with ClientSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db(engine_to_init, tables, *, label: str) -> bool:
    """Ensure the database for `engine_to_init` exists and holds `tables`.

    Implements the fresh-clone contract: if the database file is already present
    it is left untouched (data preserved); if it is absent — e.g. a brand-new
    clone where the gitignored `*.db` files don't exist — it is created here with
    all the given (empty) tables before the app starts serving.

    `Base.metadata.create_all` uses `CREATE TABLE IF NOT EXISTS`, so this is safe
    either way: a fresh file gets every table, an existing file gets only any
    missing tables (never drops / overwrites). Returns True when a new file was
    created (handy for logging/seed decisions).
    """
    db_path = engine_to_init.url.database  # None for in-memory (:memory:)
    if db_path:
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        existed = os.path.exists(db_path)
    else:
        existed = False
    logger.info(
        "%s — %s: %s",
        label,
        db_path or "<in-memory>",
        "existing database found, preserving data"
        if existed
        else "no database present, initializing with empty tables",
    )
    async with engine_to_init.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables)
        )
    return not existed
