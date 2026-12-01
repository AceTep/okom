"""How often focus would reach the right window, for typical window layouts.

    python -m eval.window_accuracy              # every recording in data/calibration
    python -m eval.window_accuracy DIR [DIR..]  # chosen recordings

Replays the calibration recordings through the real window mode: the gaze
point comes from the point model of gaze.main, predicted leave-one-point-out
(the model never saw the point it is tested on), and goes through
app.mapping.window_under_gaze and the app's dwell. Every screen is split the
same way, e.g. two windows side by side, and each calibration point is
counted for the window it lies in. Points closer than the largest dead zone
to a border between windows are left out, for every dead zone alike, so all
rows of a layout compare the same points: there even a perfect tracker could
not decide.

Per frame: the window under the point is right / wrong / none (dead zone).
Per calibration point (0.6 s of looking): the dwell switched focus to the
right window / a wrong one / did not decide. The screen is taken as known
(screen accuracy is measured by eval.screen_accuracy).

With two or more recordings of the same screens, also "old calibration":
the model of one recording replays another, as when calibrating on one day
and working on the next. Only the configured dead zone (app/config.yaml).
"""

from __future__ import annotations

import argparse
import itertools
import logging
from collections import Counter
from pathlib import Path

import numpy as np

from app.backends.base import Rect, Screen, Window
from app.config import load_config as load_app_config
from app.decision import DwellDecider
from app.mapping import window_under_gaze
from eval.point_accuracy import coverage_problem, layout
from gaze.calibration import list_recordings, load
from gaze.config import load_config
from gaze.models import (
    FEATURE_SETS,
    build_dataset,
    make_point_ridge,
    point_leave_one_point_out,
)

log = logging.getLogger("eval.window_accuracy")

# x, y, w, h as fractions of the screen; the same layout on every screen
LAYOUTS: dict[str, list[tuple[float, float, float, float]]] = {
    "2 side by side": [(0, 0, 0.5, 1), (0.5, 0, 0.5, 1)],
    "2 stacked": [(0, 0, 1, 0.5), (0, 0.5, 1, 0.5)],
    "3 columns": [(0, 0, 1 / 3, 1), (1 / 3, 0, 1 / 3, 1), (2 / 3, 0, 1 / 3, 1)],
    "half + 2 stacked": [(0, 0, 0.5, 1), (0.5, 0, 0.5, 0.5), (0.5, 0.5, 0.5, 0.5)],
    "4 quarters": [(0, 0, 0.5, 0.5), (0.5, 0, 0.5, 0.5), (0, 0.5, 0.5, 0.5), (0.5, 0.5, 0.5, 0.5)],
}
DEAD_ZONES_PX = (0, 50, 100, 150)


def screens_and_windows(rec, rects) -> tuple[list[Screen], list[Window]]:
    screens, windows = [], []
    for i, s in enumerate(rec.meta["screens"]):
        screen = Screen(i, s["name"], Rect(s["x"], s["y"], s["w"], s["h"]))
        screens.append(screen)
        for j, (fx, fy, fw, fh) in enumerate(rects):
            r = Rect(
                round(s["x"] + fx * s["w"]),
                round(s["y"] + fy * s["h"]),
                round(fw * s["w"]),
                round(fh * s["h"]),
            )
            windows.append(Window(f"{i}.{j}", f"{i}.{j}", r, s["name"], j, False))
    return screens, windows


def replay(data, pred, screens, windows, dead_zone: float, decision) -> tuple[Counter, Counter]:
    """Frame and point outcomes ("right" / "wrong" / "none") for one layout."""
    frames: Counter = Counter()
    points: Counter = Counter()
    order = np.argsort(data.t)
    for g in np.unique(data.group):
        idx = order[data.group[order] == g]
        s = int(data.screen[idx[0]])
        tx, ty = data.target[idx[0]]
        truth = window_under_gaze(screens, windows, s, tx, ty, max(DEAD_ZONES_PX))
        if truth is None:
            continue  # the point itself is near a border
        decider = DwellDecider(decision)
        outcome = "none"
        for i in idx:
            px, py = np.clip(pred[i], 0.0, 1.0)
            hit = window_under_gaze(screens, windows, s, px, py, dead_zone)
            frames["none" if hit is None else "right" if hit.id == truth.id else "wrong"] += 1
            chosen = decider.feed(float(data.t[i]), hit.id if hit else None)
            if chosen is not None and outcome == "none":
                outcome = "right" if chosen == truth.id else "wrong"
        points[outcome] += 1
    return frames, points


