"""Regression tests for findings T5.1: maintenance / read-only mode.

Covers three layers:

* unit-level (no DB): the boolean parser, the in-memory flag getter/setter, the
  middleware bypass-path logic, and that the middleware answers writes with 503 while
  reads pass through when enabled;
* persistence: the flag round-trips through ``system_settings`` and seeds the live
  in-memory flag at load time;
* end to end (real FastAPI app): the admin GET/PUT endpoints read/toggle the mode,
  non-admins are rejected, writes return 503 while enabled, reads stay 200, and the
  health probes + management endpoint bypass the gate so an operator can toggle it off.

The effective state is a module global, so an autouse fixture pins it to disabled
around every test to keep them independent.
"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.middleware.maintenance import WRITE_METHODS, MaintenanceMiddleware
from app.services import maintenance_mode as mm


@pytest.fixture(autouse=True)
def _reset_maintenance_flag():
    """Pin the module-global read-only flag to disabled around each test."""
    mm.set_maintenance_mode(False)
    yield
    mm.set_maintenance_mode(False)


# --- unit: boolean parsing + in-memory flag ---------------------------------

@pytest.mark.parametrize(
    "raw,expected",
    [("true", True), ("True", True), ("1", True), ("yes", True), ("on", True),
     ("false", False), ("0", False), ("no", False), ("off", False),
     ("", False), (None, False), ("garbage", False)],
)
def test_parse_handles_truthy_and_falsy(raw, expected):
    assert mm._parse(raw) is expected


def test_flag_defaults_to_disabled():
    assert mm.is_maintenance_mode() is False


def test_set_flag_toggles_effective_state():
    mm.set_maintenance_mode(True)
    assert mm.is_maintenance_mode() is True
    mm.set_maintenance_mode(False)
    assert mm.is_maintenance_mode() is False


# --- unit: middleware bypass + gating logic ---------------------------------

def _scope(method, path):
    return {"type": "http", "method": method, "path": path, "headers": []}


async def _collect(scope, receive, send):
    """Inner app: echo the method/path so the test can assert it was reached."""
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": f"{scope['method']} {scope['path']}".encode()})


async def _call(mw, method, path):
    sent = []

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "http.request"}

    await mw(_scope(method, path), receive, send)
    return sent


def test_write_methods_are_blocked_set():
    assert WRITE_METHODS == {"POST", "PUT", "DELETE", "PATCH"}


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
async def test_middleware_blocks_writes_when_enabled(method):
    mm.set_maintenance_mode(True)
    mw = MaintenanceMiddleware(_collect, bypass_paths=["/liveness"])
    sent = await _call(mw, method, "/workflows")
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 503


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
async def test_middleware_allows_reads_when_enabled(method):
    mm.set_maintenance_mode(True)
    mw = MaintenanceMiddleware(_collect, bypass_paths=["/liveness"])
    sent = await _call(mw, method, "/workflows")
    # Reached the inner app (200), not the 503 gate.
    assert sent[0]["status"] == 200


async def test_middleware_allows_writes_when_disabled():
    mm.set_maintenance_mode(False)
    mw = MaintenanceMiddleware(_collect, bypass_paths=["/liveness"])
    sent = await _call(mw, "POST", "/workflows")
    assert sent[0]["status"] == 200


@pytest.mark.parametrize("path", ["/liveness", "/readiness", "/settings/maintenance"])
async def test_middleware_bypasses_health_and_mgmt_paths(path):
    mm.set_maintenance_mode(True)
    mw = MaintenanceMiddleware(_collect, bypass_paths=["/liveness", "/readiness", "/settings/maintenance"])
    sent = await _call(mw, "POST", path)
    assert sent[0]["status"] == 200


# --- persistence (DB) -------------------------------------------------------

@pytest.mark.asyncio
async def test_persist_round_trips_and_seeds_flag(db_session):
    assert await mm.set_persisted_maintenance_mode(db_session, True) is True
    assert mm.is_maintenance_mode() is True
    assert await mm.get_persisted_maintenance_mode(db_session) is True

    assert await mm.set_persisted_maintenance_mode(db_session, False) is False
    assert mm.is_maintenance_mode() is False
    assert await mm.get_persisted_maintenance_mode(db_session) is False


@pytest.mark.asyncio
async def test_load_seeds_flag_from_persisted_row(db_session):
    from app.models.system_settings import SystemSetting

    db_session.add(SystemSetting(key=mm.MAINTENANCE_KEY, value="true"))
    await db_session.commit()
    assert await mm.load_maintenance_mode(db_session) is True
    assert mm.is_maintenance_mode() is True


@pytest.mark.asyncio
async def test_load_defaults_to_disabled_when_missing(db_session):
    assert await mm.load_maintenance_mode(db_session) is False
    assert mm.is_maintenance_mode() is False


# --- end to end: admin endpoints + live middleware --------------------------

@pytest.fixture
def client():
    from app.main import app

    app.dependency_overrides.clear()
    c = TestClient(app, raise_server_exceptions=False)
    try:
        yield c
    finally:
        app.dependency_overrides.clear()
        mm.set_maintenance_mode(False)


def _admin():
    return SimpleNamespace(id=1, role="admin", username="admin")


def _staffer():
    return SimpleNamespace(id=2, role="staff", username="staffer")


@pytest.mark.asyncio
async def test_get_maintenance_requires_admin_direct():
    from fastapi import HTTPException
    from app.api.system_settings import get_maintenance_mode

    # Direct call skips dependency resolution, so the route's explicit admin gate
    # (mirroring update_maintenance_mode) is what enforces the 403 here.
    with pytest.raises(HTTPException) as exc:
        await get_maintenance_mode(current_user=_staffer())
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_put_maintenance_requires_admin_direct(client, db_session):
    from fastapi import HTTPException
    from app.api.system_settings import update_maintenance_mode

    staffer = _staffer()
    with pytest.raises(HTTPException) as exc:
        await update_maintenance_mode({"maintenance_mode": True}, current_user=staffer, db=db_session)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_put_rejects_non_boolean(client, db_session):
    from fastapi import HTTPException
    from app.api.system_settings import update_maintenance_mode

    with pytest.raises(HTTPException) as exc:
        await update_maintenance_mode({"maintenance_mode": "yes"}, current_user=_admin(), db=db_session)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_put_then_get_round_trips(client, db_session):
    from app.api.system_settings import get_maintenance_mode, update_maintenance_mode

    await update_maintenance_mode({"maintenance_mode": True}, current_user=_admin(), db=db_session)
    assert mm.is_maintenance_mode() is True
    assert await get_maintenance_mode(current_user=_admin()) == {"maintenance_mode": True}

    await update_maintenance_mode({"maintenance_mode": False}, current_user=_admin(), db=db_session)
    assert mm.is_maintenance_mode() is False


@pytest.mark.asyncio
async def test_end_to_end_writes_blocked_reads_allowed(client, db_session):
    """Live app: enabling read-only makes writes 503 while reads + probes stay up.

    Self-contained w.r.t. test ordering: clears any persisted flag so the lifespan
    loader starts from a known disabled state regardless of what ran before.
    """
    from sqlalchemy import delete

    from app.api.auth import get_current_admin
    from app.models.system_settings import SystemSetting

    # Clear any persisted flag left by an earlier test so the lifespan loader seeds
    # a known-disabled state (keeps this test order-independent).
    await db_session.execute(delete(SystemSetting).where(SystemSetting.key == mm.MAINTENANCE_KEY))
    await db_session.commit()
    mm.set_maintenance_mode(False)

    # The real route enforces auth via get_current_admin; provide an admin principal
    # so the PUT reaches the handler (auth gating itself is covered by direct-call tests).
    client.app.dependency_overrides[get_current_admin] = lambda: _admin()

    with client:
        # Enable via the real PUT route (management path bypasses the gate so this works).
        resp = client.put("/settings/maintenance", json={"maintenance_mode": True})
        assert resp.status_code == 200
        assert resp.json()["maintenance_mode"] is True
        assert mm.is_maintenance_mode() is True

        # Writes are now blocked by the live middleware.
        for method in ("post", "put", "delete", "patch"):
            r = getattr(client, method)("/workflows/1/steps")
            assert r.status_code == 503, method

        # Reads still work; health probes stay reachable so orchestrators don't kill us.
        assert client.get("/liveness").status_code == 200
        assert client.get("/readiness").status_code in (200, 503)

        # Management endpoint still reachable so the operator can toggle back off.
        assert client.put("/settings/maintenance", json={"maintenance_mode": False}).status_code == 200
        assert client.get("/settings/maintenance").json() == {"maintenance_mode": False}
