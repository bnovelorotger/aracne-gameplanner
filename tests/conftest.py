import asyncio
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from nexus_api.main import app
from nexus_data_core.ingestion.service import IngestionService
from nexus_data_core.models import Base
from nexus_data_core.providers.synthetic import SyntheticProvider
from nexus_data_core.storage.database import get_session
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        asyncio.run(IngestionService(session).ingest(SyntheticProvider()))
        yield session
    Base.metadata.drop_all(engine)


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def override_session() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
