"""Read these first: compatibility, credential lifecycle, races and disclosure."""

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from jose import jwt
from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from uvicorn.logging import AccessFormatter

from app.core.config import Settings
from app.core.database import Base, engine
from app.core.logging import CredentialFilter
from app.models.auth_session import AuthSession
from app.models.user import User
from app.repositories.auth_session import AuthSessionRepository
from app.schemas.auth_session import SessionTokenRequest
from app.services import auth_session as sessions
from app.services.auth_session import AuthSessionService, hash_token

pytestmark = pytest.mark.asyncio
AUTH = "/api/v1/auth"
CREDENTIALS = {"email": "rowan@example.invalid", "password": "InventedPass123!"}
USER_KEYS = {"id", "email", "created_at", "updated_at"}
TOKEN_KEYS = {"access_token", "token_type", "expires_in"}
SESSION_KEYS = TOKEN_KEYS | {"refresh_token", "refresh_expires_in"}


@pytest.fixture
def clock(monkeypatch):
    current = [datetime.now(timezone.utc).replace(microsecond=0)]
    monkeypatch.setattr(sessions, "utcnow", lambda: current[0])
    return current


@pytest_asyncio.fixture
async def mobile(client, clock):
    response = await client.post(f"{AUTH}/register", json={**CREDENTIALS, "client": "ios"})
    assert response.status_code == 201
    return response.json()


async def refresh(client, token):
    return await client.post(f"{AUTH}/session/refresh", json={"refresh_token": token})


async def rows(db):
    return list((await db.scalars(select(AuthSession).order_by(AuthSession.id))).all())


async def test_web_response_keys_and_no_session_issued(client, async_session):
    registered = await client.post(f"{AUTH}/register", json=CREDENTIALS)
    assert registered.status_code == 201
    assert set(registered.json()) == USER_KEYS
    logged_in = await client.post(f"{AUTH}/login", json=CREDENTIALS)
    assert logged_in.status_code == 200
    assert set(logged_in.json()) == USER_KEYS | {"token"}
    assert set(logged_in.json()["token"]) == TOKEN_KEYS
    assert logged_in.json()["token"]["expires_in"] == 86400
    assert await rows(async_session) == []
    old_refresh = await client.post(
        f"{AUTH}/refresh",
        headers={"Authorization": f"Bearer {logged_in.json()['token']['access_token']}"},
    )
    assert old_refresh.status_code == 200
    assert set(old_refresh.json()) == TOKEN_KEYS
    assert old_refresh.json()["expires_in"] == 86400


@pytest.mark.parametrize("endpoint", ["register", "login"])
async def test_opt_in_only_and_hash_at_rest(endpoint, client, async_session, clock):
    if endpoint == "login":
        assert (await client.post(f"{AUTH}/register", json=CREDENTIALS)).status_code == 201
    response = await client.post(f"{AUTH}/{endpoint}", json={**CREDENTIALS, "client": "ios"})
    assert response.status_code == (201 if endpoint == "register" else 200)
    data = response.json()
    assert set(data) == USER_KEYS | {"token", "refresh_token", "refresh_expires_in"}
    assert set(data["token"]) == TOKEN_KEYS
    headers = {"Authorization": f"Bearer {data['token']['access_token']}"}
    assert (await client.get(f"{AUTH}/me", headers=headers)).status_code == 200
    assert (await client.post(f"{AUTH}/refresh", headers=headers)).status_code == 401
    assert data["refresh_expires_in"] == 30 * 86400
    assert response.headers["cache-control"] == "no-store"
    raw = data["refresh_token"]
    assert len(raw) == 43
    stored = await rows(async_session)
    assert len(stored) == 1
    assert stored[0].token_hash == hashlib.sha256(raw.encode()).hexdigest()
    assert stored[0].client_label == "iPhone"
    assert len(stored[0].token_hash) == 64
    # Inspect every actual column, not merely a potentially incomplete model DTO.
    values = (await async_session.execute(select(AuthSession.__table__))).one()
    assert raw not in [str(value) for value in values]
    assert set(AuthSession.__table__.columns.keys()) == {
        "id",
        "user_id",
        "token_hash",
        "family_id",
        "created_at",
        "last_used_at",
        "expires_at",
        "revoked_at",
        "replaced_by_id",
        "client_label",
    }


