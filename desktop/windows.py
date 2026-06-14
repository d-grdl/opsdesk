import json
import sys
from pathlib import Path
from time import monotonic

from PySide6.QtCore import (
    QLockFile,
    QProcess,
    QProcessEnvironment,
    QStandardPaths,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QCloseEvent
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

LOCAL = "http://localhost:8080"


def origin(value: str) -> str:
    url = QUrl(value.strip(), QUrl.ParsingMode.StrictMode)
    scheme, host, port = url.scheme(), url.host(), url.port()
    if (
        not url.isValid()
        or not host
        or port == 0
        or (
            scheme != "https"
            and (scheme != "http" or host not in {"localhost", "127.0.0.1", "::1"})
        )
        or url.userInfo()
    ):
        return ""
    authority = f"[{host}]" if ":" in host else host
    suffix = f":{port}" if port not in {-1, 443 if scheme == "https" else 80} else ""
    return f"{scheme}://{authority}{suffix}"


def server_address(value: str) -> str:
    url = QUrl(value.strip(), QUrl.ParsingMode.StrictMode)
    if url.path() in {"", "/"} and not url.hasQuery() and not url.hasFragment():
        return origin(value)
    return ""


class WorkspacePage(QWebEnginePage):
    server = LOCAL

    def acceptNavigationRequest(
        self, url: QUrl | str, navigation_type: QWebEnginePage.NavigationType, is_main_frame: bool
    ) -> bool:
        address = QUrl(url).toString().removeprefix("blob:")
        return not is_main_frame or origin(address) == self.server


class WorkspaceWindow(QMainWindow):
    def __init__(self, data: Path) -> None:
        super().__init__()
        self.setWindowTitle("OpsDesk")
        self.resize(1280, 800)
        self.setMinimumSize(520, 440)

        self.settings = data / "server.txt"
        self.log_file = data / "backend.log"
        try:
            self.server = server_address(self.settings.read_text(encoding="utf-8")) or LOCAL
        except (OSError, UnicodeError):
            self.server = LOCAL

        profile = QWebEngineProfile("OpsDesk", QApplication.instance())
        profile.setPersistentStoragePath(str(data / "browser"))
        profile.setCachePath(str(data / "cache"))
        profile.downloadRequested.connect(self.save_download)
        self.view = QWebEngineView()
        self.page = WorkspacePage(profile, self.view)
        self.view.setPage(self.page)
        self.view.loadFinished.connect(self.workspace_loaded)

        self.status_text = QLabel()
        self.status_text.setWordWrap(True)
        self.retry = QPushButton("Retry")
        self.retry.clicked.connect(self.connect_workspace)
        status = QWidget()
        layout = QVBoxLayout(status)
        layout.addStretch()
        layout.addWidget(self.status_text)
        layout.addWidget(self.retry)
        layout.addStretch()
        self.panels = QStackedWidget()
        self.panels.addWidget(status)
        self.panels.addWidget(self.view)
        self.setCentralWidget(self.panels)

        self.connection_menu = self.menuBar().addMenu("&Connection")
        reload_action = self.connection_menu.addAction("&Reload", self.connect_workspace)
        reload_action.setShortcut("Ctrl+R")
        address_action = self.connection_menu.addAction("Server &address…", self.change_address)
        address_action.setShortcut("Ctrl+L")

        self.network = QNetworkAccessManager(self)
        self.network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self.backend = QProcess(self)
        self.backend.errorOccurred.connect(self.backend_launch_error)
        self.backend.finished.connect(self.backend_finished)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.probe)
        self.stop_timer = QTimer(self)
        self.stop_timer.setSingleShot(True)
        self.stop_timer.timeout.connect(self.backend.kill)
        self.health_reply: QNetworkReply | None = None
        self.deadline: float | None = None
        self.closing = False
        self.stopping_backend = False
        self.restart_backend = False
        self.backend_failed = False
        QTimer.singleShot(0, self.connect_workspace)

    def show_status(self, message: str, *, retry: bool = False) -> None:
        self.status_text.setText(message)
        self.retry.setVisible(retry)
        self.panels.setCurrentIndex(0)

    def connect_workspace(self) -> None:
        self.backend_failed = False
        self.connection_menu.setEnabled(False)
        self.stop_probing()
        self.page.server = self.server
        self.show_status(f"Connecting to OpsDesk\n{self.server}")
        if self.server == LOCAL:
            self.deadline = None
            self.probe()
        else:
            self.view.load(QUrl(self.server))

    def probe(self) -> None:
        request = QNetworkRequest(QUrl(f"{LOCAL}/health"))
        request.setTransferTimeout(1500)
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
        )
        reply = self.network.get(request)
        self.health_reply = reply
        reply.finished.connect(lambda: self.check_health(reply))

    def stop_probing(self) -> None:
        self.timer.stop()
        if self.health_reply is not None:
            reply = self.health_reply
            self.health_reply = None
            reply.abort()

    def check_health(self, reply: QNetworkReply) -> None:
        if reply is not self.health_reply:
            reply.deleteLater()
            return
        self.health_reply = None
        try:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            payload = bytes(reply.readAll().data())
            ready = status == 200 and json.loads(payload) == {"status": "ready"}
        except ValueError:
            ready = False
        finally:
            reply.deleteLater()
        if self.closing:
            return
        if ready:
            self.view.load(QUrl(LOCAL))
        elif self.deadline is None:
            self.start_backend()
        elif (
            self.backend.state() == QProcess.ProcessState.NotRunning or monotonic() >= self.deadline
        ):
            self.backend_error("Could not start local OpsDesk. Check PostgreSQL and Redis.")
        else:
            self.timer.start(350)

    def start_backend(self) -> None:
        if self.backend.state() != QProcess.ProcessState.NotRunning:
            self.restart_backend = True
            self.stop_backend()
            return

        if getattr(sys, "frozen", False):
            folder = Path(sys.executable).resolve().parent
            frontend = Path(getattr(sys, "_MEIPASS", folder)) / "frontend"
            program = folder / "opsdesk-backend.exe"
            args: list[str] = []
            if not (folder / ".env").is_file():
                folder = next(
                    (
                        parent
                        for parent in folder.parents
                        if (parent / "backend" / "alembic.ini").is_file()
                        and (parent / ".env").is_file()
                    ),
                    folder,
                )
        else:
            folder = Path(__file__).resolve().parents[1] / "backend"
            frontend = folder.parent / "frontend" / "dist"
            program = Path(sys.executable)
            if program.name.lower() == "pythonw.exe":
                program = program.with_name("python.exe")
            args = ["-m", "opsdesk.desktop"]

        if not (frontend / "index.html").is_file():
            self.show_status(
                "Build the OpsDesk frontend with npm run build in frontend/.", retry=True
            )
            self.connection_menu.setEnabled(True)
            return

        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("APP_ORIGIN", LOCAL)
        self.backend.setProcessEnvironment(environment)
        self.backend.setWorkingDirectory(str(folder))
        self.deadline = monotonic() + 45
        self.show_status("Starting the OpsDesk API and background worker…")
        self.timer.start(350)
        self.backend.start(str(program), [*args, str(frontend), str(self.log_file)])

    def backend_launch_error(self, error: QProcess.ProcessError) -> None:
        if error != QProcess.ProcessError.FailedToStart:
            return
        self.stop_timer.stop()
        self.stopping_backend = False
        self.restart_backend = False
        if self.closing:
            self.close()
            return
        self.backend_error(f"Could not launch the backend.\n{self.backend.errorString()}")

    def backend_error(self, message: str) -> None:
        self.backend_failed = True
        self.stop_probing()
        self.view.stop()
        self.show_status(f"{message}\nStartup log: {self.log_file}", retry=True)
        self.stop_backend()
        self.retry.setEnabled(not self.stopping_backend)
        self.connection_menu.setEnabled(not self.stopping_backend)

    def backend_finished(self) -> None:
        self.stop_timer.stop()
        expected = self.stopping_backend
        self.stopping_backend = False
        if self.closing:
            self.close()
        elif self.restart_backend:
            self.restart_backend = False
            self.start_backend()
        elif expected:
            self.retry.setEnabled(True)
            self.connection_menu.setEnabled(True)
        elif self.server == LOCAL:
            self.backend_error("The local OpsDesk backend stopped.")

    def workspace_loaded(self, ok: bool) -> None:
        if self.closing or self.backend_failed:
            return
        self.connection_menu.setEnabled(True)
        if ok:
            self.panels.setCurrentWidget(self.view)
            self.view.setFocus()
        elif self.panels.currentWidget() != self.view:
            self.show_status(f"Could not connect to {self.server}", retry=True)

    def change_address(self) -> None:
        value, accepted = QInputDialog.getText(
            self, "OpsDesk server", "Server origin (HTTPS or localhost HTTP)", text=self.server
        )
        if not accepted:
            return
        next_server = server_address(value)
        if not next_server:
            QMessageBox.warning(
                self, "Invalid server address", "Enter an HTTPS or localhost origin."
            )
            return
        try:
            self.settings.write_text(next_server, encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Could not save server address", str(error))
            return
        self.server = next_server
        self.connect_workspace()

    def save_download(self, download: QWebEngineDownloadRequest) -> None:
        destination, _ = QFileDialog.getSaveFileName(
            self,
            "Save payload",
            str(Path(download.downloadDirectory()) / download.downloadFileName()),
        )
        if destination:
            path = Path(destination)
            download.setDownloadDirectory(str(path.parent))
            download.setDownloadFileName(path.name)
            download.accept()

    def stop_backend(self) -> None:
        if not self.stopping_backend and self.backend.state() != QProcess.ProcessState.NotRunning:
            self.stopping_backend = True
            self.stop_timer.start(4000)
            self.backend.closeWriteChannel()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.closing = True
        self.stop_probing()
        self.connection_menu.setEnabled(False)
        self.retry.setEnabled(False)
        if self.backend.state() != QProcess.ProcessState.NotRunning:
            event.ignore()
            self.stop_backend()
            return
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("OpsDesk")
    data = Path(
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    )
    data /= "OpsDesk"
    try:
        data.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        QMessageBox.warning(None, "OpsDesk", f"Could not open the data directory.\n{error}")
        return
    lock = QLockFile(str(data / "desktop.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if lock.error() == QLockFile.LockError.LockFailedError:
            QMessageBox.information(None, "OpsDesk", "OpsDesk is already open.")
        else:
            QMessageBox.warning(None, "OpsDesk", f"Could not lock the data directory.\n{data}")
        return
    window = WorkspaceWindow(data)
    window.show()
    app.exec()
    window.deleteLater()
    lock.unlock()


if __name__ == "__main__":
    main()
