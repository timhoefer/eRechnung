"""Startup checks independent of native GUI availability and machine speed."""
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_desktop_form_does_not_load_export_or_image_libraries():
    # Other tests import PDF/XML tools during collection. Test a new process just
    # like the desktop launcher, with no issuer data or logo.
    result = subprocess.run([sys.executable, "-c", """
import sys
import desktop

desktop.app.config["DESKTOP"] = True
desktop._warm_form_templates()
response = desktop.app.test_client().get("/")
assert response.status_code == 200 and b'id="invoice-form"' in response.data
loaded = {"drafthorse.models.document", "lxml.etree", "PIL.Image"}.intersection(sys.modules)
assert not loaded, loaded
"""], cwd=Path(__file__).resolve().parents[1], env={**os.environ, "ERECHNUNG_TEST_MODE": "1"},
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_gallop_asset_loops_and_fits_the_retina_icon():
    from PIL import Image

    with Image.open(Path(__file__).resolve().parents[1] / "static" / "startup.gif") as image:
        assert image.size == (192, 192)
        assert image.info["loop"] == 0
        assert image.n_frames > 1
        first = image.convert("RGBA").tobytes()
        duration = 0
        for i in range(image.n_frames):
            image.seek(i)
            image.load()
            duration += image.info["duration"]
            if i == image.n_frames // 2:
                assert image.convert("RGBA").tobytes() != first
        assert duration == 800


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires macOS")
@pytest.mark.parametrize("mode", ["animate", "reduced", "missing", "corrupt"])
def test_macos_startup_uses_initial_view_and_stays_centered(monkeypatch, tmp_path, mode):
    kit = pytest.importorskip("AppKit")
    import macos_startup
    from desktop import _show_startup

    kit.NSApplication.sharedApplication()
    monkeypatch.setattr(macos_startup, "_motion_enabled", lambda: mode != "reduced")
    if mode in {"missing", "corrupt"}:
        asset = tmp_path / "startup.gif"
        if mode == "corrupt":
            asset.write_bytes(b"broken")
        monkeypatch.setattr(macos_startup, "_STARTUP_GIF", asset)
    view = kit.NSView.alloc().initWithFrame_(((0, 0), (1280, 872)))
    host = SimpleNamespace(contentView=lambda: view, setBackgroundColor_=lambda color: None)
    _show_startup(SimpleNamespace(native=host))
    group, = view.subviews()
    icon, label = group.subviews()
    assert icon.image() is not None and icon.image().isValid()
    assert icon.animates() == (mode == "animate")
    if mode == "animate":
        rep = icon.image().representations()[0]
        assert rep.valueForProperty_(kit.NSImageFrameCount) > 1
    assert icon.frame().size.width == icon.frame().size.height == 96
    assert "eRechnung" in label.stringValue()
    assert not label.isEditable()
    for width, height in ((1280, 872), (960, 612)):
        view.setFrameSize_((width, height))
        assert kit.NSMidY(group.frame()) == pytest.approx(height / 2, abs=1)
        for item in (icon, label):
            x = kit.NSMinX(group.frame()) + kit.NSMidX(item.frame())
            assert x == pytest.approx(width / 2, abs=1)
        assert kit.NSMinY(icon.frame()) - kit.NSMaxY(label.frame()) == 10


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires macOS")
def test_macos_replacing_startup_view_stops_animation(monkeypatch):
    kit = pytest.importorskip("AppKit")
    import macos_startup

    kit.NSApplication.sharedApplication()
    monkeypatch.setattr(macos_startup, "_motion_enabled", lambda: True)
    window = kit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (960, 612)), kit.NSWindowStyleMaskBorderless, kit.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    try:
        macos_startup.show_startup(window)
        icon = window.contentView().subviews()[0].subviews()[0]
        assert icon.animates()
        window.setContentView_(kit.NSView.alloc().initWithFrame_(window.contentView().bounds()))
        assert icon.window() is None
        assert not icon.animates()
    finally:
        window.close()