async def test_native_registration_rolls_back_and_can_retry(client, async_session, monkeypatch):
    def fail_issuance(self, row, raw, issued_at):
        assert row.id is not None
        raise RuntimeError("injected issuance failure")

    body = {**CREDENTIALS, "client": "ios"}
    with monkeypatch.context() as patch:
        patch.setattr(AuthSessionService, "outcome", fail_issuance)
        with pytest.raises(RuntimeError, match="injected issuance failure"):
            await client.post(f"{AUTH}/register", json=body)

    assert not async_session.in_transaction()
    assert await async_session.scalar(select(User).where(User.email == body["email"])) is None
    assert await rows(async_session) == []
    # The test client shares a session across requests. Close this read transaction.
    await async_session.rollback()

    retried = await client.post(f"{AUTH}/register", json=body)
    assert retried.status_code == 201
    assert [row.user_id for row in await rows(async_session)] == [retried.json()["id"]]


async def test_refresh_rotates_and_access_is_usable(client, mobile, async_session, clock):
    original = mobile["refresh_token"]
    clock[0] += timedelta(seconds=4)
    result = await refresh(client, original)
    assert result.status_code == 200
    data = result.json()
    assert set(data) == SESSION_KEYS
    assert data["refresh_token"] != original
    assert data["expires_in"] == 86400
    assert result.headers["cache-control"] == "no-store"
    me = await client.get(f"{AUTH}/me", headers={"Authorization": f"Bearer {data['access_token']}"})
    assert me.status_code == 200
    old, new = await rows(async_session)
    assert old.replaced_by_id == new.id
    assert old.family_id == new.family_id
    assert new.replaced_by_id is None
    assert new.token_hash == hash_token(data["refresh_token"])


async def test_each_rotation_requests_fresh_random_token(client, mobile, monkeypatch):
    issued = iter(["a" * 43, "b" * 43])
    calls = []

    def random_token(nbytes):
        calls.append(nbytes)
        return next(issued)

    monkeypatch.setattr(sessions.secrets, "token_urlsafe", random_token)
    first = await refresh(client, mobile["refresh_token"])
    assert first.status_code == 200
    second = await refresh(client, first.json()["refresh_token"])
    assert second.status_code == 200
    assert [first.json()["refresh_token"], second.json()["refresh_token"]] == ["a" * 43, "b" * 43]
    assert calls == [32, 32]


@pytest.mark.parametrize("delay", [0, 29, 30, 3600])
async def test_reuse_revokes_family_immediately(client, mobile, async_session, clock, delay):
    original = mobile["refresh_token"]
    first = (await refresh(client, original)).json()
    clock[0] += timedelta(seconds=delay)
    rejected = await refresh(client, original)
    assert rejected.status_code == 401
    assert rejected.json() == {"detail": "Invalid session"}
    assert (await refresh(client, first["refresh_token"])).status_code == 401
    assert all(row.revoked_at is not None for row in await rows(async_session))


async def test_reuse_two_generations_back_revokes_family(client, mobile, async_session):
    first = (await refresh(client, mobile["refresh_token"])).json()
    second = (await refresh(client, first["refresh_token"])).json()
    assert (await refresh(client, mobile["refresh_token"])).status_code == 401
    assert (await refresh(client, second["refresh_token"])).status_code == 401
    assert all(row.revoked_at is not None for row in await rows(async_session))


