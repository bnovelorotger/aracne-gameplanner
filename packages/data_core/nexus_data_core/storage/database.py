from collections.abc import Generator
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from nexus_data_core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    url = get_settings().database_url
    if not url.startswith("sqlite"):
        return create_engine(url, pool_pre_ping=True, hide_parameters=True)
    database_path = make_url(url).database
    if database_path not in {None, "", ":memory:"} and not database_path.startswith("file:"):
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        url, pool_pre_ping=True, hide_parameters=True, connect_args={"check_same_thread": False}
    )
    event.listen(engine, "connect", enable_sqlite_foreign_keys)
    return engine


def enable_sqlite_foreign_keys(connection: object, _: object) -> None:
    from sqlite3 import Connection

    if isinstance(connection, Connection):
        connection.execute("PRAGMA foreign_keys=ON")


SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False)
catalog_read_root: ContextVar[Path | None] = ContextVar("catalog_read_root", default=None)
catalog_read_demo: ContextVar[bool] = ContextVar("catalog_read_demo", default=False)


def get_session() -> Generator[Session, None, None]:
    from nexus_data_core.storage.catalog import CATALOG_MODE, CatalogError, catalog_engine
    from nexus_data_core.storage.catalog_demo import CATALOG_DEMO_MODE

    root = catalog_read_root.get()
    if root is not None:
        settings = get_settings()
        engine = catalog_engine(
            root,
            readonly=True,
            demo_sample=catalog_read_demo.get(),
            demo_seed=settings.catalog_demo_seed,
        )
        with SessionLocal(bind=engine) as session:
            yield session
        return
    if get_settings().environment in (CATALOG_MODE, CATALOG_DEMO_MODE):
        raise CatalogError("catalog_request_scope_missing")
    with SessionLocal(bind=get_engine()) as session:
        yield session
