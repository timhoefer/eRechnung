# Windows x64 onedir bundle. Build with scripts/build_windows.ps1.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

native = Path(os.environ["ERECHNUNG_NATIVE_DIR"])
if not (native / "bin/libpango-1.0-0.dll").is_file():
    raise RuntimeError("Install the MSYS2 UCRT64 Pango package first")

datas = [(name, name) for name in ("templates", "static", "schematron")]
datas += [("LICENSE", "."), ("THIRD_PARTY_NOTICES.md", ".")]
datas += [(str(native / "share/licenses"), "licenses/native")]
binaries = [(str(path), "native") for path in (native / "bin").glob("*.dll")]
hiddenimports = ["cffi"]
for package in ("weasyprint", "saxonche", "webview"):
    data, binary, imports = collect_all(package)
    datas += data
    binaries += binary
    hiddenimports += imports
datas += collect_data_files("drafthorse") + copy_metadata("drafthorse")

a = Analysis(
    ["desktop.py"], pathex=[], binaries=binaries, datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "gi"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="eRechnung",
    console=False, upx=False, icon="build/windows/icon.ico",
)
coll = COLLECT(exe, a.binaries, a.datas, name="eRechnung-Beta", upx=False)
