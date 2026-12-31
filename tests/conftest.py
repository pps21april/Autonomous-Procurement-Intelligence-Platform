"""Shared pytest fixtures using isolated SQLite (aiosqlite), temp storage, and real JWT auth."""

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.base import Base
from app.database.models import User
from app.database.session import get_db_session
from app.main import create_app
from app.services.storage_service import LocalStorageService, get_storage_service


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        storage_dir=tmp_path / "uploads",
        max_upload_size_mb=1,
        log_level="WARNING",
        jwt_secret_key="test-jwt-secret-key-at-least-32-chars-long!",
        retry_base_backoff_seconds=0.0,
        retry_max_backoff_seconds=0.0,
    )


@pytest.fixture
def storage_service(test_settings: Settings) -> LocalStorageService:
    return LocalStorageService(test_settings.storage_dir)


@pytest.fixture
async def db_session(test_settings: Settings) -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine(test_settings.database_url, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session

    await engine.dispose()


@pytest.fixture
async def test_users(db_session: AsyncSession) -> dict[str, User]:
    users = {
        "analyst": User(
            email="analyst@procureai.demo",
            full_name="Priya Sharma",
            hashed_password=hash_password("AnalystDemo123!"),
            role="analyst",
            is_active=True,
        ),
        "procurement_manager": User(
            email="manager@procureai.demo",
            full_name="Vikram Mehta",
            hashed_password=hash_password("ManagerDemo123!"),
            role="procurement_manager",
            is_active=True,
        ),
        "admin": User(
            email="admin@procureai.demo",
            full_name="Ananya Rao",
            hashed_password=hash_password("AdminDemo123!"),
            role="admin",
            is_active=True,
        ),
    }
    db_session.add_all(users.values())
    await db_session.commit()
    for user in users.values():
        await db_session.refresh(user)
    return users


@pytest.fixture
def analyst_headers(test_users: dict[str, User], test_settings: Settings) -> dict[str, str]:
    token, _ = create_access_token(user=test_users["analyst"], settings=test_settings)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def manager_headers(test_users: dict[str, User], test_settings: Settings) -> dict[str, str]:
    token, _ = create_access_token(user=test_users["procurement_manager"], settings=test_settings)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_headers(test_users: dict[str, User], test_settings: Settings) -> dict[str, str]:
    token, _ = create_access_token(user=test_users["admin"], settings=test_settings)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def client(
    test_settings: Settings,
    db_session: AsyncSession,
    storage_service: LocalStorageService,
    analyst_headers: dict[str, str],
) -> AsyncGenerator[AsyncClient, None]:
    app = create_app()

    async def override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_storage_service] = lambda: storage_service
    app.dependency_overrides[get_settings] = lambda: test_settings

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers=dict(analyst_headers),
    ) as async_client:
        yield async_client
