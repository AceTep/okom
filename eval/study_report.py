"""Summary of the user study: one row per participant and condition, then per condition.

    python -m eval.study_report                # every result in data/study/
    python -m eval.study_report FILE [FILE..]  # chosen results

Reads the CSV files eval.task writes. Practice trials are left out, and so are
unfinished ones (stopped early). Focus time skips trials where focus needed no
switch: stay trials, and "prefocused" ones (moved during the pause), whose
0 s would flatter the method. Medians, not means: one distracted trial must not
move the result.

    focus s       median time from the word appearing until the target window had focus
    word s        median time until the word was complete
    wrong/trial   letters that went to the other window, per trial (focus errors)
    unwanted/min  focus moving to the wrong window during a trial, per minute of trials
"""

from __future__ import annotations

import argparse
import csv
import logging
import statistics
from dataclasses import dataclass
from pathlib import Path

from eval.task import CONDITIONS, STUDY_DIR

log = logging.getLogger("eval.study_report")


@dataclass(frozen=True, slots=True)
class Row:
    participant: str
    condition: str
    trials: int
    focus_s: float | None
    word_s: float | None
    wrong_per_trial: float
    unwanted_per_min: float


def _true(value: str) -> bool:
    return value == "True"


def summarise(participant: str, condition: str, rows: list[dict]) -> Row | None:
    """One file's (or several files') trials of one participant and condition."""
    measured = [r for r in rows if not _true(r["practice"]) and r["done_s"]]
    if not measured:
        return None
    switches = [
        float(r["focus_s"])
        for r in measured
        if r["focus_s"] and not _true(r["stay"]) and not _true(r.get("prefocused", "False"))
    ]
    minutes = sum(float(r["done_s"]) for r in measured) / 60
    unwanted = sum(int(r["unwanted_switches"]) for r in measured)
    return Row(
        participant=participant,
        condition=condition,
        trials=len(measured),
        focus_s=statistics.median(switches) if switches else None,
        word_s=statistics.median(float(r["done_s"]) for r in measured),
        wrong_per_trial=sum(int(r["wrong_window_chars"]) for r in measured) / len(measured),
        unwanted_per_min=unwanted / minutes if minutes else 0.0,
    )


def read(paths: list[Path]) -> list[Row]:
    """Rows per participant and condition; several files of the same pair are pooled."""
    pooled: dict[tuple[str, str], list[dict]] = {}
    for path in paths:
        participant, condition = path.stem.split("_")[:2]
        if condition not in CONDITIONS:
            log.warning("%s: unknown condition %r, skipped", path.name, condition)
            continue
        with path.open(newline="") as f:
            pooled.setdefault((participant, condition), []).extend(csv.DictReader(f))
    rows = [summarise(p, c, trials) for (p, c), trials in sorted(pooled.items())]
    return [r for r in rows if r is not None]


def _fmt(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def table(rows: list[Row]) -> list[str]:
    head = f"{'participant':12s} {'condition':9s} {'trials':>6s} {'focus s':>8s} {'word s':>7s}"
    head += f" {'wrong/trial':>11s} {'unwanted/min':>12s}"
    lines = [head]
    for r in rows:
        lines.append(
            f"{r.participant:12s} {r.condition:9s} {r.trials:6d} {_fmt(r.focus_s):>8s}"
            f" {_fmt(r.word_s):>7s} {_fmt(r.wrong_per_trial):>11s} {_fmt(r.unwanted_per_min):>12s}"
        )
    return lines


def per_condition(rows: list[Row]) -> list[str]:
    """Median over participants, so each person counts once whatever their trial count."""
    head = f"{'condition':9s} {'people':>6s} {'focus s':>8s} {'word s':>7s}"
    lines = [head + f" {'wrong/trial':>11s} {'unwanted/min':>12s}"]
    for condition in CONDITIONS:
        mine = [r for r in rows if r.condition == condition]
        if not mine:
            continue

        def median(values: list[float | None]) -> float | None:
            known = [v for v in values if v is not None]
            return statistics.median(known) if known else None

        lines.append(
            f"{condition:9s} {len(mine):6d} {_fmt(median([r.focus_s for r in mine])):>8s}"
            f" {_fmt(median([r.word_s for r in mine])):>7s}"
            f" {_fmt(median([r.wrong_per_trial for r in mine])):>11s}"
            f" {_fmt(median([r.unwanted_per_min for r in mine])):>12s}"
        )
    return lines


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args()
    paths = args.files or sorted(STUDY_DIR.glob("*.csv"))
    if not paths:
        raise SystemExit(f"no results in {STUDY_DIR}: run python -m eval.task first")
    rows = read(paths)
    log.info("=== per participant and condition")
    for line in table(rows):
        log.info(line)
    log.info("=== per condition (median over participants)")
    for line in per_condition(rows):
        log.info(line)


if __name__ == "__main__":
    main()
