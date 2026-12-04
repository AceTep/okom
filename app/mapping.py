"""Map a screen or a gaze point to the window that should get focus."""

from __future__ import annotations

import math

from app.backends.base import Screen, Window


def screen_of_active(screens: list[Screen], windows: list[Window]) -> int | None:
    """Index of the screen the active window is on, or None."""
    active = next((w for w in windows if w.active), None)
    if active is None:
        return None
    return next((s.index for s in screens if s.name == active.screen), None)


def focus_candidates(
    screens: list[Screen], windows: list[Window], screen_index: int
) -> list[Window]:
    """Windows on the given screen, topmost first; empty if nothing should change.

    Empty also when the active window is already on that screen, so a manual
    Alt+Tab within one screen is never undone. The caller tries them in order,
    so a window that refuses activation (e.g. a dialog that is closing) is
    skipped instead of leaving focus where it was.
    """
    screen = next((s for s in screens if s.index == screen_index), None)
    if screen is None:
        return []
    on_screen = [w for w in windows if w.screen == screen.name]
    if any(w.active for w in on_screen):
        return []
    return sorted(on_screen, key=lambda w: w.stack, reverse=True)


def focus_target(screens: list[Screen], windows: list[Window], screen_index: int) -> Window | None:
    """Topmost window on the given screen, or None if nothing should change."""
    candidates = focus_candidates(screens, windows, screen_index)
    return candidates[0] if candidates else None


def screen_target(screens: list[Screen], windows: list[Window], screen_index: int) -> Window | None:
    """Screen mode's target for the typing trigger: the active window if it is on that screen
    (a manual Alt+Tab there is kept), else the topmost one; None if the screen has none."""
    screen = next((s for s in screens if s.index == screen_index), None)
    if screen is None:
        return None
    on_screen = [w for w in windows if w.screen == screen.name]
    active = next((w for w in on_screen if w.active), None)
    return active or max(on_screen, key=lambda w: w.stack, default=None)


def gaze_pixel(screen: Screen, x: float, y: float) -> tuple[float, float]:
    """Global logical pixel of a point given as 0..1 within the screen.

    1.0 is the far edge, which belongs to the screen: it maps to its last pixel,
    not to the first pixel past it (gaze.main clips looks beyond the edge to 1.0)."""
    r = screen.rect
    return min(r.x + x * r.w, r.x + r.w - 1), min(r.y + y * r.h, r.y + r.h - 1)


def topmost_at(windows: list[Window], px: float, py: float) -> Window | None:
    """The window the user sees at this pixel: the highest one containing it."""
    hits = [w for w in windows if w.rect.contains(px, py)]
    return max(hits, key=lambda w: w.stack, default=None)


def window_under_gaze(
    screens: list[Screen],
    windows: list[Window],
    screen_index: int,
    x: float,
    y: float,
    dead_zone_px: float,
) -> Window | None:
    """The window under the gaze point, or None when there is no clear answer.

    None when no window is there (empty desktop) or when the point is within
    dead_zone_px of a border between two things: the same point moved by up to
    dead_zone_px would land somewhere else. Probed in 8 directions (corners on a
    diagonal too) at half and full distance (a window narrower than the dead
    zone is not skipped over). Gaze is only accurate to a few hundred pixels, so
    near a border the answer is a coin toss; skipping it keeps focus from
    flickering between neighbours. Probes that leave the screen are ignored:
    nothing there could be confused with it.
    """
    screen = next((s for s in screens if s.index == screen_index), None)
    if screen is None:
        return None
    on_screen = [w for w in windows if w.screen == screen.name]
    px, py = gaze_pixel(screen, x, y)
    hit = topmost_at(on_screen, px, py)
    if hit is None:
        return None
    for qx, qy in _probes(px, py, dead_zone_px):
        if screen.rect.contains(qx, qy) and topmost_at(on_screen, qx, qy) != hit:
            return None
    return hit


_DIRECTIONS = [(math.cos(a), math.sin(a)) for a in (i * math.pi / 4 for i in range(8))]


def _probes(px: float, py: float, d: float) -> list[tuple[float, float]]:
    return [(px + r * dx, py + r * dy) for r in (d / 2, d) for dx, dy in _DIRECTIONS]
