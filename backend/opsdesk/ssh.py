import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import asyncssh
from cryptography.fernet import InvalidToken
from pydantic import BaseModel, ValidationError

from opsdesk.config import config
from opsdesk.models import Target
from opsdesk.schemas import Reading, ServerInput


class SSHError(ValueError):
    pass


class Credential(BaseModel):
    value: str
    passphrase: str | None = None


def credentials(data: ServerInput, existing: Target | None) -> bytes:
    try:
        asyncssh.import_public_key(data.host_key)
    except asyncssh.KeyImportError as exc:
        raise SSHError("Enter the server's OpenSSH public host key") from exc
    if data.secret is None:
        connection_fields = ("host", "port", "username", "host_key", "auth_method")
        if (
            existing
            and existing.credential
            and all(existing.config[key] == getattr(data, key) for key in connection_fields)
        ):
            return existing.credential
        raise SSHError("Supply a password or private key")
    value = data.secret.get_secret_value()
    passphrase = data.passphrase.get_secret_value() if data.passphrase else None
    if data.auth_method == "key":
        try:
            asyncssh.import_private_key(value, passphrase)
        except (asyncssh.KeyImportError, asyncssh.KeyEncryptionError) as exc:
            raise SSHError("Private key or passphrase is invalid") from exc
    return config().cipher.encrypt(
        Credential(value=value, passphrase=passphrase).model_dump_json().encode()
    )


@asynccontextmanager
async def connect(target: Target) -> AsyncIterator[asyncssh.SSHClientConnection]:
    data = target.config
    if not target.credential:
        raise SSHError("Missing SSH credential")
    try:
        stored = Credential.model_validate_json(config().cipher.decrypt(target.credential))
        host_key = asyncssh.import_public_key(str(data["host_key"]))
        password = stored.value if data["auth_method"] == "password" else None
        keys = (
            [asyncssh.import_private_key(stored.value, stored.passphrase)]
            if password is None
            else None
        )
        port = data["port"]
        assert isinstance(port, int)
        connection = await asyncssh.connect(
            str(data["host"]),
            port,
            username=str(data["username"]),
            password=password,
            client_keys=keys,
            agent_path=None,
            config=None,
            known_hosts=([host_key], [], []),
            preferred_auth="password" if password is not None else "publickey",
            connect_timeout=8,
            login_timeout=6,
            keepalive_interval=20,
            keepalive_count_max=2,
        )
    except asyncssh.HostKeyNotVerifiable as exc:
        raise SSHError("Server host key did not match the saved key") from exc
    except asyncssh.PermissionDenied as exc:
        raise SSHError("SSH authentication failed") from exc
    except (
        InvalidToken,
        asyncssh.KeyImportError,
        asyncssh.KeyEncryptionError,
        ValidationError,
    ) as exc:
        raise SSHError("Stored SSH credential or host key could not be loaded") from exc
    except (asyncssh.Error, OSError, TimeoutError) as exc:
        raise SSHError("Could not connect to the SSH server") from exc
    try:
        yield connection
    finally:
        connection.close()
        with suppress(TimeoutError, OSError, asyncssh.Error):
            async with asyncio.timeout(2):
                await connection.wait_closed()


COLLECT = """LC_ALL=C; export LC_ALL
head -n 1 /proc/stat
sleep 1
head -n 1 /proc/stat
awk '/^MemTotal:|^MemAvailable:/ {print $2}' /proc/meminfo
df -P / | awk 'NR == 2 {print $5}'
cat /proc/loadavg /proc/uptime
"""


def parse_metrics(output: str) -> Reading:
    before, after, total_ram, available_ram, disk, load, uptime = output.splitlines()
    first, second = (list(map(int, row.split()[1:9])) for row in (before, after))
    total = sum(second) - sum(first)
    idle = (second[3] + second[4]) - (first[3] + first[4])
    cpu = min(100, max(0, 100 * (total - idle) / max(total, 1)))
    return Reading(
        ok=True,
        cpu=round(cpu, 1),
        ram=round(100 * (1 - int(available_ram) / int(total_ram)), 1),
        disk=float(disk.rstrip("%")),
        load=float(load.split()[0]),
        uptime=int(float(uptime.split()[0])),
    )


async def collect(target: Target) -> Reading:
    try:
        async with (
            asyncio.timeout(15),
            connect(target) as connection,
            connection.create_process(COLLECT, stderr=asyncssh.DEVNULL) as process,
        ):
            chunks: list[str] = []
            size = 0
            while chunk := await process.stdout.read(1024):
                size += len(chunk)
                if size > 4096:
                    raise SSHError("Unexpected Linux metrics output")
                chunks.append(chunk)
            await process.wait()
            if process.exit_status != 0:
                raise SSHError("Linux metrics command failed")
            return parse_metrics("".join(chunks))
    except SSHError as exc:
        return Reading(ok=False, error=str(exc))
    except (TimeoutError, OSError, asyncssh.Error, ValueError, IndexError, ZeroDivisionError):
        return Reading(ok=False, error="Could not collect Linux metrics")
