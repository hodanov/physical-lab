import io
import signal
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import co2_signal
from co2_signal import Color, Led, Reading, current_color, fetch_reading, main, run

_METRICS = """# HELP air_co2_ppm CO2 concentration from the SCD40.
# TYPE air_co2_ppm gauge
air_co2_ppm 812
# HELP air_temperature_celsius Room temperature from the SCD40.
# TYPE air_temperature_celsius gauge
air_temperature_celsius 19.5
# HELP air_last_reading_timestamp_seconds Unix time of the latest reading.
# TYPE air_last_reading_timestamp_seconds gauge
air_last_reading_timestamp_seconds 1.798530300123e+09
"""

_URL = "http://127.0.0.1:9101/metrics"


class _FakeResponse(io.BytesIO):
    def __enter__(self) -> "_FakeResponse":
        return self


def _serve(monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    def fake_urlopen(url: str, timeout: float) -> _FakeResponse:
        assert url == _URL
        assert timeout > 0
        return _FakeResponse(body.encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


def _fail(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(*_: object, **__: object) -> _FakeResponse:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


def _export(chip: Path, channel: int) -> None:
    channel_dir = chip / f"pwm{channel}"
    channel_dir.mkdir()
    for name, value in (("period", "0"), ("duty_cycle", "0"), ("enable", "0")):
        (channel_dir / name).write_text(value)


@pytest.fixture
def chip(tmp_path: Path) -> Path:
    (tmp_path / "export").write_text("")
    _export(tmp_path, 0)
    _export(tmp_path, 1)
    return tmp_path


def _duty(chip: Path, channel: int) -> int:
    return int((chip / f"pwm{channel}" / "duty_cycle").read_text())


@pytest.mark.parametrize(
    ("co2_ppm", "red", "green"),
    [
        (420, 0.0, 1.0),
        (600, 0.0, 1.0),
        (700, 0.5, 1.0),
        (800, 1.0, 1.0),
        (900, 1.0, 0.5),
        (1000, 1.0, 0.0),
        (2500, 1.0, 0.0),
    ],
)
def test_colour_moves_from_green_through_yellow_to_red(
    co2_ppm: float, red: float, green: float
) -> None:
    color = Color.for_co2(co2_ppm)

    assert (color.red, color.green) == pytest.approx((red, green))


def test_colour_level_out_of_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="green level out of range"):
        Color(0.0, 1.5)


def test_parse_reads_co2_and_reading_time() -> None:
    assert Reading.parse(_METRICS) == Reading(812.0, 1798530300.123)


def test_parse_without_co2_is_rejected() -> None:
    with pytest.raises(ValueError, match="air_co2_ppm"):
        Reading.parse("air_last_reading_timestamp_seconds 1\n")


def test_reading_older_than_two_minutes_is_stale() -> None:
    reading = Reading(500.0, 1000.0)

    assert reading.is_fresh(1120.0)
    assert not reading.is_fresh(1121.0)


def test_fetch_reading_parses_the_response(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, _METRICS)

    assert fetch_reading(_URL).co2_ppm == 812.0


def test_fresh_reading_picks_its_colour(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, _METRICS)
    monkeypatch.setattr(time, "time", lambda: 1798530305.0)

    assert current_color(_URL) == Color.for_co2(812.0)


def test_stale_reading_has_no_colour(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, _METRICS)
    monkeypatch.setattr(time, "time", lambda: 1798530500.0)

    assert current_color(_URL) is None


def test_unreachable_airmon_has_no_colour(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fail(monkeypatch)

    assert current_color(_URL) is None
    assert "connection refused" in capsys.readouterr().err


def test_empty_metrics_have_no_colour(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, "")

    assert current_color(_URL) is None


def test_show_sets_period_duty_and_enable(chip: Path) -> None:
    Led(chip).show(Color(1.0, 0.5))

    for channel in (0, 1):
        assert (chip / f"pwm{channel}" / "period").read_text() == "1000000"
        assert (chip / f"pwm{channel}" / "enable").read_text() == "1"
    assert _duty(chip, 0) == 1_000_000
    assert _duty(chip, 1) == round(1_000_000 * 0.5**2.2)


def test_gains_scale_each_part(chip: Path) -> None:
    Led(chip, red_gain=0.5, green_gain=2.0).show(Color(1.0, 1.0))

    assert _duty(chip, 0) == round(1_000_000 * 0.5**2.2)
    assert _duty(chip, 1) == 1_000_000


def test_show_exports_a_channel_that_is_not_exported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "export").write_text("")
    exported: list[str] = []
    write_text = Path.write_text

    def kernel_write(path: Path, text: str) -> int:
        if path == tmp_path / "export":
            exported.append(text)
            _export(tmp_path, int(text))
            return len(text)
        return write_text(path, text)

    monkeypatch.setattr(Path, "write_text", kernel_write)

    Led(tmp_path).show(Color(0.0, 1.0))

    assert exported == ["0", "1"]
    assert _duty(tmp_path, 0) == 0
    assert _duty(tmp_path, 1) == 1_000_000


def test_turn_off_sets_both_duties_to_zero(chip: Path) -> None:
    led = Led(chip)
    led.show(Color(1.0, 1.0))

    led.turn_off()

    assert _duty(chip, 0) == _duty(chip, 1) == 0


def test_run_blinks_yellow_without_a_reading_and_turns_off_when_stopped(
    monkeypatch: pytest.MonkeyPatch, chip: Path
) -> None:
    stop = threading.Event()
    shown: list[Color] = []
    colors = iter([None, None, Color.for_co2(1000.0)])

    def fake_current_color(_url: str) -> Color | None:
        return next(colors)

    def recording_wait(_self: threading.Event, _timeout: float) -> bool:
        shown.append(Color(_duty(chip, 0) / 1_000_000, _duty(chip, 1) / 1_000_000))
        if len(shown) == 3:
            stop.set()
        return stop.is_set()

    monkeypatch.setattr(co2_signal, "current_color", fake_current_color)
    monkeypatch.setattr(threading.Event, "wait", recording_wait)

    run(_URL, Led(chip), 0.0, stop)

    assert shown == [Color(1.0, 1.0), Color(0.0, 0.0), Color(1.0, 0.0)]
    assert _duty(chip, 0) == _duty(chip, 1) == 0


def test_main_reports_a_missing_pwm_chip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fail(monkeypatch)
    monkeypatch.setattr(signal, "signal", lambda *_: None)

    assert main(["--pwm-chip", str(tmp_path / "pwmchip0"), "--interval-s", "0"]) == 1
    assert "cannot drive the LED" in capsys.readouterr().err
