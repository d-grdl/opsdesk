import hashlib
import secrets

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
from pydantic import Field, SecretStr

from opsdesk.cache import limited, redis
from opsdesk.config import config
from opsdesk.schemas import Input

router = APIRouter(prefix="/api/auth", tags=["authentication"])
COOKIE = "opsdesk_session"
hasher = PasswordHasher()
password_workers = CapacityLimiter(2)


class Login(Input):
    password: SecretStr = Field(min_length=1, max_length=1024)


def session_key(token: str) -> str:
    settings = config()
    password_version = settings.admin_password_hash.get_secret_value()
    if settings.secure_cookie:
        password_version = f"host-only:{password_version}"
    digest = hashlib.sha256(f"{password_version}:{token}".encode()).hexdigest()
    return f"opsdesk:session:{digest}"


def session_cookie() -> str:
    return f"__Host-{COOKIE}" if config().secure_cookie else COOKIE


async def session_valid(token: str | None) -> bool:
    return bool(token and len(token) == 43 and await redis().exists(session_key(token)))


def require_origin(request: Request) -> None:
    if request.headers.get("origin") != config().app_origin:
        raise HTTPException(403, "Invalid browser origin")


async def operator(request: Request) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_origin(request)
    if not await session_valid(request.cookies.get(session_cookie())):
        raise HTTPException(401, "Sign in required")


async def websocket_authorized(socket: WebSocket) -> bool:
    return socket.headers.get("origin") == config().app_origin and await session_valid(
        socket.cookies.get(session_cookie())
    )


@router.post("/login", status_code=204)
async def login(data: Login, request: Request, response: Response) -> None:
    require_origin(request)
    client = request.client.host if request.client else "unknown"
    if await limited(f"login:{client}", 12, 60):
        raise HTTPException(429, "Too many sign-in attempts", headers={"Retry-After": "60"})
    try:
        await to_thread.run_sync(
            hasher.verify,
            config().admin_password_hash.get_secret_value(),
            data.password.get_secret_value(),
            limiter=password_workers,
        )
    except VerificationError as exc:
        raise HTTPException(401, "Invalid password") from exc
    except InvalidHashError as exc:
        raise HTTPException(503, "Operator password hash is invalid") from exc

    token = secrets.token_urlsafe(32)
    ttl = config().session_hours * 3600
    name = session_cookie()
    previous = request.cookies.get(name)
    async with redis().pipeline(transaction=True) as update:
        update.setex(session_key(token), ttl, "operator")
        if previous and len(previous) == 43:
            update.delete(session_key(previous))
        await update.execute()
    response.set_cookie(
        name, token, max_age=ttl, httponly=True, secure=config().secure_cookie, samesite="strict"
    )


@router.get("/session", dependencies=[Depends(operator)])
async def whoami() -> dict[str, bool]:
    return {"authenticated": True}


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    require_origin(request)
    name = session_cookie()
    token = request.cookies.get(name)
    if token and len(token) == 43:
        await redis().delete(session_key(token))
    response.delete_cookie(name, httponly=True, secure=config().secure_cookie, samesite="strict")