async def test_expired_and_revoked_are_uniform(client, mobile, async_session, clock):
    unknown = await refresh(client, "x" * 43)
    clock[0] += timedelta(days=30)
    expired = await refresh(client, mobile["refresh_token"])
    row = (await rows(async_session))[0]
    row.revoked_at = clock[0]
    await async_session.commit()
    revoked = await refresh(client, mobile["refresh_token"])
    for response in (unknown, expired, revoked):
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid session"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"refresh_token": None},
        {"refresh_token": 123},
        {"refresh_token": "short"},
        {"refresh_token": "x" * 44},
        {"refresh_token": "\ud800" * 43},
        {"refresh_token": "!" * 43},
    ],
)
async def test_malformed_input_uniform_and_signout_idempotent(client, body):
    # Escaped JSON also exercises unpaired-surrogate input from a hostile client.
    payload = json.dumps(body, ensure_ascii=True)
    response = await client.post(
        f"{AUTH}/session/refresh",
        content=payload,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid session"}
    response = await client.post(
        f"{AUTH}/session/revoke",
        content=payload,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 204
    assert response.content == b""


async def test_invalid_json_uniform(client):
    for suffix, status in (("refresh", 401), ("revoke", 204)):
        response = await client.post(
            f"{AUTH}/session/{suffix}",
            content=b'{"refresh_token":',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == status


async def test_revoke_old_token_revokes_family_and_is_idempotent(client, mobile, async_session):
    first = (await refresh(client, mobile["refresh_token"])).json()
    for raw in (mobile["refresh_token"], mobile["refresh_token"], "x" * 43):
        response = await client.post(f"{AUTH}/session/revoke", json={"refresh_token": raw})
        assert response.status_code == 204
        assert response.content == b""
    assert (await refresh(client, first["refresh_token"])).status_code == 401
    assert all(row.revoked_at is not None for row in await rows(async_session))
    for token in (mobile["token"]["access_token"], first["access_token"]):
        headers = {"Authorization": f"Bearer {token}"}
        assert (await client.get(f"{AUTH}/me", headers=headers)).status_code == 200
        renewal = await client.post(f"{AUTH}/refresh", headers=headers)
        assert renewal.status_code == 401
        assert renewal.headers["www-authenticate"] == "Bearer"


async def test_reuse_and_signout_leave_other_family_live(client, mobile, clock):
    other = (await client.post(f"{AUTH}/login", json={**CREDENTIALS, "client": "ios"})).json()
    await refresh(client, mobile["refresh_token"])
    clock[0] += timedelta(seconds=31)
    assert (await refresh(client, mobile["refresh_token"])).status_code == 401
    assert (await refresh(client, other["refresh_token"])).status_code == 200


async def test_revoke_all_is_user_scoped(client, mobile, async_session):
    other_family = (
        await client.post(f"{AUTH}/login", json={**CREDENTIALS, "client": "ios"})
    ).json()
    other_user = (
        await client.post(
            f"{AUTH}/register",
            json={
                "email": "morgan@example.invalid",
                "password": CREDENTIALS["password"],
                "client": "ios",
            },
        )
    ).json()
    for _ in range(2):
        response = await client.post(
            f"{AUTH}/sessions/revoke-all",
            headers={
                "Authorization": f"Bearer {mobile['token']['access_token']}",
            },
        )
        assert response.status_code == 204
        assert response.content == b""
    for data in (mobile, other_family):
        assert (await refresh(client, data["refresh_token"])).status_code == 401
    assert (await refresh(client, other_user["refresh_token"])).status_code == 200


async def test_revoke_all_requires_bearer(client, mobile):
    for headers in ({}, {"Authorization": "Bearer invalid"}):
        response = await client.post(f"{AUTH}/sessions/revoke-all", headers=headers)
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid session"}
    assert (await refresh(client, mobile["refresh_token"])).status_code == 200


async def test_user_deleted_is_uniform_even_without_sqlite_cascade(client, mobile, async_session):
    await async_session.execute(delete(User).where(User.id == mobile["id"]))
    await async_session.commit()
    response = await refresh(client, mobile["refresh_token"])
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid session"}


async def test_sliding_lifetime_and_absolute_deadline(client, clock, async_session):
    clock[0] -= timedelta(days=180)
    origin = clock[0]
    registered = await client.post(f"{AUTH}/register", json={**CREDENTIALS, "client": "ios"})
    assert registered.status_code == 201
    current = registered.json()["refresh_token"]
    for day in (20, 40, 60, 80, 100, 120, 140, 160, 179.5):
        clock[0] = origin + timedelta(days=day)
        response = await refresh(client, current)
        assert response.status_code == 200
        data = response.json()
        assert data["refresh_expires_in"] == min(30, 180 - day) * 86400
        claims = jwt.get_unverified_claims(data["access_token"])
        assert claims["exp"] - claims["iat"] == 86400
        current = data["refresh_token"]
    stored = await rows(async_session)
    assert sessions.utc(stored[0].created_at) == origin  # cleanup retained the anchor
    assert sessions.utc(stored[-1].expires_at) == origin + timedelta(days=180)
    clock[0] = origin + timedelta(days=180)
    assert (await refresh(client, current)).status_code == 401
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    assert (await client.get(f"{AUTH}/me", headers=headers)).status_code == 200
    assert (await client.post(f"{AUTH}/refresh", headers=headers)).status_code == 401


async def test_cleanup_scope_and_anchor(client, mobile, clock, async_session):
    origin = clock[0]
    # A disconnected expired family is removed; a live family's oldest anchor stays.
    old = AuthSession(
        user_id=mobile["id"],
        token_hash=hash_token("expired"),
        family_id=uuid4(),
        created_at=origin - timedelta(days=100),
        last_used_at=origin - timedelta(days=100),
        expires_at=origin - timedelta(days=31),
        revoked_at=origin - timedelta(days=40),
    )
    retained = AuthSession(
        user_id=mobile["id"],
        token_hash=hash_token("recent"),
        family_id=uuid4(),
        created_at=origin - timedelta(days=50),
        last_used_at=origin - timedelta(days=50),
        expires_at=origin - timedelta(days=29),
    )
    async_session.add_all([old, retained])
    await async_session.commit()
    assert (await refresh(client, mobile["refresh_token"])).status_code == 200
    hashes = {row.token_hash for row in await rows(async_session)}
    assert old.token_hash not in hashes
    assert retained.token_hash in hashes


async def test_login_cleanup_and_user_timestamps_unchanged(client, mobile, clock, async_session):
    before = (
        await client.get(
            f"{AUTH}/me",
            headers={
                "Authorization": f"Bearer {mobile['token']['access_token']}",
            },
        )
    ).json()
    clock[0] += timedelta(days=61)
    logged_in = await client.post(f"{AUTH}/login", json={**CREDENTIALS, "client": "ios"})
    assert logged_in.status_code == 200
    assert {key: logged_in.json()[key] for key in USER_KEYS} == before
    assert len(await rows(async_session)) == 1


async def test_anchor_replay_after_cleanup_revokes_family(client, mobile, clock, async_session):
    origin = clock[0]
    raw = mobile["refresh_token"]
    for day in (20, 40, 60, 80, 100):
        clock[0] = origin + timedelta(days=day)
        response = await refresh(client, raw)
        assert response.status_code == 200
        raw = response.json()["refresh_token"]
    assert (await refresh(client, mobile["refresh_token"])).status_code == 401
    assert (await refresh(client, raw)).status_code == 401


async def test_uvicorn_access_formatter_still_works():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("client", "GET", "/ws?token=private-credential", "1.1", 200),
        None,
    )
    assert CredentialFilter().filter(record)
    formatted = AccessFormatter(
        '%(client_addr)s - "%(request_line)s" %(status_code)s',
        use_colors=False,
    ).format(record)
    assert "/ws HTTP/1.1" in formatted
    assert "private-credential" not in formatted


async def test_no_credentials_logged(client, mobile, async_session, caplog, monkeypatch):
    # Capture at the source even if another test changed propagation or root handlers.
    for name in ("uvicorn.error", "uvicorn.access", "uvicorn.asgi", "httpx"):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, "handlers", [*logger.handlers, caplog.handler])
        monkeypatch.setattr(logger, "propagate", False)
        monkeypatch.setattr(logger, "disabled", False)
        caplog.set_level(5, logger=name)
    login = await client.post(f"{AUTH}/login", json={**CREDENTIALS, "client": "ios"})
    assert login.status_code == 200
    signup = await client.post(
        f"{AUTH}/register",
        json={
            "email": "quinn@example.invalid",
            "password": "InventedPass123!",
            "client": "ios",
        },
    )
    assert signup.status_code == 201
    raw = mobile["refresh_token"]
    response = await refresh(client, raw)
    new_raw = response.json()["refresh_token"]
    bearer = response.json()["access_token"]
    # Exercise real Uvicorn message formats and HTTPX URL logging, including legacy WS query.
    logging.getLogger("uvicorn.error").info(
        '%s - "WebSocket %s" [accepted]', "client", f"/ws?token={bearer}"
    )
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "client", "POST", f"/auth?token={raw}", "1.1", 200
    )
    logging.getLogger("uvicorn.error").debug("Authorization: Bearer %s", bearer)
    logging.getLogger("uvicorn.asgi").log(5, "ASGI body: %s", {"refresh_token": raw})
    await refresh(client, "x" * 43)
    await client.post(f"{AUTH}/session/revoke", json={"refresh_token": new_raw})
    values = [raw, new_raw, bearer, hash_token(raw), hash_token(new_raw)]
    for issued in (login.json(), signup.json()):
        values.extend(
            [
                issued["refresh_token"],
                hash_token(issued["refresh_token"]),
                issued["token"]["access_token"],
            ]
        )
    for value in values:
        assert value not in caplog.text
    assert "[redacted]" in caplog.text
    assert engine.echo is False
    assert engine.sync_engine.hide_parameters is True
    assert raw not in repr(SessionTokenRequest(refresh_token=raw))


