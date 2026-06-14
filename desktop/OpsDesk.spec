from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent
backend_path = root / "backend"
source = backend_path / "opsdesk"

gui = Analysis(
    [str(root / "desktop" / "windows.py")],
    datas=[(str(root / "frontend" / "dist"), "frontend")],
)
backend = Analysis(
    [str(source / "desktop.py")],
    pathex=[str(backend_path)],
    datas=[
        (str(backend_path / "alembic.ini"), "."),
        (str(backend_path / "migrations" / "env.py"), "migrations"),
        (str(backend_path / "migrations" / "versions" / "*.py"), "migrations/versions"),
    ],
    hiddenimports=[
        "sqlalchemy.dialects.postgresql.asyncpg",
        *collect_submodules("uvicorn"),
    ],
)
gui_exe = EXE(PYZ(gui.pure), gui.scripts, [], exclude_binaries=True, name="OpsDesk", console=False)
backend_exe = EXE(
    PYZ(backend.pure),
    backend.scripts,
    [],
    exclude_binaries=True,
    name="opsdesk-backend",
    console=True,
)
bundle = COLLECT(
    gui_exe,
    backend_exe,
    gui.binaries,
    backend.binaries,
    gui.datas,
    backend.datas,
    name="OpsDesk",
    upx=False,
)
