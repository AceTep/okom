"""The user study task's logic: trials, timings and what counts as a focus error."""

import csv

import pytest

from eval.task import TaskSession, Trial, make_trials, parse_args, save


def test_trials_mostly_alternate_and_never_repeat_a_word() -> None:
    trials = make_trials(n=40, practice=3, seed=1)
    assert len(trials) == 43 and [t.practice for t in trials[:4]] == [True, True, True, False]
    for a, b in zip(trials, trials[1:], strict=False):
        assert b.word != a.word
        assert (b.target == a.target) == b.stay
    assert 4 <= sum(t.stay for t in trials) <= 20  # about a quarter stay in the same window
    assert make_trials(5, 1, seed=7) == make_trials(5, 1, seed=7)  # a seed repeats the order


def session_with(*trials: Trial) -> TaskSession:
    return TaskSession(list(trials))


def test_timings_and_errors_of_a_switch_trial() -> None:
    s = session_with(Trial(1, "right", "most", stay=False, practice=False))
    s.on_focus(9.0, "left")
    s.next_trial(10.0)
    s.on_char(10.3, "left", "m")  # still in the old window: a focus error
    s.on_focus(10.5, "right")
    assert not s.on_char(10.8, "right", "x")  # a typo...
    s.on_backspace("right")  # ...deleted
    for i, c in enumerate("mos"):
        assert not s.on_char(11.0 + i / 10, "right", c)
    assert s.on_char(11.4, "right", "t")  # done
    assert not s.on_char(11.5, "right", "q")  # after the word: ignored, no crash
    r = s.results[0]
    assert r.focus_s == pytest.approx(0.5) and r.first_char_s == pytest.approx(1.0)
    assert r.done_s == pytest.approx(1.4)
    assert (r.wrong_window_chars, r.typos, r.unwanted_switches) == (1, 1, 0)


def test_leaving_the_target_during_a_trial_is_unwanted() -> None:
    s = session_with(
        Trial(1, "left", "sat", stay=False, practice=False),
        Trial(2, "left", "kava", stay=True, practice=False),
    )
    s.on_focus(0.0, "left")
    s.next_trial(1.0)
    for c in "sat":
        s.on_char(1.5, "left", c)
    s.next_trial(2.0)  # a stay trial: focus is already there
    s.on_focus(2.3, "right")  # gaze wandered and took the focus along
    s.on_focus(2.6, "left")
    r = s.results[1]
    assert r.focus_s == 0.0 and r.unwanted_switches == 1


def test_summary_counts_measured_trials_only(tmp_path) -> None:
    s = session_with(
        Trial(1, "left", "sat", stay=False, practice=True),
        Trial(2, "right", "sir", stay=False, practice=False),
    )
    s.on_focus(0.0, "left")
    s.next_trial(0.0)
    s.on_focus(0.1, "right")  # unwanted, but in a practice trial
    s.on_focus(0.2, "left")
    for c in "sat":
        s.on_char(0.5, "left", c)
    s.next_trial(60.0)
    s.on_focus(60.5, "right")
    for c in "sir":
        s.on_char(61.0, "right", c)
    assert s.next_trial(120.0) is None and s.finished
    summary = s.summary()
    assert summary["trials"] == 1 and summary["minutes"] == 1.0
    assert summary["unwanted_per_min"] == 0.0

    path = save(s, "P01", "dwell", out_dir=tmp_path)
    assert path.name.startswith("P01_dwell_")
    with path.open() as f:
        rows = list(csv.DictReader(f))
    assert [r["practice"] for r in rows] == ["True", "False"]
    assert "word" in rows[0] and all("typed" not in k for k in rows[0])  # no typed text kept


def test_participant_must_be_a_code() -> None:
    assert parse_args(["--participant", "P01", "--condition", "mouse"]).trials == 20
    with pytest.raises(SystemExit):
        parse_args(["--participant", "Ana Horvat", "--condition", "mouse"])


def test_only_letters_count() -> None:
    s = session_with(Trial(1, "left", "sat", stay=False, practice=False))
    s.on_focus(0.0, "left")
    s.next_trial(0.0)
    s.on_char(0.1, "left", "x")  # one typo...
    for key in ("\x08", "\r", "\t", "", " ", "\x1b"):  # ...then Backspace, Enter, Tab, arrows...
        s.on_char(0.2, "left", key)
    assert s.results[0].typos == 1


def test_a_wrong_letter_stays_red_until_deleted() -> None:
    s = session_with(Trial(1, "left", "kljuc", stay=False, practice=False))
    s.on_focus(0.0, "left")
    s.next_trial(0.0)
    for c in "klj":
        s.on_char(0.5, "left", c)
    s.on_char(0.6, "left", "a")  # wrong: shown red
    assert (s.typed, s.wrong) == (3, "a")
    s.on_char(0.7, "left", "u")  # right letter, but the red one is still there
    assert (s.typed, s.wrong) == (3, "au") and s.results[0].typos == 2
    s.on_backspace("left")
    s.on_backspace("left")
    assert (s.typed, s.wrong) == (3, "")
    s.on_backspace("right")  # Backspace in the other window changes nothing here
    s.on_backspace("left")  # no red letter: deletes a green one
    assert s.typed == 2
    for c in "juc":
        done = s.on_char(1.0, "left", c)
    assert done and s.results[0].first_char_s == 0.5  # the first correct letter, not a retype


def test_peek_next_sees_the_end_of_practice() -> None:
    s = session_with(
        Trial(1, "left", "sat", stay=False, practice=True),
        Trial(2, "right", "sir", stay=False, practice=False),
    )
    assert s.peek_next().practice
    s.next_trial(0.0)
    assert not s.peek_next().practice
    s.next_trial(1.0)
    assert s.peek_next() is None


def test_focus_moved_in_the_pause_counts_for_no_trial() -> None:
    s = session_with(
        Trial(1, "right", "sat", stay=False, practice=True),
        Trial(2, "left", "sir", stay=False, practice=False),
    )
    s.on_focus(0.0, "right")
    s.next_trial(0.0)
    for c in "sat":
        s.on_char(0.5, "right", c)
    s.on_focus(1.0, "left")  # clicked during the "practice done" pause
    assert s.results[0].unwanted_switches == 0
    s.next_trial(5.0)
    r = s.results[1]
    assert r.focus_s == 0.0 and r.prefocused  # not a real 0 s switch