@pytest.mark.parametrize(
    "field,value",
    [
        ("AUTH_SESSION_IDLE_DAYS", 0),
        ("AUTH_SESSION_MAX_DAYS", 181),
    ],
)
async def test_settings_reject_unsafe_lifetimes(field, value):
    with pytest.raises(ValueError):
        Settings(_env_file=None, **{field: value})


@pytest.mark.parametrize("operation", ["double-refresh", "revoke", "revoke-all", "replay"])
async def test_concurrent_session_operations(tmp_path, monkeypatch, clock, operation):
    """Separate DB connections, forced overlap, actual SQLite writer contention.

    PostgreSQL uses the identical first UPDATE/RETURNING as a per-user row lock.
    A shared in-memory connection would hide races and is deliberately avoided.
    """
    race_engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'race.db'}",
        connect_args={"timeout": 15},
    )

    @event.listens_for(race_engine.sync_engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    factory = async_sessionmaker(race_engine, expire_on_commit=False)
    try:
        async with race_engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as db:
            user = User(email="casey@example.invalid", password_hash="unused-in-race")
            db.add(user)
            await db.commit()
            user_id = user.id
            first = await AuthSessionService(db).issue(user_id)
            raw = first.refresh_token
            if operation == "replay":
                current = await AuthSessionService(db).refresh(raw)
                clock[0] += timedelta(seconds=31)
                live_raw = current.refresh_token
            else:
                live_raw = raw

        both_entered = asyncio.Event()
        attempts = 0
        original = AuthSessionRepository.lock_user

        async def overlap(self, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 2:
                both_entered.set()
            result = await original(self, **kwargs)
            await asyncio.wait_for(both_entered.wait(), timeout=5)
            return result

        monkeypatch.setattr(AuthSessionRepository, "lock_user", overlap)

        async def action(which):
            async with factory() as db:
                service = AuthSessionService(db)
                if which == "refresh":
                    return await service.refresh(live_raw)
                if which == "revoke":
                    return await service.revoke(raw)
                if which == "replay":
                    return await service.refresh(raw)
                return await service.revoke_all(user_id)

        results = await asyncio.wait_for(
            asyncio.gather(
                action("refresh"),
                action("refresh" if operation == "double-refresh" else operation),
            ),
            timeout=15,
        )
        async with factory() as db:
            stored = await rows(db)
            live = [row for row in stored if row.revoked_at is None and row.replaced_by_id is None]
            if operation == "double-refresh":
                assert sum(result is not None for result in results) == 1
                assert len(stored) == 2 and not live
                assert len({row.family_id for row in stored}) == 1
                assert all(row.revoked_at is not None for row in stored)
            else:
                assert not live
                assert all(row.revoked_at is not None for row in stored)
    finally:
        await race_engine.dispose()
