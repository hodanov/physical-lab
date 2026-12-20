from pathlib import Path

import pytest

from rpi_vcgencmd import (
    Condition,
    Snapshot,
    ThrottledFlags,
    main,
    parse_core_voltage,
    write_atomically,
)


def test_parse_reads_hex_mask() -> None:
    assert ThrottledFlags.parse("throttled=0x50005\n") == ThrottledFlags(0x50005)


@pytest.mark.parametrize("output", ["", "throttled", "volt=1.2V", "throttled=zz"])
def test_parse_rejects_unexpected_output(output: str) -> None:
    with pytest.raises(ValueError, match=r"throttled|invalid literal"):
        ThrottledFlags.parse(output)


def test_mask_out_of_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="out of range"):
        ThrottledFlags(1 << 32)


def test_under_voltage_and_throttling_bits() -> None:
    flags = ThrottledFlags(0x50005)

    assert flags.active_now(Condition.UNDER_VOLTAGE)
    assert flags.active_now(Condition.THROTTLED)
    assert not flags.active_now(Condition.ARM_FREQUENCY_CAPPED)
    assert flags.occurred_since_boot(Condition.UNDER_VOLTAGE)
    assert flags.occurred_since_boot(Condition.THROTTLED)
    assert not flags.occurred_since_boot(Condition.SOFT_TEMPERATURE_LIMIT)


def test_parse_core_voltage() -> None:
    assert parse_core_voltage("volt=1.2000V\n") == pytest.approx(1.2)


def test_parse_core_voltage_rejects_unexpected_output() -> None:
    with pytest.raises(ValueError, match="measure_volts"):
        parse_core_voltage("temp=48.3'C")


def test_exposition_lists_every_condition_twice() -> None:
    text = Snapshot(ThrottledFlags(0x10000), 1.2, 1700000000.0).to_exposition()

    assert 'rpi_throttled{condition="under_voltage",when="now"} 0' in text
    assert 'rpi_throttled{condition="under_voltage",when="since_boot"} 1' in text
    assert text.count("rpi_throttled{") == len(Condition) * 2
    assert "rpi_throttled_raw 65536\n" in text
    assert "rpi_core_voltage_volts 1.2\n" in text
    assert text.endswith("rpi_vcgencmd_last_success_timestamp_seconds 1700000000.0\n")


def test_write_atomically_leaves_only_the_target(tmp_path: Path) -> None:
    target = tmp_path / "rpi_vcgencmd.prom"
    target.write_text("old\n")

    write_atomically(target, "new\n")

    assert target.read_text() == "new\n"
    assert [path.name for path in tmp_path.iterdir()] == [target.name]
    assert target.stat().st_mode & 0o777 == 0o644


def _fake_vcgencmd(tmp_path: Path, throttled_line: str) -> Path:
    script = tmp_path / "vcgencmd"
    script.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        f"  get_throttled) echo '{throttled_line}' ;;\n"
        "  measure_volts) echo 'volt=1.2000V' ;;\n"
        "esac\n"
    )
    script.chmod(0o755)
    return script


def test_main_writes_metrics_file(tmp_path: Path) -> None:
    vcgencmd = _fake_vcgencmd(tmp_path, "throttled=0x50005")

    exit_code = main(["--output-dir", str(tmp_path), "--vcgencmd", str(vcgencmd)])

    assert exit_code == 0
    text = (tmp_path / "rpi_vcgencmd.prom").read_text()
    assert 'rpi_throttled{condition="under_voltage",when="now"} 1' in text


def test_main_keeps_previous_file_when_vcgencmd_fails(tmp_path: Path) -> None:
    vcgencmd = _fake_vcgencmd(tmp_path, "garbage")
    target = tmp_path / "rpi_vcgencmd.prom"
    target.write_text("previous\n")

    exit_code = main(["--output-dir", str(tmp_path), "--vcgencmd", str(vcgencmd)])

    assert exit_code == 1
    assert target.read_text() == "previous\n"
