from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .settings import settings


def open_database():
    engine = create_async_engine(settings.postgres_dsn(), pool_pre_ping=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False)
