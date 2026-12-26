import io
import signal
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import co2_signal
from co2_signal import (
    Color,
    Gains,
    Led,
    PwmOutput,
    Reading,
    current_color,
    fetch_reading,
    find_outputs,
    main,
    period_ns,
    run,
)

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


_PERIOD_NS = 320_000  # 3125 Hz


def _export(chip: Path, channel: int) -> None:
    channel_dir = chip / f"pwm{channel}"
    channel_dir.mkdir()
    for name, value in (("period", "0"), ("duty_cycle", "0"), ("enable", "0")):
        (channel_dir / name).write_text(value)


def _chip(root: Path, name: str, channels: int) -> Path:
    chip = root / name
    chip.mkdir()
    (chip / "npwm").write_text(f"{channels}\n")
    (chip / "export").write_text("")
    for channel in range(channels):
        _export(chip, channel)
    return chip


@pytest.fixture
def pwm_root(tmp_path: Path) -> Path:
    _chip(tmp_path, "pwmchip0", 2)
    _chip(tmp_path, "pwmchip1", 1)
    return tmp_path


@pytest.fixture
def led(pwm_root: Path) -> Led:
    return Led(*find_outputs(pwm_root))


def _duties(pwm_root: Path) -> tuple[float, float, float]:
    paths = ("pwmchip0/pwm0", "pwmchip0/pwm1", "pwmchip1/pwm0")
    red, green, blue = (
        int((pwm_root / path / "duty_cycle").read_text()) / _PERIOD_NS for path in paths
    )
    return red, green, blue


@pytest.mark.parametrize(
    ("co2_ppm", "rgb"),
    [
        (380, (0.0, 0.0, 1.0)),
        (420, (0.0, 0.0, 1.0)),
        (460, (0.0, 0.5, 1.0)),
        (500, (0.0, 1.0, 1.0)),
        (550, (0.0, 1.0, 0.5)),
        (600, (0.0, 1.0, 0.0)),
        (700, (0.5, 1.0, 0.0)),
        (800, (1.0, 1.0, 0.0)),
        (900, (1.0, 0.5, 0.0)),
        (1000, (1.0, 0.0, 0.0)),
        (2500, (1.0, 0.0, 0.0)),
    ],
)
def test_colour_moves_from_blue_through_green_and_yellow_to_red(
    co2_ppm: float, rgb: tuple[float, float, float]
) -> None:
    color = Color.for_co2(co2_ppm)

    assert (color.red, color.green, color.blue) == pytest.approx(rgb)


def test_colour_level_out_of_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="blue level out of range"):
        Color(0.0, 1.0, 1.5)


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


def test_find_outputs_puts_blue_on_the_gpio_chip(pwm_root: Path) -> None:
    red, green, blue = find_outputs(pwm_root)

    assert (red, green, blue) == (
        PwmOutput(pwm_root / "pwmchip0", 0),
        PwmOutput(pwm_root / "pwmchip0", 1),
        PwmOutput(pwm_root / "pwmchip1", 0),
    )


def test_find_outputs_gives_blue_its_own_frequency(pwm_root: Path) -> None:
    red, green, blue = find_outputs(pwm_root, hz=3125, blue_hz=1250)

    assert (red.period_ns, green.period_ns, blue.period_ns) == (320_000, 320_000, 800_000)


@pytest.mark.parametrize("hz", [0, 99, 20_001])
def test_period_ns_rejects_a_frequency_out_of_range(hz: int) -> None:
    with pytest.raises(ValueError, match="out of range"):
        period_ns(hz)


def test_find_outputs_without_the_gpio_chip_is_rejected(tmp_path: Path) -> None:
    _chip(tmp_path, "pwmchip0", 2)

    with pytest.raises(OSError, match="one 1-channel"):
        find_outputs(tmp_path)


def test_show_sets_period_duty_and_enable(pwm_root: Path, led: Led) -> None:
    led.show(Color(1.0, 0.5, 0.0))

    for path in ("pwmchip0/pwm0", "pwmchip0/pwm1", "pwmchip1/pwm0"):
        assert (pwm_root / path / "period").read_text() == str(_PERIOD_NS)
        assert (pwm_root / path / "enable").read_text() == "1"
    assert _duties(pwm_root) == pytest.approx((1.0, 0.5**2.2, 0.0), abs=1e-6)


def test_gains_scale_each_part(pwm_root: Path) -> None:
    led = Led(*find_outputs(pwm_root), Gains(red=0.5, green=2.0, blue=0.25))

    led.show(Color(1.0, 1.0, 1.0))

    assert _duties(pwm_root) == pytest.approx((0.5**2.2, 1.0, 0.25**2.2), abs=1e-6)


def test_set_duty_exports_a_channel_that_is_not_exported(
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

    PwmOutput(tmp_path, 1).set_duty(1.0)

    assert exported == ["1"]
    assert (tmp_path / "pwm1" / "duty_cycle").read_text() == str(_PERIOD_NS)


def test_turn_off_sets_every_duty_to_zero(pwm_root: Path, led: Led) -> None:
    led.show(Color(1.0, 1.0, 1.0))

    led.turn_off()

    assert _duties(pwm_root) == (0.0, 0.0, 0.0)


def test_run_blinks_yellow_without_a_reading_and_turns_off_when_stopped(
    monkeypatch: pytest.MonkeyPatch, pwm_root: Path, led: Led
) -> None:
    stop = threading.Event()
    shown: list[tuple[float, float, float]] = []
    colors = iter([None, None, Color.for_co2(1000.0)])

    def fake_current_color(_url: str) -> Color | None:
        return next(colors)

    def recording_wait(_self: threading.Event, _timeout: float) -> bool:
        shown.append(_duties(pwm_root))
        if len(shown) == 3:
            stop.set()
        return stop.is_set()

    monkeypatch.setattr(co2_signal, "current_color", fake_current_color)
    monkeypatch.setattr(threading.Event, "wait", recording_wait)

    run(_URL, led, 0.0, stop)

    assert shown == [(1.0, 1.0, 0.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
    assert _duties(pwm_root) == (0.0, 0.0, 0.0)


def test_main_reports_missing_pwm_chips(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fail(monkeypatch)
    monkeypatch.setattr(signal, "signal", lambda *_: None)

    assert main(["--pwm-root", str(tmp_path), "--interval-s", "0"]) == 1
    assert "cannot drive the LED" in capsys.readouterr().err


def test_main_runs_blue_at_the_red_and_green_frequency_unless_told(
    monkeypatch: pytest.MonkeyPatch, pwm_root: Path
) -> None:
    monkeypatch.setattr(signal, "signal", lambda *_: None)
    periods: list[tuple[int, int, int]] = []

    def fake_run(_url: str, led: Led, _interval_s: float, _stop: threading.Event) -> None:
        periods.append((led.red.period_ns, led.green.period_ns, led.blue.period_ns))

    monkeypatch.setattr(co2_signal, "run", fake_run)

    assert main(["--pwm-root", str(pwm_root), "--pwm-hz", "2000"]) == 0
    assert main(["--pwm-root", str(pwm_root), "--blue-pwm-hz", "500"]) == 0
    assert periods == [(500_000, 500_000, 500_000), (320_000, 320_000, 2_000_000)]


def test_main_rejects_a_frequency_out_of_range(
    pwm_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--pwm-root", str(pwm_root), "--blue-pwm-hz", "50"])

    assert exit_info.value.code == 2
    assert "out of range" in capsys.readouterr().err
