"""Launcher logic without Qt: commands and calibration lookup."""

import json
import sys
import time
from pathlib import Path

from okom.commands import (
    any_calibration,
    calibrate_command,
    chosen_calibration,
    describe_age,
    python_module,
    start_commands,
)


def test_commands() -> None:
    cmd = calibrate_command("normal", share_camera=False)
    assert cmd.program == sys.executable
    assert cmd.args == ["-m", "gaze.calibration", "--condition", "normal"]
    app, gaze = start_commands(Path("/data/x_glasses"), share_camera=True)
    assert app.program == sys.executable and app.args == [
        "-m",
        "app.main",
    ]  # app never needs the camera
    assert gaze.program == "pw-v4l2"
    assert gaze.args == [sys.executable, "-m", "gaze.main", "--recording", "/data/x_glasses"]
    assert python_module("x", "m").label == "x"


def write_recording(root, name, started, condition, samples=500, verdict=None) -> None:
    d = root / name
    d.mkdir(parents=True)
    meta = {
        "condition": condition,
        "started": started,
        "samples_with_face": samples,
        "screens": [{"name": "HDMI-A-1"}, {"name": "eDP-1"}],
    }
    if verdict:
        meta["quality"] = {"verdict": verdict, "accuracy": 0.9, "message": verdict}
    (d / "meta.json").write_text(json.dumps(meta))


def test_chosen_calibration_per_condition(tmp_path) -> None:
    write_recording(tmp_path, "20261110-204709_normal", "2026-11-10T20:47:09", "normal")
    write_recording(tmp_path, "20261110-205000_naocale", "2026-11-10T20:50:00", "naocale")
    write_recording(tmp_path, "20261111-090000_normal", "2026-11-11T09:00:00", "normal", 300)
    (tmp_path / "20261112-000000_normal").mkdir()  # broken: no meta.json, skipped
    info = chosen_calibration("normal", tmp_path)
    assert info.path.name == "20261111-090000_normal" and info.samples_with_face == 300
    assert info.screens == ["HDMI-A-1", "eDP-1"]
    assert chosen_calibration("dim", tmp_path) is None
    assert chosen_calibration("normal", tmp_path / "missing") is None


def test_describe_age() -> None:
    now = time.mktime(time.strptime("2026-11-10T21:00:00", "%Y-%m-%dT%H:%M:%S"))
    today = now - 3600
    assert describe_age(today, now) == "today 20:00"
    assert describe_age(now - 2 * 86400, now) == "08.11. 21:00 (2 days ago)"


def test_quality_in_calibration_info(tmp_path) -> None:
    from okom.commands import describe_quality

    write_recording(tmp_path, "20261110-204709_normal", "2026-11-10T20:47:09", "normal")
    info = chosen_calibration("normal", tmp_path)
    assert info.quality is None and info.usable  # old recording: not measured, still usable
    meta_path = info.path / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["quality"] = {"verdict": "unusable", "accuracy": None, "message": "no face"}
    meta_path.write_text(json.dumps(meta))
    assert chosen_calibration("normal", tmp_path) is None  # unusable is never chosen
    assert describe_quality(meta["quality"]) == ("unusable", "#d33")
    assert describe_quality({"verdict": "good", "accuracy": 0.996})[0] == "quality 99.6 %"
    assert describe_quality(None) == ("quality not measured", "")


def test_known_conditions(tmp_path) -> None:
    from okom.commands import PRESET_CONDITIONS, known_conditions

    write_recording(tmp_path, "20261110-205000_naocale", "2026-11-10T20:50:00", "naocale")
    write_recording(tmp_path, "20261110-204709_normal", "2026-11-10T20:47:09", "normal")
    (tmp_path / "20261111-000000_broken").mkdir()  # no meta.json: not offered
    names = known_conditions(tmp_path)
    assert names[: len(PRESET_CONDITIONS)] == list(PRESET_CONDITIONS)
    assert names[len(PRESET_CONDITIONS) :] == ["naocale"]  # recorded, not a duplicate preset
    assert known_conditions(tmp_path / "missing") == list(PRESET_CONDITIONS)


def test_chosen_skips_newer_weak_one(tmp_path) -> None:
    write_recording(
        tmp_path, "20261110-204709_normal", "2026-11-10T20:47:09", "normal", verdict="good"
    )
    write_recording(
        tmp_path, "20261110-215841_normal", "2026-11-10T21:58:41", "normal", verdict="weak"
    )
    info = chosen_calibration("normal", tmp_path)
    assert info.path.name == "20261110-204709_normal" and not info.only_weak
    assert [v for _, v in info.skipped] == ["weak"]


def test_only_unusable(tmp_path) -> None:
    write_recording(
        tmp_path, "20261110-204709_dim", "2026-11-10T20:47:09", "dim", verdict="unusable"
    )
    assert chosen_calibration("dim", tmp_path) is None
    assert any_calibration("dim", tmp_path) and not any_calibration("other", tmp_path)


