"""Verify the frozen Windows client against a loopback HTTP fixture."""

import argparse
import ctypes
import subprocess
import threading
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic, sleep

workspace_requested = threading.Event()


class WorkspaceFixture(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            content_type, body = "application/json", b'{"status":"ready"}'
        elif self.path == "/":
            content_type, body = "text/html", b"<!doctype html><title>OpsDesk fixture</title>"
            workspace_requested.set()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def request_close(pid: int) -> bool:
    user32 = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    requested = False

    @callback
    def close_window(window: int, _parameter: int) -> bool:
        nonlocal requested
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(window):
            wm_close = 0x0010
            requested = bool(user32.PostMessageW(window, wm_close, 0, 0))
            return not requested
        return True

    user32.EnumWindows(close_window, 0)
    return requested


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    bundle = parser.parse_args().bundle.resolve()
    subprocess.run([str(bundle / "opsdesk-backend.exe"), "--help"], check=True, timeout=20)

    with ThreadingHTTPServer(("127.0.0.1", 8080), WorkspaceFixture) as fixture:
        thread = threading.Thread(target=fixture.serve_forever, daemon=True)
        thread.start()
        try:
            client = subprocess.Popen([str(bundle / "OpsDesk.exe")])
            try:
                deadline = monotonic() + 30
                while not workspace_requested.wait(0.25):
                    if client.poll() is not None or monotonic() >= deadline:
                        raise RuntimeError("The frozen desktop client did not load the workspace")
                deadline = monotonic() + 5
                while not request_close(client.pid):
                    if client.poll() is not None or monotonic() >= deadline:
                        raise RuntimeError("Could not close the frozen desktop window")
                    sleep(0.1)
                if client.wait(timeout=10) != 0:
                    raise RuntimeError("The frozen desktop client exited with an error")
            finally:
                if client.poll() is None:
                    client.kill()
                    client.wait(timeout=5)
        finally:
            fixture.shutdown()
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
