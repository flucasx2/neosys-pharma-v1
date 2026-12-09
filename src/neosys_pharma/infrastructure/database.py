from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from neosys_pharma.infrastructure.config import get_settings, require_database_url


settings = get_settings()

engine: Engine | None = (
    create_engine(settings.database_url, pool_pre_ping=True)
    if settings.database_url and settings.database_url.strip()
    else None
)


def _configured_engine() -> Engine:
    global engine
    if engine is None:
        engine = create_engine(require_database_url(), pool_pre_ping=True)
        SessionLocal.configure(bind=engine)
    return engine


class _ConfiguredSessionMaker(sessionmaker):
    def __call__(self, **local_kw):
        if self.kw.get("bind") is None and not self.kw.get("binds") and not local_kw.get("bind"):
            _configured_engine()
        return super().__call__(**local_kw)


SessionLocal = _ConfiguredSessionMaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


def get_db_session() -> Generator[Session, None, None]:
    session = SessionLocal()

    try:
        yield session
    finally:
        session.close()
