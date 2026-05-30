import asyncio
import base64
import os
import sys
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import asyncssh
import pytest
from aiohttp import web
from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from opsdesk import worker
from opsdesk.cache import redis
from opsdesk.config import config
from opsdesk.db import engine, now, sessions
from opsdesk.main import app
from opsdesk.models import Capture, Target
from opsdesk.ssh import collect, connect
from tests.test_policy import LINUX_OUTPUT

ORIGIN = "https://opsdesk.test"
DATABASE = os.getenv("OPSDESK_TEST_DATABASE_URL")
REDIS = os.getenv("OPSDESK_TEST_REDIS_URL")
BACKEND = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    not DATABASE or not REDIS, reason="Integration PostgreSQL and Redis URLs are required"
)


class FixtureSSH(asyncssh.SSHServer):
    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return username == "operator" and password == "fixture-password"


async def process_ssh(process: asyncssh.SSHServerProcess[str]) -> None:
    if process.command:
        process.stdout.write(LINUX_OUTPUT)
    else:
        process.stdout.write("fixture ready\n")
        process.stdout.write(await process.stdin.readline())
    process.exit(0)


async def test_operator_workflows(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DATABASE and REDIS
    monkeypatch.setenv("DATABASE_URL", DATABASE)
    monkeypatch.setenv("REDIS_URL", REDIS)
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", PasswordHasher().hash("test-operator-password"))
    monkeypatch.setenv("ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("APP_ORIGIN", ORIGIN)
    monkeypatch.setenv("HTTP_ALLOWED_NETWORKS", '["127.0.0.1/32"]')
    migration = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "upgrade",
        "head",
        cwd=BACKEND,
    )
    assert await migration.wait() == 0
    config.cache_clear()
    calls: list[tuple[bytes, str | None]] = []

    async def health(_: web.Request) -> web.Response:
        return web.Response(status=204)

    async def receive(request: web.Request) -> web.Response:
        calls.append((await request.read(), request.headers.get("Authorization")))
        return web.json_response({"received": True})

    server_app = web.Application()
    server_app.router.add_get("/health", health)
    server_app.router.add_post("/receive", receive)
    test_server = web.AppRunner(server_app)
    await test_server.setup()
    site = web.TCPSite(test_server, "127.0.0.1", 0)
    await site.start()
    port = test_server.addresses[0][1]

    key = asyncssh.generate_private_key("ssh-ed25519")
    ssh = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_factory=FixtureSSH,
        server_host_keys=[key],
        process_factory=process_ssh,
    )
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(
                transport=ASGITransport(app=app),
                base_url=ORIGIN,
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            assert (await client.get("/health")).status_code == 200
            assert (await client.get("/api/targets")).status_code == 401
            assert (
                await client.post("/api/auth/login", json={"password": "wrong"})
            ).status_code == 401
            login = await client.post(
                "/api/auth/login", json={"password": "test-operator-password"}
            )
            assert login.status_code == 204
            cookie = login.headers["set-cookie"]
            assert cookie.startswith("__Host-opsdesk_session=")
            assert all(
                flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/")
            )
            assert "Domain=" not in cookie
            assert (await client.get("/api/auth/session")).json() == {"authenticated": True}
            previous_token = client.cookies.get("__Host-opsdesk_session")
            assert previous_token is not None
            assert (
                await client.post("/api/auth/login", json={"password": "test-operator-password"})
            ).status_code == 204
            assert client.cookies.get("__Host-opsdesk_session") != previous_token
            assert (
                await client.get(
                    "/api/auth/session",
                    headers={"Cookie": f"__Host-opsdesk_session={previous_token}"},
                )
            ).status_code == 401
            assert (
                await client.put(
                    "/api/settings", headers={"Origin": "https://invalid.example"}, json={}
                )
            ).status_code == 403

            server_data = {
                "name": "Test SSH",
                "kind": "server",
                "host": "127.0.0.1",
                "port": ssh.get_port(),
                "username": "operator",
                "host_key": key.export_public_key().decode(),
                "auth_method": "password",
                "secret": "fixture-password",
                "enabled": False,
            }
            bad = await client.post("/api/targets", json={**server_data, "port": 90000})
            assert bad.status_code == 422 and "fixture-password" not in bad.text
            saved = await client.post("/api/targets", json=server_data)
            assert saved.status_code == 201, saved.text
            assert "fixture-password" not in saved.text
            server_id = UUID(saved.json()["id"])
            async with sessions()() as db:
                target = await db.get(Target, server_id)
                assert target is not None and target.credential != b"fixture-password"
                assert (await collect(target)).cpu == 30
                async with (
                    connect(target) as connection,
                    connection.create_process(term_type="xterm") as proc,
                ):
                    assert "fixture ready" in await proc.stdout.readline()
                    proc.stdin.write("terminal input\n")
                    assert "terminal input" in await proc.stdout.readline()
                target.config = {
                    **target.config,
                    "host_key": asyncssh.generate_private_key("ssh-ed25519")
                    .export_public_key()
                    .decode(),
                }
                assert (
                    await collect(target)
                ).error == "Server host key did not match the saved key"

            target_data = {
                "name": "Integration health",
                "kind": "http",
                "server_id": str(server_id),
                "url": f"http://127.0.0.1:{port}/health",
                "expected_status": 200,
            }
            response = await client.post("/api/targets", json=target_data)
            assert response.status_code == 201, response.text
            id = UUID(response.json()["id"])
            job = next(item for item in await worker.claim() if item.id == id)
            await worker.execute(job)
            history = (await client.get(f"/api/targets/{id}/samples")).json()
            assert history[0]["result"]["status_code"] == 204
            alerts = (await client.get(f"/api/incidents?target_id={id}&active=true")).json()
            assert len(alerts) == 1
            event_id = alerts[0]["id"]
            assert (await client.post(f"/api/incidents/{event_id}/acknowledge")).status_code == 204
            assert (
                await client.put(f"/api/targets/{id}", json={**target_data, "expected_status": 204})
            ).status_code == 200
            next_job = next(item for item in await worker.claim() if item.id == id)
            await worker.execute(next_job)
            assert (await client.get(f"/api/incidents?target_id={id}&active=true")).json() == []
            assert len((await client.get(f"/api/targets/{id}/samples")).json()) >= 1

            hook_response = await client.post(
                "/api/hooks",
                json={
                    "name": "Integration hooks",
                    "replay_url": f"http://127.0.0.1:{port}/receive",
                },
            )
            assert hook_response.status_code == 201, hook_response.text
            hook = hook_response.json()
            public_path = f"/hooks/{hook['id']}"
            assert (await client.post(public_path, json={"test": True})).status_code == 404
            headers = {"X-OpsDesk-Token": hook["token"], "Authorization": "Bearer redact-me"}
            assert (
                await client.post(public_path, headers=headers, content=b"X" * (256 * 1024 + 1))
            ).status_code == 413
            captured = await client.post(
                public_path + "?sender=fixture", headers=headers, json={"test": True}
            )
            assert captured.status_code == 202, captured.text
            capture_id = captured.json()["id"]
            root = f"/api/hooks/{hook['id']}/captures"
            assert (await client.get(root + "?method=GET")).json()["items"] == []
            assert len((await client.get(root + "?method=POST")).json()["items"]) == 1
            request_path = root + "/" + capture_id
            detail = (await client.get(request_path)).json()
            raw = base64.b64decode(detail["body_base64"])
            assert detail["query"] == "sender=fixture"
            assert dict(detail["headers"])["authorization"] == "[redacted]"
            async with sessions().begin() as db:
                stored = await db.scalar(select(Capture).where(Capture.id == UUID(capture_id)))
                assert stored and raw not in stored.body
            delivery_id = str(uuid4())
            delivery_path = request_path + "/replay"
            data = {"delivery_id": delivery_id, "destination": hook["replay_url"]}
            results = await asyncio.gather(
                *(client.post(delivery_path, json=data) for _ in range(2))
            )
            assert all(result.status_code == 200 for result in results)
            assert calls == [(raw, None)]
            detail = (await client.get(request_path)).json()
            assert detail["deliveries"][0]["state"] == "delivered"
            recent = await client.get("/api/activity")
            assert recent.status_code == 200
            assert [item["kind"] for item in recent.json()[:2]] == ["delivery", "capture"]
            assert (
                await client.post(
                    delivery_path,
                    json={
                        **data,
                        "delivery_id": str(uuid4()),
                        "destination": "https://example.org",
                    },
                )
            ).status_code == 409
            assert (
                await client.post(
                    delivery_path, json={**data, "destination": "https://example.org"}
                )
            ).status_code == 409
            encoded = await client.post(
                public_path,
                headers={**headers, "Content-Encoding": "unsupported"},
                content=b"encoded content",
            )
            assert encoded.status_code == 202
            assert (
                await client.post(
                    f"{root}/{encoded.json()['id']}/replay",
                    json={**data, "delivery_id": str(uuid4())},
                )
            ).status_code == 422
            assert calls == [(raw, None)]
            await client.post(f"/api/hooks/{hook['id']}/rotate")
            assert (await client.post(public_path, headers=headers)).status_code == 404
            assert (await client.delete(f"/api/hooks/{hook['id']}")).status_code == 204

            async with sessions().begin() as db:
                target = await db.get(Target, id)
                assert target is not None
                target.next_check = now() - timedelta(seconds=1)
            claims = await asyncio.gather(worker.claim(), worker.claim())
            assert sum(item.id == id for batch in claims for item in batch) == 1
            await client.delete(f"/api/targets/{id}")
            await client.delete(f"/api/targets/{server_id}")
            assert (await client.post("/api/auth/logout")).status_code == 204
            assert (await client.get("/api/auth/session")).status_code == 401
    finally:
        ssh.close()
        await ssh.wait_closed()
        await test_server.cleanup()
        with suppress(Exception):
            await redis().aclose()
            await engine().dispose()
        redis.cache_clear()
        sessions.cache_clear()
        engine.cache_clear()
        config.cache_clear()
