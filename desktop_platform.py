"""Platform integration shared by the desktop entry point and Flask routes."""
import os
import sys
from pathlib import Path
from xml.sax.saxutils import escape

_dll_directories: list = []  # Keep handles alive for the lifetime of the process.


def frozen_data_dir(platform: str, home: Path, environ) -> Path:
    if platform == "win32":
        local = environ.get("LOCALAPPDATA")
        return (Path(local) if local else home / "AppData" / "Local") / "eRechnung Beta"
    return home / "Library" / "Application Support" / "eRechnung"


def configure_windows_runtime(resources: Path, data: Path) -> None:
    """Load only our bundled Pango stack; no MSYS2 installation is needed at runtime."""
    native = resources / "native"
    add_directory = getattr(os, "add_dll_directory", None)
    if add_directory is None:
        raise RuntimeError("Windows DLL loading is unavailable")
    _dll_directories.append(add_directory(str(native)))
    os.environ["WEASYPRINT_DLL_DIRECTORIES"] = str(native)
    # The MSYS2 fontconfig defaults contain build-machine paths. Generate a small
    # native configuration instead; Windows may be installed on a different drive.
    config = data / "cache" / "fontconfig"
    config.mkdir(parents=True, exist_ok=True)
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    target = config / "fonts.conf"
    target.write_text(
        '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">'
        f'<fontconfig><dir>{escape(fonts.as_posix())}</dir>'
        f'<cachedir>{escape(config.as_posix())}</cachedir></fontconfig>', encoding="utf-8",
    )
    os.environ["FONTCONFIG_FILE"] = str(target)


def can_browse_folder(config) -> bool:
    return sys.platform == "darwin" or callable(config.get("BROWSE_FOLDER"))


def reveal_windows_file(path: Path) -> None:
    """Open Explorer and select the file after its folder view is ready."""
    import time

    import pythoncom
    import pywintypes
    import win32com.client

    path = path.resolve(strict=True)
    start_file = getattr(os, "startfile", None)
    if start_file is None:
        raise OSError("Windows Shell integration is unavailable")

    def select_in_explorer():
        shell = win32com.client.Dispatch("Shell.Application")
        start_file(str(path.parent))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            for window in shell.Windows():
                try:
                    view = window.Document
                    if Path(view.Folder.Self.Path) != path.parent:
                        continue
                    item = view.Folder.ParseName(path.name)
                    if item is None:
                        continue
                    # Select, deselect other items, scroll into view, and focus.
                    view.SelectItem(item, 1 | 4 | 8 | 16)
                    selected = view.SelectedItems()
                    if any(Path(selected.Item(i).Path) == path for i in range(selected.Count)):
                        return
                except (pywintypes.com_error, AttributeError):
                    # Explorer windows can be navigating or closing mid-query.
                    continue
            pythoncom.PumpWaitingMessages()
            time.sleep(0.1)
        raise OSError("Explorer did not select the invoice within 15 seconds")

    # Pump this worker's COM messages while Explorer loads, and release all
    # automation objects before uninitializing its apartment.
    pythoncom.CoInitialize()
    try:
        select_in_explorer()
    finally:
        pythoncom.CoUninitialize()
