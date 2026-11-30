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
