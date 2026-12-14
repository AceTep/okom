"""Transparent always-on-top windows that must never take focus (gaze dot, typing hint)."""

from __future__ import annotations

from collections.abc import Mapping


def qt_platform(platform: str, env: Mapping[str, str]) -> str | None:
    """Qt platform plugin to force for such a window, None to leave Qt's choice.

    On Linux always X11 (XWayland under Wayland): there an override-redirect
    window stays on top and out of the window manager's lists. A Wayland window
    can be none of that and could become the focus target, so without X11
    this raises RuntimeError instead of starting. Windows and macOS: Qt's own.
    """
    if not platform.startswith("linux"):
        return None
    if env.get("DISPLAY"):
        return "xcb"  # also when QT_QPA_PLATFORM=wayland is set: that would be the trap
    raise RuntimeError(
        "this overlay needs X11 (XWayland under Wayland) and DISPLAY is not set; "
        "without it, it would be an ordinary window that app/ could focus"
    )
