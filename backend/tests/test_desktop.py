import pytest
import uvicorn

from opsdesk import desktop


async def test_desktop_worker_failure_stops_server(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail() -> None:
        raise RuntimeError("worker failed")

    monkeypatch.setattr(desktop, "work", fail)
    server = uvicorn.Server(uvicorn.Config(desktop.app))

    with pytest.raises(RuntimeError, match="worker failed"):
        await desktop.supervise_worker(server)

    assert server.should_exit
