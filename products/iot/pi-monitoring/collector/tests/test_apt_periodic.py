import os
from pathlib import Path

import pytest

from apt_periodic import LastSuccesses, Step, main


def _touch(stamp: Path, timestamp_s: float) -> None:
    stamp.touch()
    os.utime(stamp, (timestamp_s, timestamp_s))


def test_exposition_has_one_sample_per_step() -> None:
    text = LastSuccesses({Step.UPDATE: 1700000000.0, Step.UPGRADE: 1700000600.0}).to_exposition()

    assert 'rpi_apt_last_success_timestamp_seconds{step="update"} 1700000000.0\n' in text
    assert text.endswith('rpi_apt_last_success_timestamp_seconds{step="upgrade"} 1700000600.0\n')


def test_main_writes_the_stamp_times(tmp_path: Path) -> None:
    _touch(tmp_path / "update-stamp", 1700000000)
    _touch(tmp_path / "upgrade-stamp", 1700000600)

    exit_code = main(["--output-dir", str(tmp_path), "--stamp-dir", str(tmp_path)])

    assert exit_code == 0
    expected = LastSuccesses({Step.UPDATE: 1700000000.0, Step.UPGRADE: 1700000600.0})
    assert (tmp_path / "apt_periodic.prom").read_text() == expected.to_exposition()


def test_a_step_without_a_stamp_is_left_out(tmp_path: Path) -> None:
    _touch(tmp_path / "update-stamp", 1700000000)
    _touch(tmp_path / "unattended-upgrades-stamp", 1700000600)

    assert LastSuccesses.read(tmp_path).timestamps_s == {Step.UPDATE: 1700000000.0}


def test_main_keeps_the_previous_file_when_the_stamps_are_unreadable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "apt_periodic.prom"
    target.write_text("previous\n")
    not_a_directory = tmp_path / "file"
    not_a_directory.touch()

    exit_code = main(["--output-dir", str(tmp_path), "--stamp-dir", str(not_a_directory)])

    assert exit_code == 1
    assert target.read_text() == "previous\n"
    assert "apt_periodic:" in capsys.readouterr().err
