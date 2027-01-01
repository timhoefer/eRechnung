"""Check Windows startup without opening a window or loading a page."""
import ctypes
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import windows_startup


@pytest.mark.parametrize(("success", "enabled"), [(1, 1), (1, 0), (0, 1)])
def test_motion_respects_windows_preference(monkeypatch, success, enabled):
    def query(action, _param, result, _flags):
        assert action == 0x1042
        ctypes.cast(result, ctypes.POINTER(ctypes.c_int))[0] = enabled
        return success

    user32 = SimpleNamespace(SystemParametersInfoW=query)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    assert windows_startup._motion_enabled() is bool(success and enabled)


def test_motion_defaults_to_still_if_windows_query_fails(monkeypatch):
    user32 = SimpleNamespace(SystemParametersInfoW=MagicMock(side_effect=OSError))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    assert not windows_startup._motion_enabled()


@pytest.mark.parametrize(("contrast", "motion"), [(True, True), (False, False)])
def test_accessibility_settings_keep_the_static_icon(monkeypatch, contrast, motion):
    monkeypatch.setattr(windows_startup, "_motion_enabled", lambda: motion)
    form = SimpleNamespace(Icon=MagicMock())
    assert windows_startup._startup_image(form, contrast) is form.Icon.ToBitmap.return_value
    form.Icon.ToBitmap.assert_called_once_with()


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows Forms")
@pytest.mark.parametrize("dismissal", ["navigation", "failure", "close"])
def test_startup_disposes_animation_and_unsubscribes(monkeypatch, tmp_path, dismissal):
    clr = pytest.importorskip("clr")
    clr.AddReference("System.Drawing")
    clr.AddReference("System.Windows.Forms")
    from System.Drawing import ImageAnimator, Size, SystemIcons
    from System.Windows.Forms import Panel, SystemInformation

    gif = tmp_path / "startup.gif"
    gif.write_bytes(windows_startup._STARTUP_GIF.read_bytes())
    monkeypatch.setattr(windows_startup, "_STARTUP_GIF", gif)
    monkeypatch.setattr(windows_startup, "_motion_enabled", lambda: True)
    host = Panel()
    host.Size = Size(960, 640)  # Give both rows room at the simulated 150% display scale.
    ready, completed = MagicMock(), MagicMock()
    ready.__iadd__.return_value = ready
    completed.__iadd__.return_value = completed
    view = SimpleNamespace(CoreWebView2InitializationCompleted=ready, NavigationCompleted=completed)
    try:
        form = SimpleNamespace(Controls=host.Controls, Icon=SystemIcons.Application,
                               DeviceDpi=144, is_dark_theme=lambda: True, webview=view)
        windows_startup.show_startup(form)
        overlay = host.Controls[0]
        icon = overlay.Controls[0]
        assert icon.Width == icon.Height == 144
        assert ImageAnimator.CanAnimate(icon.Image) == (not SystemInformation.HighContrast)
        assert "eRechnung" in overlay.Controls[1].Text
        initialized = ready.__iadd__.call_args.args[0]
        navigated = completed.__iadd__.call_args.args[0]
        if dismissal == "close":
            host.Dispose()
        else:
            initialized(view, SimpleNamespace(IsSuccess=dismissal == "navigation"))
            if dismissal == "navigation":
                assert not overlay.IsDisposed
                navigated(view, None)
            assert host.Controls.Count == 0
        assert overlay.IsDisposed
        ready.__isub__.assert_called_once_with(initialized)
        completed.__isub__.assert_called_once_with(navigated)
        gif.unlink()  # Image.FromFile locks the GIF until Image.Dispose.
    finally:
        host.Dispose()


@pytest.mark.skipif(sys.platform != "win32", reason="Requires System.Drawing")
@pytest.mark.parametrize("corrupt", [False, True])
def test_static_icon_when_animation_is_unreadable(monkeypatch, tmp_path, corrupt):
    clr = pytest.importorskip("clr")
    clr.AddReference("System.Drawing")
    gif = tmp_path / "startup.gif"
    if corrupt:
        gif.write_bytes(b"corrupt")
    monkeypatch.setattr(windows_startup, "_STARTUP_GIF", gif)
    monkeypatch.setattr(windows_startup, "_motion_enabled", lambda: True)
    form = SimpleNamespace(Icon=MagicMock())
    assert windows_startup._startup_image(form, False) is form.Icon.ToBitmap.return_value
