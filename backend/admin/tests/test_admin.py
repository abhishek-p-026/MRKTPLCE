import os
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.main import app
from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.models.user import User, UserRole

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestingSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

async def override_get_db():
    async with TestingSessionLocal() as session:
        yield session

app.dependency_overrides[get_db] = override_get_db

@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    async with TestingSessionLocal() as session:
        admin = User(
            email="testadmin@mrktplc.com",
            full_name="Test Admin",
            hashed_password=get_password_hash("TestAdmin123"),
            role=UserRole.ADMIN,
            is_active=True
        )
        session.add(admin)
        await session.commit()

    yield

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

@pytest.mark.asyncio
async def test_auth_login():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.post("/api/v1/auth/login", json={
            "email": "testadmin@mrktplc.com",
            "password": "TestAdmin123"
        })
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data

@pytest.mark.asyncio
async def test_client_credential_flow():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Login as Admin
        login_res = await ac.post("/api/v1/auth/login", json={
            "email": "testadmin@mrktplc.com",
            "password": "TestAdmin123"
        })
        token = login_res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 2. Admin issues Client API Key
        cred_res = await ac.post("/api/v1/credentials", json={
            "client_name": "Test Client App #1"
        }, headers=headers)
        assert cred_res.status_code == 201
        client_key = cred_res.json()["api_key_raw"]
        assert client_key.startswith("mrktplc_ck_")

        # 3. Client uses issued key to authenticate at Client Gateway
        client_headers = {"X-Client-Key": client_key}
        verify_res = await ac.post("/api/v1/client/auth/verify", headers=client_headers)
        assert verify_res.status_code == 200
        assert verify_res.json()["status"] == "valid"

        # 4. Client lists available tools
        tools_res = await ac.get("/api/v1/client/tools", headers=client_headers)
        assert tools_res.status_code == 200
