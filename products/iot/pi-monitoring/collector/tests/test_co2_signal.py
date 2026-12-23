import io
import signal
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import co2_signal
from co2_signal import Leds, Light, Reading, fetch_reading, main, next_light, run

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

_LED_NAMES = ("co2-green", "co2-yellow", "co2-red")


class _FakeResponse(io.BytesIO):
    def __enter__(self) -> "_FakeResponse":
        return self


def _serve(monkeypatch: pytest.MonkeyPatch, *bodies: str) -> None:
    pending = list(bodies)

    def fake_urlopen(url: str, timeout: float) -> _FakeResponse:
        assert url.startswith("http://127.0.0.1:")
        assert timeout > 0
        return _FakeResponse(pending.pop(0).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


def _fail(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(*_: object, **__: object) -> _FakeResponse:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


@pytest.fixture
def leds_dir(tmp_path: Path) -> Path:
    for name in _LED_NAMES:
        (tmp_path / name).mkdir()
        (tmp_path / name / "brightness").write_text("0")
        (tmp_path / name / "trigger").write_text("none")
    return tmp_path


def _lit(leds_dir: Path) -> dict[str, str]:
    return {name: (leds_dir / name / "brightness").read_text() for name in _LED_NAMES}


@pytest.mark.parametrize(
    ("co2_ppm", "light"),
    [
        (420, Light.GREEN),
        (799, Light.GREEN),
        (800, Light.YELLOW),
        (999, Light.YELLOW),
        (1000, Light.RED),
        (2500, Light.RED),
    ],
)
def test_thresholds_from_green(co2_ppm: float, light: Light) -> None:
    assert Light.for_co2(co2_ppm, Light.GREEN) is light


@pytest.mark.parametrize(
    ("previous", "co2_ppm", "light"),
    [
        (Light.RED, 960, Light.RED),
        (Light.RED, 949, Light.YELLOW),
        (Light.RED, 740, Light.GREEN),
        (Light.YELLOW, 760, Light.YELLOW),
        (Light.YELLOW, 749, Light.GREEN),
        (Light.YELLOW, 1000, Light.RED),
        (Light.GREEN, 960, Light.YELLOW),
    ],
)
def test_falling_back_waits_50_ppm(previous: Light, co2_ppm: float, light: Light) -> None:
    assert Light.for_co2(co2_ppm, previous) is light


def test_no_reading_blinks_the_yellow_led() -> None:
    assert Light.NO_READING.led_name == Light.YELLOW.led_name == "co2-yellow"


def test_parse_reads_co2_and_reading_time() -> None:
    reading = Reading.parse(_METRICS)

    assert reading == Reading(812.0, 1798530300.123)


def test_parse_without_co2_is_rejected() -> None:
    with pytest.raises(ValueError, match="air_co2_ppm"):
        Reading.parse("air_last_reading_timestamp_seconds 1\n")


def test_old_reading_counts_as_none() -> None:
    reading = Reading(500.0, 1000.0)

    assert reading.light(1120.0, Light.GREEN) is Light.GREEN
    assert reading.light(1121.0, Light.GREEN) is Light.NO_READING


def test_fetch_reading_parses_the_response(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, _METRICS)

    assert fetch_reading("http://127.0.0.1:9101/metrics").co2_ppm == 812.0


def test_unreachable_airmon_means_no_reading(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fail(monkeypatch)

    assert next_light("http://127.0.0.1:9101/metrics", Light.GREEN) is Light.NO_READING
    assert "connection refused" in capsys.readouterr().err


def test_empty_metrics_mean_no_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, "")

    assert next_light("http://127.0.0.1:9101/metrics", Light.GREEN) is Light.NO_READING


def test_fresh_reading_picks_its_light(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, _METRICS)
    monkeypatch.setattr(time, "time", lambda: 1798530305.0)

    assert next_light("http://127.0.0.1:9101/metrics", Light.GREEN) is Light.YELLOW


@pytest.mark.parametrize("light", [Light.GREEN, Light.YELLOW, Light.RED])
def test_show_lights_only_one_led(leds_dir: Path, light: Light) -> None:
    Leds(leds_dir).show(light)

    lit = _lit(leds_dir)
    assert lit.pop(light.led_name) == "1"
    assert set(lit.values()) == {"0"}
    assert {(leds_dir / name / "trigger").read_text() for name in _LED_NAMES} == {"none"}


def test_show_no_reading_blinks_yellow(leds_dir: Path) -> None:
    Leds(leds_dir).show(Light.NO_READING)

    yellow = leds_dir / "co2-yellow"
    assert (yellow / "trigger").read_text() == "timer"
    assert (yellow / "delay_on").read_text() == "500"
    assert (yellow / "delay_off").read_text() == "500"
    assert _lit(leds_dir)["co2-green"] == _lit(leds_dir)["co2-red"] == "0"


def test_show_no_reading_keeps_yellow_lit_without_a_timer_trigger(
    leds_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_text = Path.write_text

    def reject_timer(path: Path, text: str) -> int:
        if text == "timer":
            raise OSError(22, "Invalid argument")
        return write_text(path, text)

    monkeypatch.setattr(Path, "write_text", reject_timer)

    Leds(leds_dir).show(Light.NO_READING)

    assert _lit(leds_dir) == {"co2-green": "0", "co2-yellow": "1", "co2-red": "0"}
    assert "stays lit" in capsys.readouterr().err


def test_show_after_blinking_stops_the_timer(leds_dir: Path) -> None:
    leds = Leds(leds_dir)
    leds.show(Light.NO_READING)

    leds.show(Light.GREEN)

    assert (leds_dir / "co2-yellow" / "trigger").read_text() == "none"
    assert _lit(leds_dir) == {"co2-green": "1", "co2-yellow": "0", "co2-red": "0"}


def test_run_keeps_the_last_reading_light_and_turns_leds_off_when_stopped(
    monkeypatch: pytest.MonkeyPatch, leds_dir: Path
) -> None:
    stop = threading.Event()
    lights = iter([Light.RED, Light.NO_READING, Light.YELLOW])
    previous_seen: list[Light] = []

    def fake_next_light(_url: str, previous: Light) -> Light:
        previous_seen.append(previous)
        light = next(lights)
        if light is Light.YELLOW:
            stop.set()
        return light

    monkeypatch.setattr(co2_signal, "next_light", fake_next_light)

    run("http://127.0.0.1:9101/metrics", Leds(leds_dir), 0.0, stop)

    assert previous_seen == [Light.GREEN, Light.RED, Light.RED]
    assert set(_lit(leds_dir).values()) == {"0"}


def test_main_reports_missing_leds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fail(monkeypatch)
    monkeypatch.setattr(signal, "signal", lambda *_: None)

    assert main(["--leds-dir", str(tmp_path), "--interval-s", "0"]) == 1
    assert "cannot drive the LEDs" in capsys.readouterr().err