def trained_on(train, test, names, blink: float, alpha: float):
    """test's dataset and its points as predicted by the model of the train recording."""
    a = build_dataset([train], names, blink)
    b = build_dataset([test], names, blink)
    pred = np.full_like(b.target, np.nan)
    for s in np.unique(b.screen):
        model = make_point_ridge(alpha).fit(a.x[a.screen == s], a.target[a.screen == s])
        pred[b.screen == s] = model.predict(b.x[b.screen == s])
    return b, pred


def percent(c: Counter, key: str) -> float:
    total = sum(c.values())
    return 100.0 * c[key] / total if total else float("nan")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recordings", nargs="*", type=Path)
    args = parser.parse_args()
    paths = args.recordings or list_recordings()
    if not paths:
        raise SystemExit(
            "no recordings, record one with: python -m gaze.calibration --condition normal"
        )
    cfg = load_config()
    decision = load_app_config().decision
    names = FEATURE_SETS[cfg.point.feature_set]
    totals: dict[tuple[str, int], tuple[Counter, Counter]] = {}
    used, recs = [], []
    for path in paths:
        rec = load(path)
        problem = coverage_problem(rec, cfg.features.blink_threshold)
        if problem:
            log.error("%s: cannot evaluate: %s", rec.path.name, problem)
            continue
        used.append(rec.path.name)
        recs.append(rec)
        data = build_dataset([rec], names, cfg.features.blink_threshold)
        pred = point_leave_one_point_out(data, lambda: make_point_ridge(cfg.point.ridge_alpha))
        for name, rects in LAYOUTS.items():
            screens, windows = screens_and_windows(rec, rects)
            for d in DEAD_ZONES_PX:
                frames, points = replay(data, pred, screens, windows, d, decision)
                f_all, p_all = totals.setdefault((name, d), (Counter(), Counter()))
                f_all.update(frames)
                p_all.update(points)
    if not used:
        return
    log.info(
        "%d recording(s), point model ridge [%s], dwell %.1f s",
        len(used),
        cfg.point.feature_set,
        decision.dwell_s,
    )
    log.info(
        "%-18s %9s | %-26s | %-30s",
        "layout",
        "dead zone",
        "frames: right / wrong / none",
        "points: right / wrong / undecided",
    )
    for name in LAYOUTS:
        for d in DEAD_ZONES_PX:
            frames, points = totals[(name, d)]
            log.info(
                "%-18s %6d px | %6.0f %% %6.0f %% %6.0f %% | %7.0f %% %6.0f %% %6.0f %%"
                "   (%d points)",
                name,
                d,
                percent(frames, "right"),
                percent(frames, "wrong"),
                percent(frames, "none"),
                percent(points, "right"),
                percent(points, "wrong"),
                percent(points, "none"),
                sum(points.values()),
            )
    old_calibration(recs, cfg, names, decision)


def old_calibration(recs, cfg, names, decision) -> None:
    dead_zone = load_app_config().target.dead_zone_px
    blink, alpha = cfg.features.blink_threshold, cfg.point.ridge_alpha
    pairs = [(a, b) for a, b in itertools.permutations(recs, 2) if layout(a) == layout(b)]
    if not pairs:
        return
    log.info(
        "=== old calibration: model of one recording on another (%d pairs, dead zone %.0f px)",
        len(pairs),
        dead_zone,
    )
    for name, rects in LAYOUTS.items():
        points: Counter = Counter()
        for a, b in pairs:
            data, pred = trained_on(a, b, names, blink, alpha)
            screens, windows = screens_and_windows(b, rects)
            points.update(replay(data, pred, screens, windows, dead_zone, decision)[1])
        log.info(
            "%-18s points: right %3.0f %%   wrong %3.0f %%   undecided %3.0f %%",
            name,
            percent(points, "right"),
            percent(points, "wrong"),
            percent(points, "none"),
        )


if __name__ == "__main__":
    main()
