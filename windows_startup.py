"""Transient WinForms content while the first WebView2 page loads."""
from pathlib import Path

_STARTUP_GIF = Path(__file__).with_name("static") / "startup.gif"


def _motion_enabled() -> bool:
    """Respect Windows' Animation effects preference. Default to still on failure."""
    import ctypes

    win = getattr(ctypes, "windll", None)
    if win is None:
        return False
    enabled = ctypes.c_int()
    try:
        # SPI_GETCLIENTAREAANIMATION returns a Win32 BOOL through pvParam.
        query = win.user32.SystemParametersInfoW
        return bool(query(0x1042, 0, ctypes.byref(enabled), 0) and enabled.value)
    except (AttributeError, OSError):
        return False


def _startup_image(form, high_contrast):
    if not high_contrast and _motion_enabled():
        from System.Drawing import Image

        try:
            return Image.FromFile(str(_STARTUP_GIF))
        except Exception:
            # GDI+ raises different managed exceptions for missing or corrupt images.
            pass
    return form.Icon.ToBitmap()


def show_startup(form) -> None:
    # pywebview has loaded the .NET assemblies and calls before_show on the UI thread.
    import System.Windows.Forms as forms
    from System.Drawing import Color, Size, SystemColors
    from System.Globalization import CultureInfo

    panel = forms.TableLayoutPanel()
    panel.Dock = forms.DockStyle.Fill
    panel.BackColor = SystemColors.Window
    panel.ForeColor = SystemColors.WindowText
    high_contrast = forms.SystemInformation.HighContrast
    if not high_contrast and form.is_dark_theme():
        panel.BackColor = Color.FromArgb(22, 24, 28)
        panel.ForeColor = Color.FromArgb(210, 216, 225)
    panel.ColumnCount = 1
    panel.RowCount = 2
    for _ in range(2):
        panel.RowStyles.Add(forms.RowStyle(forms.SizeType.Percent, 50.0))

    icon = forms.PictureBox()
    # PictureBox natively animates GIFs. One logical inch is 96 px at 100% scale.
    bitmap = _startup_image(form, high_contrast)
    icon.Image = bitmap
    side = getattr(form, "DeviceDpi", 96)
    icon.Size = Size(side, side)
    icon.SizeMode = forms.PictureBoxSizeMode.Zoom
    icon.Anchor = forms.AnchorStyles.Bottom
    panel.Controls.Add(icon, 0, 0)
    message = forms.Label()
    message.AutoSize = True
    message.Anchor = forms.AnchorStyles.Top
    message.Margin = forms.Padding(0, 8, 0, 0)
    english = CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "en"
    message.Text = "Loading eRechnung …" if english else "eRechnung wird geladen …"
    panel.Controls.Add(message, 0, 1)

    # Both events run on the UI thread. Also reveal error pages on failed loads.
    browser = form.webview

    def dismiss(_sender, _args):
        panel.Dispose()

    def release(sender, _args):
        # Also runs if the user closes the window before WebView2 has started.
        # The PictureBox has stopped animation but does not own its Image.
        bitmap.Dispose()
        sender.Disposed -= release
        browser.NavigationCompleted -= dismiss
        browser.CoreWebView2InitializationCompleted -= initialized

    def initialized(sender, args):
        if not args.IsSuccess:
            dismiss(sender, args)

    panel.Disposed += release
    browser.CoreWebView2InitializationCompleted += initialized
    browser.NavigationCompleted += dismiss
    form.Controls.Add(panel)
    panel.BringToFront()
