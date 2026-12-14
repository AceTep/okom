"""The study report: what counts, per participant and per condition."""

import csv

from eval.study_report import per_condition, read, table

FIELDS = [
    "number",
    "practice",
    "target",
    "stay",
    "word",
    "focus_s",
    "first_char_s",
    "done_s",
    "wrong_window_chars",
    "typos",
    "unwanted_switches",
    "prefocused",
]


def write(path, rows) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})


def trial(n, focus, done, stay=False, practice=False, wrong=0, unwanted=0, prefocused=False):
    return {
        "number": n,
        "practice": str(practice),
        "target": "left",
        "stay": str(stay),
        "word": "sat",
        "focus_s": focus,
        "first_char_s": "",
        "done_s": done,
        "wrong_window_chars": wrong,
        "typos": 0,
        "unwanted_switches": unwanted,
        "prefocused": str(prefocused),
    }


def test_report_leaves_out_practice_stay_and_prefocused(tmp_path) -> None:
    write(
        tmp_path / "P01_dwell_20261210-100000.csv",
        [
            trial(1, 5.0, 9.0, practice=True, wrong=9),  # practice: never counts
            trial(2, 0.6, 1.5),
            trial(3, 0.8, 1.7, wrong=2, unwanted=1),
            trial(4, 0.0, 1.2, stay=True),  # no switch needed: not in focus time
            trial(5, 0.0, 1.4, prefocused=True),  # moved in the pause: not in focus time
            trial(6, 1.0, "", wrong=5),  # unfinished (stopped early): left out
        ],
    )
    write(tmp_path / "P02_dwell_20261211-100000.csv", [trial(1, 1.2, 2.0)])
    write(tmp_path / "P01_mouse_20261210-110000.csv", [trial(1, 0.9, 1.9)])
    rows = read(sorted(tmp_path.glob("*.csv")))
    p01 = next(r for r in rows if (r.participant, r.condition) == ("P01", "dwell"))
    assert p01.trials == 4
    assert p01.focus_s == 0.7  # median of 0.6 and 0.8 only
    assert p01.wrong_per_trial == 0.5  # 2 letters over 4 trials
    assert round(p01.unwanted_per_min, 3) == round(1 / ((1.5 + 1.7 + 1.2 + 1.4) / 60), 3)
    assert len(table(rows)) == 1 + 3
    dwell = next(line for line in per_condition(rows) if line.startswith("dwell"))
    assert dwell.split()[1] == "2"  # two people, each counted once


def test_unknown_condition_is_skipped(tmp_path) -> None:
    write(tmp_path / "P01_magic_20261210-100000.csv", [trial(1, 0.5, 1.0)])
    assert read([tmp_path / "P01_magic_20261210-100000.csv"]) == []