def test_gaze_dot_command_only_when_asked() -> None:
    from okom.commands import DOT

    assert [c.label for c in start_commands(Path("/d/x"), share_camera=False)] == ["app", "gaze"]
    with_dot = start_commands(Path("/d/x"), share_camera=True, gaze_dot=True)
    assert [c.label for c in with_dot] == ["app", "gaze", DOT]
    assert with_dot[2].args[:2] == ["-m", "gaze.monitor"]  # never through pw-v4l2: no camera


def test_mode_is_passed_to_the_app() -> None:
    app, _ = start_commands(Path("/d/x"), share_camera=False, mode="window")
    assert app.args == ["-m", "app.main", "--mode", "window"]


def test_quick_calibrate_command() -> None:
    cmd = calibrate_command("normal", share_camera=False, quick=True)
    assert cmd.args == ["-m", "gaze.calibration", "--condition", "normal", "--quick"]


def test_quick_only_condition_counts_as_no_calibration(tmp_path) -> None:
    write_recording(tmp_path, "20261110-200000_normal", "2026-11-10T20:00:00", "normal", 150)
    meta_path = tmp_path / "20261110-200000_normal" / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta.update(quick=True, base="20261101-100000_normal")  # its base was deleted
    meta_path.write_text(json.dumps(meta))
    assert any_calibration("normal", tmp_path) is False
    assert chosen_calibration("normal", tmp_path) is None


def test_quick_note_follows_use_quick(tmp_path) -> None:
    base, quick = "20261110-200000_normal", "20261110-210000_normal"
    write_recording(tmp_path, base, "2026-11-10T20:00:00", "normal", verdict="good")
    write_recording(tmp_path, quick, "2026-11-10T21:00:00", "normal", 150, "good")
    meta_path = tmp_path / quick / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta.update(quick=True, base=base)
    meta_path.write_text(json.dumps(meta))
    assert chosen_calibration("normal", tmp_path, use_quick=True).quick_started is not None
    assert chosen_calibration("normal", tmp_path, use_quick=False).quick_started is None


def test_typing_trigger_also_starts_the_preview_frame() -> None:
    from okom.commands import OPTIONAL, PREVIEW

    cmds = start_commands(Path("/d/x"), share_camera=False, mode="window", trigger="typing")
    assert [c.label for c in cmds] == ["app", "gaze", PREVIEW] and PREVIEW in OPTIONAL
    assert cmds[2].args == ["-m", "app.preview"]
    dwell = start_commands(Path("/d/x"), share_camera=False, mode="window", trigger="dwell")
    assert PREVIEW not in [c.label for c in dwell]


def test_study_order_follows_the_protocol() -> None:
    from okom.commands import study_order

    assert study_order("P01") == ["mouse", "dwell", "typing"]
    assert study_order("P03") == ["dwell", "mouse", "typing"]
    assert study_order("P06") == ["typing", "dwell", "mouse"]
    assert study_order("P07") == study_order("P01")  # the six orders repeat


def test_next_condition_skips_what_is_done(tmp_path) -> None:
    from okom.commands import next_condition

    assert next_condition("P03", tmp_path) == "dwell"
    (tmp_path / "P03_dwell_20261210-100000.csv").write_text("")
    (tmp_path / "P13_mouse_20261210-100000.csv").write_text("")  # another participant
    assert next_condition("P03", tmp_path) == "mouse"
    (tmp_path / "P03_mouse_20261210-110000.csv").write_text("")
    (tmp_path / "P03_typing_20261210-120000.csv").write_text("")
    assert next_condition("P03", tmp_path) is None


def test_study_commands_per_condition() -> None:
    import pytest

    from okom.commands import PREVIEW, TASK, study_commands

    mouse = study_commands("P01", "mouse", "side", None)
    assert [c.label for c in mouse] == [TASK]  # OKOM off
    expected = ["--participant", "P01", "--condition", "mouse", "--layout", "side"]
    assert mouse[0].args[-6:] == expected
    dwell = study_commands("P01", "dwell", "screens", Path("/cal/p01"))
    assert [c.label for c in dwell] == ["app", "gaze", TASK]
    assert dwell[0].args[-4:] == ["--mode", "window", "--trigger", "dwell"]
    assert dwell[1].args[-2:] == ["--recording", "/cal/p01"]
    typing = study_commands("P01", "typing", "side", Path("/cal/p01"))
    assert [c.label for c in typing] == ["app", "gaze", PREVIEW, TASK]
    with pytest.raises(ValueError, match="calibration"):
        study_commands("P01", "typing", "side", None)


def test_dot_always_gets_exactly_one_smooth_flag() -> None:
    def monitor_args(**kw):
        cmds = start_commands(Path("/d/x"), share_camera=False, **kw)
        return next((c.args for c in cmds if c.label == "monitor"), None)

    assert monitor_args(gaze_dot=True, smooth_dot=True) == ["-m", "gaze.monitor", "--smooth"]
    assert monitor_args(gaze_dot=True) == ["-m", "gaze.monitor", "--no-smooth"]
    assert monitor_args(gaze_dot=False, smooth_dot=True) is None
