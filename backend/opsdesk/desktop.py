import argparse
import asyncio
import contextlib
import socket
import sys
import threading
import traceback
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from opsdesk.cache import redis
from opsdesk.main import app, lifespan
from opsdesk.worker import work

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


def mount_workspace(frontend: Path) -> None:
    app.mount("/assets", StaticFiles(directory=frontend / "assets"))

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def workspace(path: str) -> FileResponse:
        if path.partition("/")[0] in {"api", "assets", "hooks", "health", "metrics"}:
            raise HTTPException(status_code=404)
        return FileResponse(frontend / "index.html", headers=SECURITY_HEADERS)


async def supervise_worker(server: uvicorn.Server) -> None:
    try:
        await work()
        raise RuntimeError("Desktop worker exited unexpectedly")
    finally:
        server.should_exit = True


async def serve(listener: socket.socket) -> None:
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            lifespan="off",
            access_log=False,
            proxy_headers=False,
            server_header=False,
            ws_max_size=65536,
            timeout_graceful_shutdown=2,
        )
    )

    def wait_for_window_close() -> None:
        sys.stdin.buffer.read()
        server.should_exit = True

    threading.Thread(target=wait_for_window_close, daemon=True).start()
    async with lifespan(app):
        await redis().ping()
        worker = asyncio.create_task(supervise_worker(server))
        try:
            await server.serve(sockets=[listener])
        finally:
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local OpsDesk desktop server")
    parser.add_argument("frontend", type=Path)
    parser.add_argument("log_file", type=Path)
    args = parser.parse_args()

    with (
        args.log_file.open("w", encoding="utf-8", buffering=1) as log,
        contextlib.redirect_stdout(log),
        contextlib.redirect_stderr(log),
    ):
        try:
            mount_workspace(args.frontend)
            with socket.socket() as listener:
                if sys.platform == "win32":
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                listener.bind(("127.0.0.1", 8080))
                config_path = Path(getattr(sys, "_MEIPASS", Path.cwd())) / "alembic.ini"
                command.upgrade(Config(str(config_path)), "head")
                asyncio.run(serve(listener))
        except Exception:
            traceback.print_exc()
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
