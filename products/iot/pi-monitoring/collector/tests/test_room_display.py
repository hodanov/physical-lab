import datetime
import fcntl
import io
import re
import signal
import threading
import time
import urllib.error
import urllib.request
from datetime import time as clock_time
from pathlib import Path

import pytest

import room_display
from room_display import (
    Lcd,
    Lines,
    Night,
    RoomAir,
    Screen,
    Sources,
    main,
    open_i2c,
    render_lines,
    run,
)

_METRICS = """# HELP air_co2_ppm CO2 concentration from the SCD40.
# TYPE air_co2_ppm gauge
air_co2_ppm 820
air_temperature_celsius 22.4
air_relative_humidity_percent 45.2
air_absolute_humidity_grams_per_cubic_meter 8.9
air_last_reading_timestamp_seconds 1.798530300123e+09
"""
_READ_AT_S = 1798530300.123
_URL = "http://127.0.0.1:9101/metrics"
_NEVER_DARK = Night(clock_time(0), clock_time(0))


class _FakeResponse(io.BytesIO):
    def __enter__(self) -> "_FakeResponse":
        return self


class _FakeDisplay(io.RawIOBase):
    """An HD44780 behind a PCF8574, driven by the bytes that reach the I2C bus."""

    def __init__(self) -> None:
        super().__init__()
        self.unplugged = False
        self.resets = 0
        self.characters = 0
        self._power_on()

    def _power_on(self) -> None:
        self.lit = True
        self._enable = False
        self._four_bit = False
        self._high_nibble: int | None = None
        self._on = False
        self._cursor = 0
        self._memory = {row * 0x40 + column: 0xFF for row in range(2) for column in range(16)}

    def replug(self) -> None:
        self.unplugged = False
        self._power_on()

    def writable(self) -> bool:
        return True

    def write(self, data: bytes) -> int:  # type: ignore[override]
        if self.unplugged:
            raise OSError(121, "Remote I/O error")
        for port in data:
            enable = bool(port & 0x04)
            if self._enable and not enable:
                self._latch(port >> 4, is_character=bool(port & 0x01))
            self._enable = enable
            self.lit = bool(port & 0x08)
            assert not port & 0x02, "the display must never drive the bus"
        return len(data)

    def _latch(self, nibble: int, *, is_character: bool) -> None:
        if not self._four_bit:
            assert not is_character
            if nibble == 0x2:
                self._four_bit = True
                self.resets += 1
            return
        if self._high_nibble is None:
            self._high_nibble = nibble
            return
        value = self._high_nibble << 4 | nibble
        self._high_nibble = None
        if is_character:
            assert self._cursor in self._memory, "wrote outside the visible columns"
            self._memory[self._cursor] = value
            self._cursor += 1
            self.characters += 1
        else:
            self._run_command(value)

    def _run_command(self, command: int) -> None:
        if command & 0x80:
            self._cursor = command & 0x7F
        elif command == 0x01:
            self._memory = dict.fromkeys(self._memory, ord(" "))
            self._cursor = 0
        elif command & 0xF8 == 0x08:
            self._on = bool(command & 0x04)
        elif command == 0x33:
            self._four_bit = False
        else:
            assert command in (0x28, 0x06), f"unexpected command {command:#x}"

    @property
    def lines(self) -> Lines:
        assert self._on
        text = bytes(self._memory.values()).decode("shift_jis")
        return text[:16], text[16:]


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda _: None)


@pytest.fixture
def display() -> _FakeDisplay:
    return _FakeDisplay()


@pytest.fixture
def lcd(display: _FakeDisplay) -> Lcd:
    return Lcd(display)  # type: ignore[arg-type]  # a raw stream is all that Lcd writes to


@pytest.fixture
def sources(tmp_path: Path) -> Sources:
    soc = tmp_path / "temp"
    soc.write_text("43312\n")
    return Sources(_URL, soc)


