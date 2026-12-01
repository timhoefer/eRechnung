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
    """Select a Unicode file through the Shell API, without command-line parsing."""
    import ctypes
    from ctypes import wintypes

    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        raise OSError("Windows Shell integration is unavailable")
    ole32 = win_dll("ole32")
    shell32 = win_dll("shell32")

    def check_hresult(result, function, arguments):
        if result < 0:
            raise OSError(f"{function.__name__} failed: HRESULT 0x{result & 0xFFFFFFFF:08X}")
        return result

    # OleDLL treats every result as a 32-bit HRESULT, including pointers and
    # void functions. Use WinDLL with explicit types and check only HRESULTs.
    for function in (ole32.CoInitializeEx, shell32.SHParseDisplayName,
                     shell32.SHOpenFolderAndSelectItems):
        function.restype = ctypes.c_long
        function.errcheck = check_hresult
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    shell32.SHParseDisplayName.argtypes = [
        wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
    ]
    shell32.SHOpenFolderAndSelectItems.argtypes = [
        ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD,
    ]
    shell32.ILFindLastID.argtypes = [ctypes.c_void_p]
    shell32.ILFindLastID.restype = ctypes.c_void_p
    # Flask workers have no UI message loop, so use the multithreaded apartment.
    # A single-threaded apartment promises a message pump to COM/Shell callers.
    ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
    item = ctypes.c_void_p()
    folder = ctypes.c_void_p()
    try:
        path = path.resolve()
        shell32.SHParseDisplayName(str(path), None, ctypes.byref(item), 0, None)
        shell32.SHParseDisplayName(str(path.parent), None, ctypes.byref(folder), 0, None)
        # Supply the parent and its relative child explicitly. The single-PIDL
        # shorthand can open a folder without selection on newer Explorer builds.
        children = (ctypes.c_void_p * 1)(shell32.ILFindLastID(item))
        shell32.SHOpenFolderAndSelectItems(folder, 1, children, 0)
    finally:
        if folder.value:
            ole32.CoTaskMemFree(folder)
        if item.value:
            ole32.CoTaskMemFree(item)
        ole32.CoUninitialize()
