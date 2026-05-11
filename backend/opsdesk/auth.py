import hashlib
import secrets

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, Field, SecretStr

from opsdesk.cache import limited, redis
from opsdesk.config import config

router = APIRouter(prefix="/api/auth", tags=["authentication"])
COOKIE = "opsdesk_session"
hasher = PasswordHasher()
password_workers = CapacityLimiter(2)


class Login(BaseModel):
    password: SecretStr = Field(min_length=1, max_length=1024)


def session_key(token: str) -> str:
    password_version = config().admin_password_hash.get_secret_value()
    digest = hashlib.sha256(f"{password_version}:{token}".encode()).hexdigest()
    return f"opsdesk:session:{digest}"


async def session_valid(token: str | None) -> bool:
    return bool(token and len(token) == 43 and await redis().exists(session_key(token)))


def require_origin(request: Request) -> None:
    if request.headers.get("origin") != config().app_origin:
        raise HTTPException(403, "Invalid browser origin")


async def operator(request: Request) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_origin(request)
    if not await session_valid(request.cookies.get(COOKIE)):
        raise HTTPException(401, "Sign in required")


async def websocket_authorized(socket: WebSocket) -> bool:
    return socket.headers.get("origin") == config().app_origin and await session_valid(
        socket.cookies.get(COOKIE)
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

    token = secrets.token_urlsafe(32)
    ttl = config().session_hours * 3600
    await redis().setex(session_key(token), ttl, "operator")
    previous = request.cookies.get(COOKIE)
    if previous and len(previous) == 43:
        await redis().delete(session_key(previous))
    response.set_cookie(
        COOKIE, token, max_age=ttl, httponly=True, secure=config().secure_cookie, samesite="strict"
    )


@router.get("/session", dependencies=[Depends(operator)])
async def whoami() -> dict[str, bool]:
    return {"authenticated": True}


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    require_origin(request)
    token = request.cookies.get(COOKIE)
    if token and len(token) == 43:
        await redis().delete(session_key(token))
    response.delete_cookie(COOKIE, httponly=True, secure=config().secure_cookie, samesite="strict")
