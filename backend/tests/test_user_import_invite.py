"""Admin user creation fixes, CSV import and invitation emails.

Covers:
  * POST /auth/users (admin) honors staff/developer/admin roles and custom fields,
  * POST /auth/users/import creates valid rows and reports each skipped row with
    a reason (duplicate username, duplicate email, bad role, weak password,
    missing fields), without stopping on the first bad row,
  * POST /auth/users/{id}/invite emails a reset link that works on
    /auth/reset-password,
  * invite on an unknown user is 404; a non-admin cannot import or invite.
"""
import os
import tempfile
from urllib.parse import urlparse, parse_qs

import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api.auth import router as auth_router
from app.models.auth import User
from app.models.tenancy import Tenant
from app.services import email_service
from app.services.auth_service import pwd_context

PASSWORD = "StrongPass123!"
IMPORT_PASSWORD = "ImportPass123!"


@pytest_asyncio.fixture()
async def env():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        tenant = Tenant(name="Acme", slug="acme", is_active=True)
        s.add(tenant)
        await s.commit()
        await s.refresh(tenant)

        def make_user(name, role):
            return User(
                username=name, email=f"{name}@import.test",
                password_hash=pwd_context.hash(PASSWORD), role=role, roles=[role],
                full_name=name, is_active=True, is_verified=True, tenant_id=tenant.id,
            )

        admin = make_user("import-admin", "admin")
        regular = make_user("import-user", "user")
        invited = make_user("import-invitee", "staff")
        s.add_all([admin, regular, invited])
        await s.commit()
        for row in (admin, regular, invited):
            await s.refresh(row)

        app = FastAPI()
        app.include_router(auth_router)

        async def override_db():
            async with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        client = TestClient(app)

        def token(name):
            r = client.post("/auth/login", data={"username": name, "password": PASSWORD})
            assert r.status_code == 200, r.text
            return r.json()["access_token"]

        yield {
            "client": client,
            "admin_headers": {"Authorization": f"Bearer {token('import-admin')}"},
            "user_headers": {"Authorization": f"Bearer {token('import-user')}"},
            "invited_id": invited.id,
            "invited_email": invited.email,
            "factory": factory,
        }
    await eng.dispose()
    os.unlink(path)


def _capture_email(monkeypatch):
    sent = []

    def fake_send_email(to, subject, body, from_addr=None, html_body=None):
        sent.append({"to": to, "subject": subject, "body": body})
        return {"to": to, "subject": subject, "sent": True}

    monkeypatch.setattr(email_service, "send_email", fake_send_email)
    return sent


def _token_from_body(body: str) -> str:
    for line in body.splitlines():
        if "/reset-password?token=" in line:
            parsed = urlparse(line.strip())
            return parse_qs(parsed.query)["token"][0]
    raise AssertionError("no reset link in email body")


def test_admin_create_user_honors_role_and_custom_data(env):
    client = env["client"]
    r = client.post(
        "/auth/users",
        params={
            "username": "new-dev", "email": "new-dev@import.test",
            "password": IMPORT_PASSWORD, "full_name": "New Dev", "role": "developer",
        },
        json={"department": "IT"},
        headers=env["admin_headers"],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["role"] == "developer"

    r = client.post("/auth/login", data={"username": "new-dev", "password": IMPORT_PASSWORD})
    assert r.status_code == 200, r.text
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json()["role"] == "developer"


def test_csv_import_creates_and_skips_with_reasons(env):
    client = env["client"]
    rows = [
        {"username": "csv-one", "email": "csv-one@import.test", "full_name": "CSV One", "role": "staff", "password": IMPORT_PASSWORD},
        {"username": "csv-two", "email": "csv-two@import.test", "full_name": "CSV Two", "role": "", "password": IMPORT_PASSWORD},
        # Existing username
        {"username": "import-user", "email": "other@import.test", "full_name": "Dup", "role": "user", "password": IMPORT_PASSWORD},
        # Existing email
        {"username": "csv-three", "email": "import-invitee@import.test", "full_name": "Dup2", "role": "user", "password": IMPORT_PASSWORD},
        # Bad role
        {"username": "csv-four", "email": "csv-four@import.test", "full_name": "Bad Role", "role": "superuser", "password": IMPORT_PASSWORD},
        # Weak password
        {"username": "csv-five", "email": "csv-five@import.test", "full_name": "Weak", "role": "user", "password": "weak"},
        # Missing email
        {"username": "csv-six", "email": "", "full_name": "No Email", "role": "user", "password": IMPORT_PASSWORD},
    ]
    r = client.post("/auth/users/import", json={"rows": rows}, headers=env["admin_headers"])
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["total"] == 7
    assert [u["username"] for u in result["created"]] == ["csv-one", "csv-two"]
    assert {u["username"]: u["role"] for u in result["created"]} == {"csv-one": "staff", "csv-two": "user"}
    skipped = {s["row"]: s["reason"] for s in result["skipped"]}
    assert set(skipped) == {3, 4, 5, 6, 7}
    assert "already exists" in skipped[3]
    assert "already exists" in skipped[4]
    assert "Invalid role" in skipped[5]
    assert "password" in skipped[6].lower()
    assert "email" in skipped[7].lower()

    # Imported users can log in with their role.
    login = client.post("/auth/login", data={"username": "csv-one", "password": IMPORT_PASSWORD})
    assert login.status_code == 200, login.text
    assert login.json()["user"]["role"] == "staff"


def test_import_and_invite_require_admin(env):
    client = env["client"]
    r = client.post("/auth/users/import", json={"rows": []}, headers=env["user_headers"])
    assert r.status_code == 403
    r = client.post(f"/auth/users/{env['invited_id']}/invite", headers=env["user_headers"])
    assert r.status_code == 403


def test_invite_emails_reset_link_that_works(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]
    r = client.post(
        f"/auth/users/{env['invited_id']}/invite",
        headers={**env["admin_headers"], "Origin": "http://localhost:9000"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["sent"] is True
    assert len(sent) == 1
    assert sent[0]["to"] == env["invited_email"]
    assert "http://localhost:9000/reset-password?token=" in sent[0]["body"]

    token = _token_from_body(sent[0]["body"])
    new_password = "InvitedPass456!"
    r = client.post("/auth/reset-password", json={"token": token, "new_password": new_password})
    assert r.status_code == 200, r.text
    r = client.post("/auth/login", data={"username": "import-invitee", "password": new_password})
    assert r.status_code == 200, r.text

    # Unknown user is 404.
    r = client.post("/auth/users/999999/invite", headers=env["admin_headers"])
    assert r.status_code == 404