def _serve(monkeypatch: pytest.MonkeyPatch, body: str = _METRICS, age_s: float = 5) -> None:
    def fake_urlopen(url: str, timeout: float) -> _FakeResponse:
        assert url == _URL
        assert timeout > 0
        return _FakeResponse(body.encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(time, "time", lambda: _READ_AT_S + age_s)


def _refuse(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(*_: object, **__: object) -> _FakeResponse:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


def _air(co2_ppm: float = 820, temperature: float = 22.4, humidity: float = 45.2) -> RoomAir:
    return RoomAir(co2_ppm, temperature, humidity, _READ_AT_S)


def test_parse_reads_every_gauge() -> None:
    assert RoomAir.parse(_METRICS) == RoomAir(820.0, 22.4, 45.2, _READ_AT_S)


def test_parse_without_a_gauge_is_rejected() -> None:
    with pytest.raises(ValueError, match="air_temperature_celsius"):
        RoomAir.parse("air_co2_ppm 820\n")


def test_reading_older_than_two_minutes_is_stale() -> None:
    assert _air().is_fresh(_READ_AT_S + 120)
    assert not _air().is_fresh(_READ_AT_S + 121)


@pytest.mark.parametrize(
    ("co2_ppm", "kana", "line"),
    [
        (420, True, "CO2  420ppm   OK"),
        (799, True, "CO2  799ppm   OK"),
        (800, True, "CO2  800ppm ｿﾛｿﾛ"),
        (999, True, "CO2  999ppm ｿﾛｿﾛ"),
        (1000, True, "CO2 1000ppm ｶﾝｷ!"),
        (1250, True, "CO2 1250ppm ｶﾝｷ!"),
        (920, False, "CO2  920ppm SOON"),
        (1250, False, "CO2 1250ppm VENT"),
    ],
)
def test_first_line_has_the_co2_and_a_word(co2_ppm: float, kana: bool, line: str) -> None:
    assert render_lines(_air(co2_ppm), 43.3, kana=kana)[0] == line


@pytest.mark.parametrize(
    ("air", "soc_celsius", "line"),
    [
        (_air(), 43.3, "22.4C 45% Pi43C "),
        (_air(), None, "22.4C 45% Pi--C "),
        (_air(temperature=-5.5, humidity=100), 43.3, "-5.5C 100% Pi43C"),
        (_air(temperature=-10, humidity=100), 43.3, "-10.0C 100% Pi43"),
        (None, 43.3, "--.-C --% Pi43C "),
    ],
)
def test_second_line_has_the_climate_and_the_pi(
    air: RoomAir | None, soc_celsius: float | None, line: str
) -> None:
    assert render_lines(air, soc_celsius, kana=True)[1] == line


def test_missing_air_says_no_data() -> None:
    assert render_lines(None, 43.3, kana=True)[0] == "CO2 ---- NO DATA"


@pytest.mark.parametrize(
    ("start", "end", "now", "dark"),
    [
        ("23:00", "07:00", "22:59", False),
        ("23:00", "07:00", "23:00", True),
        ("23:00", "07:00", "03:00", True),
        ("23:00", "07:00", "07:00", False),
        ("01:00", "06:00", "03:00", True),
        ("01:00", "06:00", "23:00", False),
        ("00:00", "00:00", "03:00", False),
    ],
)
def test_night_may_run_past_midnight(start: str, end: str, now: str, dark: bool) -> None:
    night = Night(clock_time.fromisoformat(start), clock_time.fromisoformat(end))

    assert night.includes(clock_time.fromisoformat(now)) is dark


def test_display_shows_both_lines_from_power_on(display: _FakeDisplay, lcd: Lcd) -> None:
    lines = ("CO2 1250ppm ｶﾝｷ!", "22.4C 45% Pi43C ")

    lcd.show(lines, lit=True)

    assert display.lines == lines
    assert display.lit


def test_only_changed_characters_are_written(display: _FakeDisplay, lcd: Lcd) -> None:
    lcd.show(("CO2  820ppm ｿﾛｿﾛ", "22.4C 45% Pi43C "), lit=True)
    display.characters = 0

    lcd.show(("CO2  831ppm ｿﾛｿﾛ", "22.4C 45% Pi43C "), lit=True)

    assert display.lines == ("CO2  831ppm ｿﾛｿﾛ", "22.4C 45% Pi43C ")
    assert display.characters == 2


def test_backlight_follows_even_when_the_text_stays(display: _FakeDisplay, lcd: Lcd) -> None:
    lines = ("CO2  420ppm   OK", "22.4C 45% Pi43C ")
    lcd.show(lines, lit=True)

    lcd.show(lines, lit=False)

    assert not display.lit
    assert display.lines == lines


def test_replugged_display_is_set_up_again(display: _FakeDisplay, lcd: Lcd) -> None:
    lines = ("CO2  420ppm   OK", "22.4C 45% Pi43C ")
    lcd.show(lines, lit=True)
    display.unplugged = True
    with pytest.raises(OSError, match="Remote I/O"):
        lcd.show(lines, lit=True)
    display.replug()

    lcd.show(lines, lit=True)

    assert display.lines == lines


def test_display_is_set_up_again_every_ten_minutes(
    monkeypatch: pytest.MonkeyPatch, display: _FakeDisplay, lcd: Lcd
) -> None:
    now_s = 1000.0
    monkeypatch.setattr(time, "monotonic", lambda: now_s)
    lines = ("CO2  420ppm   OK", "22.4C 45% Pi43C ")
    lcd.show(lines, lit=True)

    now_s += 599
    lcd.show(lines, lit=True)
    assert display.resets == 1
    now_s += 1
    lcd.show(lines, lit=True)

    assert display.resets == 2
    assert display.lines == lines


def test_refresh_draws_the_current_values(
    monkeypatch: pytest.MonkeyPatch, display: _FakeDisplay, lcd: Lcd, sources: Sources
) -> None:
    _serve(monkeypatch)

    problems = Screen(_NEVER_DARK, kana=True).refresh(lcd, sources)

    assert problems == []
    assert display.lines == ("CO2  820ppm ｿﾛｿﾛ", "22.4C 45% Pi43C ")


def test_refresh_turns_the_backlight_off_at_night(
    monkeypatch: pytest.MonkeyPatch, display: _FakeDisplay, lcd: Lcd, sources: Sources
) -> None:
    class _FixedDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> "_FixedDatetime":
            return cls(2026, 12, 28, 23, 30, tzinfo=tz)

    _serve(monkeypatch)
    monkeypatch.setattr(room_display, "datetime", _FixedDatetime)

    Screen(Night(clock_time(23), clock_time(7)), kana=True).refresh(lcd, sources)

    assert not display.lit


@pytest.mark.parametrize("cause", ["refused", "stale", "empty"])
def test_refresh_without_a_reading_still_shows_the_pi(
    monkeypatch: pytest.MonkeyPatch,
    display: _FakeDisplay,
    lcd: Lcd,
    sources: Sources,
    cause: str,
) -> None:
    if cause == "refused":
        _refuse(monkeypatch)
    else:
        _serve(monkeypatch, body="" if cause == "empty" else _METRICS, age_s=121)

    problems = Screen(_NEVER_DARK, kana=True).refresh(lcd, sources)

    assert len(problems) == 1
    assert "airmon" in problems[0]
    assert display.lines == ("CO2 ---- NO DATA", "--.-C --% Pi43C ")


def test_refresh_without_the_soc_temperature_still_shows_the_air(
    monkeypatch: pytest.MonkeyPatch, display: _FakeDisplay, lcd: Lcd, tmp_path: Path
) -> None:
    _serve(monkeypatch)

    problems = Screen(_NEVER_DARK, kana=True).refresh(lcd, Sources(_URL, tmp_path / "missing"))

    assert len(problems) == 1
    assert display.lines == ("CO2  820ppm ｿﾛｿﾛ", "22.4C 45% Pi--C ")


def test_run_logs_a_problem_once_and_blanks_the_display_when_stopped(
    monkeypatch: pytest.MonkeyPatch,
    display: _FakeDisplay,
    lcd: Lcd,
    sources: Sources,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _serve(monkeypatch)
    stop = threading.Event()
    waits = 0

    def fake_wait(_self: threading.Event, _timeout: float) -> bool:
        nonlocal waits
        waits += 1
        if waits == 1:
            display.unplugged = True
        elif waits == 4:
            display.replug()
        elif waits == 5:
            assert display.lines[0] == "CO2  820ppm ｿﾛｿﾛ"
            stop.set()
        return stop.is_set()

    monkeypatch.setattr(threading.Event, "wait", fake_wait)

    run(lcd, sources, Screen(_NEVER_DARK, kana=True), 0.0, stop)

    log = capsys.readouterr().err.splitlines()
    assert len(log) == 2
    assert "cannot write to the display" in log[0]
    assert log[1] == "room_display: recovered"
    assert display.lines == (" " * 16, " " * 16)
    assert not display.lit


def test_open_i2c_selects_the_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    bus = tmp_path / "i2c-3"
    bus.touch()
    requests: list[tuple[int, int]] = []
    monkeypatch.setattr(
        fcntl, "ioctl", lambda _device, request, value: requests.append((request, value))
    )

    open_i2c(bus, 0x3F).close()

    assert requests == [(0x0703, 0x3F)]


def test_open_i2c_rejects_a_file_that_is_not_a_bus(tmp_path: Path) -> None:
    bus = tmp_path / "i2c-3"
    bus.touch()

    with pytest.raises(OSError, match="ioctl"):
        open_i2c(bus, 0x27)


def test_main_reports_a_missing_bus(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(signal, "signal", lambda *_: None)

    assert main(["--bus", str(tmp_path / "i2c-3")]) == 1
    assert "cannot open the I2C bus" in capsys.readouterr().err


def test_main_passes_the_settings_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(signal, "signal", lambda *_: None)
    opened: list[tuple[Path, int]] = []
    screens: list[Screen] = []

    def fake_open_i2c(bus: Path, address: int) -> _FakeDisplay:
        opened.append((bus, address))
        return _FakeDisplay()

    def fake_run(_lcd: Lcd, _sources: Sources, screen: Screen, *_: object) -> None:
        screens.append(screen)

    monkeypatch.setattr(room_display, "open_i2c", fake_open_i2c)
    monkeypatch.setattr(room_display, "run", fake_run)
    bus = tmp_path / "i2c-3"

    settings = ["--address", "0x3f", "--dark-from", "22:30", "--dark-until", "06:15", "--no-kana"]
    assert main(["--bus", str(bus), *settings]) == 0
    assert opened == [(bus, 0x3F)]
    assert screens == [Screen(Night(clock_time(22, 30), clock_time(6, 15)), kana=False)]


def test_gauges_exist_in_airmon() -> None:
    iot = Path(__file__).resolve().parents[3]
    airmon = (iot / "air-monitor/software/cmd/airmon/metrics.go").read_text()
    collector = (iot / "pi-monitoring/collector/room_display.py").read_text()

    used = set(re.findall(r'values\["(air_\w+)"\]', collector))

    assert len(used) == 4
    assert used <= set(re.findall(r'"(air_\w+)"', airmon))
