"""Native macOS window startup and termination hooks for pywebview."""
import sys
from collections.abc import Callable
from pathlib import Path

import AppKit as kit
from objc import super

_STARTUP_GIF = Path(__file__).with_name("static") / "startup.gif"


class ERechnungStartupIcon(kit.NSImageView):
    def viewWillMoveToWindow_(self, window):
        # AppKit can keep a GIF ticking after WKWebView replaces the content.
        if window is None:
            self.setAnimates_(False)
        super().viewWillMoveToWindow_(window)


def _motion_enabled() -> bool:
    return not kit.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion()


def show_startup(window) -> None:
    from Foundation import NSLocale

    # pywebview replaces this content view with WKWebView on the first completed
    # navigation. Nothing is placed over the form or retained on later page loads.
    content = window.contentView()
    window.setBackgroundColor_(kit.NSColor.windowBackgroundColor())
    image = None
    if _motion_enabled():
        image = kit.NSImage.alloc().initWithContentsOfFile_(str(_STARTUP_GIF))
    animate = image is not None and image.isValid()
    if not animate:
        if getattr(sys, "frozen", False):
            image = kit.NSApplication.sharedApplication().applicationIconImage()
        else:
            path = Path(__file__).with_name("assets") / "icon.icns"
            image = kit.NSImage.alloc().initWithContentsOfFile_(str(path))
    languages = NSLocale.preferredLanguages()
    english = languages and languages[0].startswith("en")
    text = "Loading eRechnung …" if english else "eRechnung wird geladen …"
    label = kit.NSTextField.labelWithString_(text)
    label.setFont_(kit.NSFont.systemFontOfSize_(14))
    label.setTextColor_(kit.NSColor.secondaryLabelColor())
    label.sizeToFit()

    # Resize the margins of the group, not the gap between image and text.
    size = content.bounds().size
    side, gap = 96, 10
    width = max(side, label.frame().size.width)
    height = side + gap + label.frame().size.height
    group = kit.NSView.alloc().initWithFrame_(kit.NSMakeRect(
        round((size.width - width) / 2), round((size.height - height) / 2), width, height))
    group.setAutoresizingMask_(kit.NSViewMinXMargin | kit.NSViewMaxXMargin
                               | kit.NSViewMinYMargin | kit.NSViewMaxYMargin)
    icon = ERechnungStartupIcon.alloc().initWithFrame_(kit.NSMakeRect(
        round((width - side) / 2), height - side, side, side))
    icon.setImageScaling_(kit.NSImageScaleProportionallyUpOrDown)
    icon.setImage_(image)
    icon.setAccessibilityElement_(False)
    group.addSubview_(icon)
    group.addSubview_(label)
    content.addSubview_(group)
    icon.setAnimates_(animate)


def observe_quit(shutdown: Callable[[], None]) -> Callable[[], None]:
    """Finish pending work when macOS has accepted a quit request."""
    from Foundation import NSNotificationCenter

    center = NSNotificationCenter.defaultCenter()
    # A nil queue invokes the observer before terminate: exits the process.
    observer = center.addObserverForName_object_queue_usingBlock_(
        kit.NSApplicationWillTerminateNotification, kit.NSApplication.sharedApplication(),
        None, lambda _notification: shutdown(),
    )
    return lambda: center.removeObserver_(observer)
