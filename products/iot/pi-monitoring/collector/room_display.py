#!/usr/bin/python3
"""Show the room air and the Pi's temperature on a 16x2 character LCD.

Every few seconds this reads the air monitor's ``airmon`` metrics and the SoC temperature and
writes them to an HD44780 display behind a PCF8574 I2C backpack. The first line has the CO2 and
a word for it, the second the room temperature, the humidity, and the Pi's temperature. The
backlight stays off during the night. When the display is unplugged, the service keeps trying
and draws the screen again once it is back.
"""

import argparse
import fcntl
import http.client
import re
import signal
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from datetime import time as clock_time
from pathlib import Path
from types import FrameType
from typing import BinaryIO

_COLUMNS = 16

Lines = tuple[str, str]


@dataclass(frozen=True, slots=True)
class RoomAir:
    """The latest reading from airmon and when the sensor took it."""

    co2_ppm: float
    temperature_celsius: float
    humidity_percent: float
    read_at_s: float

    @classmethod
    def parse(cls, exposition: str) -> "RoomAir":
        """Read the ``air_*`` gauges from /metrics text."""
        values = dict(re.findall(r"^(air_\w+) (\S+)$", exposition, re.MULTILINE))
        try:
            return cls(
                co2_ppm=float(values["air_co2_ppm"]),
                temperature_celsius=float(values["air_temperature_celsius"]),
                humidity_percent=float(values["air_relative_humidity_percent"]),
                read_at_s=float(values["air_last_reading_timestamp_seconds"]),
            )
        except KeyError as missing:
            raise ValueError(f"airmon metrics lack {missing}") from None

    def is_fresh(self, now_s: float) -> bool:
        """Whether the sensor took the reading in the last two minutes."""
        max_age_s = 120
        return now_s - self.read_at_s <= max_age_s

    def co2_word(self, *, kana: bool) -> str:
        """OK below 800 ppm, "soon" from 800, "ventilate" from 1000, in katakana or English."""
        soon_ppm, ventilate_ppm = 800, 1000
        if self.co2_ppm >= ventilate_ppm:
            return "ｶﾝｷ!" if kana else "VENT"
        if self.co2_ppm >= soon_ppm:
            return "ｿﾛｿﾛ" if kana else "SOON"
        return "OK"


@dataclass(frozen=True, slots=True)
class Night:
    """The part of the day when the backlight is off; equal ends mean never."""

    start: clock_time
    end: clock_time

    def includes(self, now: clock_time) -> bool:
        """Whether ``now`` falls in the night, which may run past midnight."""
        if self.start <= self.end:
            return self.start <= now < self.end
        return now >= self.start or now < self.end


def render_lines(air: RoomAir | None, soc_celsius: float | None, *, kana: bool) -> Lines:
    """The two lines of the screen; ``None`` stands for a value that could not be read."""
    soc = "--" if soc_celsius is None else f"{soc_celsius:.0f}"
    if air is None:
        return "CO2 ---- NO DATA", f"--.-C --% Pi{soc}C".ljust(_COLUMNS)
    co2 = f"CO2{air.co2_ppm:5.0f}ppm{air.co2_word(kana=kana):>5}"
    climate = f"{air.temperature_celsius:.1f}C {air.humidity_percent:.0f}% Pi{soc}C"
    return co2[:_COLUMNS], climate.ljust(_COLUMNS)[:_COLUMNS]


@dataclass(slots=True)
class Lcd:
    """An HD44780 16x2 display in 4-bit mode behind a PCF8574 backpack."""

    device: BinaryIO
    _shown: Lines | None = field(default=None, init=False)
    _reset_due_s: float = field(default=0.0, init=False)

    def show(self, lines: Lines, *, lit: bool) -> None:
        """Write what changed since the last call, with the backlight on or off.

        The display is set up again after a failed write and every ten minutes, because
        noise on the cable can garble it without any write failing.
        """
        reset_interval_s = 600
        shown, self._shown = self._shown, None
        if shown is None or time.monotonic() >= self._reset_due_s:
            self._reset(lit=lit)
            shown = (" " * _COLUMNS, " " * _COLUMNS)
            self._reset_due_s = time.monotonic() + reset_interval_s
        self.device.write(bytes([_backlight_bit(lit)]))
        for row, (old, new) in enumerate(zip(shown, lines, strict=True)):
            self._write_changes(row, old, new, lit=lit)
        self._shown = lines

    def _reset(self, *, lit: bool) -> None:
        power_on_s, slow_command_s = 0.05, 0.005
        time.sleep(power_on_s)
        for nibble in (0x30, 0x30, 0x30, 0x20):
            self.device.write(_strobe(nibble, lit=lit))
            time.sleep(slow_command_s)
        two_lines, display_off, clear, left_to_right, display_on = 0x28, 0x08, 0x01, 0x06, 0x0C
        for command in (two_lines, display_off, clear, left_to_right, display_on):
            self.device.write(_transfer(command, lit=lit))
            time.sleep(slow_command_s)

    def _write_changes(self, row: int, old: str, new: str, *, lit: bool) -> None:
        changed = [column for column in range(_COLUMNS) if old[column] != new[column]]
        if not changed:
            return
        first, last = changed[0], changed[-1]
        move_cursor, row_address = 0x80, 0x40
        self.device.write(_transfer(move_cursor | row * row_address | first, lit=lit))
        # The display's katakana sit at the JIS X 0201 codes, which Shift JIS keeps as one byte.
        text = new[first : last + 1].encode("shift_jis")
        self.device.write(b"".join(_transfer(code, lit=lit, is_character=True) for code in text))


def _backlight_bit(lit: bool) -> int:
    return 0x08 if lit else 0


def _strobe(bits: int, *, lit: bool) -> bytes:
    enable = 0x04
    settled = bits | _backlight_bit(lit)
    return bytes([settled, settled | enable, settled])


def _transfer(value: int, *, lit: bool, is_character: bool = False) -> bytes:
    register_select = 0x01 if is_character else 0
    return b"".join(
        _strobe(nibble | register_select, lit=lit) for nibble in (value & 0xF0, value << 4 & 0xF0)
    )


def open_i2c(bus: Path, address: int) -> BinaryIO:
    """Open an i2c-dev bus for the device at the 7-bit ``address``."""
    i2c_slave = 0x0703
    device = bus.open("r+b", buffering=0)
    try:
        fcntl.ioctl(device, i2c_slave, address)
    except OSError:
        device.close()
        raise
    return device


@dataclass(frozen=True, slots=True)
class Sources:
    """Where the values on the screen come from."""

    metrics_url: str
    soc_temperature: Path

    def fetch_air(self) -> RoomAir:
        """Read airmon's /metrics once."""
        max_response_bytes = 64 * 1024
        with urllib.request.urlopen(self.metrics_url, timeout=3) as response:  # noqa: S310 - loopback URL from the unit
            body: bytes = response.read(max_response_bytes)
        return RoomAir.parse(body.decode())

    def read_soc_celsius(self) -> float:
        """Read the SoC temperature from the kernel, which gives thousandths of a degree."""
        return int(self.soc_temperature.read_text()) / 1000


@dataclass(frozen=True, slots=True)
class Screen:
    """How the values look on the display."""

    night: Night
    kana: bool

    def refresh(self, lcd: Lcd, sources: Sources) -> list[str]:
        """Draw the current values once and return what went wrong."""
        problems: list[str] = []
        air: RoomAir | None = None
        soc_celsius: float | None = None
        try:
            latest = sources.fetch_air()
            if latest.is_fresh(time.time()):
                air = latest
            else:
                problems.append("airmon has no fresh reading")
        except (OSError, http.client.HTTPException, ValueError) as error:
            problems.append(f"cannot read airmon: {error}")
        try:
            soc_celsius = sources.read_soc_celsius()
        except (OSError, ValueError) as error:
            problems.append(f"cannot read the SoC temperature: {error}")
        try:
            lcd.show(
                render_lines(air, soc_celsius, kana=self.kana),
                lit=not self.night.includes(datetime.now().time()),
            )
        except OSError as error:
            problems.append(f"cannot write to the display: {error}")
        return problems


def run(
    lcd: Lcd, sources: Sources, screen: Screen, interval_s: float, stop: threading.Event
) -> None:
    """Refresh the display every ``interval_s`` until ``stop`` is set, then blank it.

    A problem is logged when it starts and when it ends, not on every refresh, to spare the
    microSD card.
    """
    logged: list[str] = []
    while not stop.is_set():
        problems = screen.refresh(lcd, sources)
        if problems != logged:
            print(f"room_display: {'; '.join(problems) or 'recovered'}", file=sys.stderr)
            logged = problems
        stop.wait(interval_s)
    try:
        lcd.show((" " * _COLUMNS, " " * _COLUMNS), lit=False)
    except OSError as error:
        print(f"room_display: cannot blank the display: {error}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """Run until SIGTERM or Ctrl-C."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics-url", default="http://127.0.0.1:9101/metrics")
    parser.add_argument(
        "--soc-temperature", type=Path, default=Path("/sys/class/thermal/thermal_zone0/temp")
    )
    parser.add_argument("--bus", type=Path, default=Path("/dev/i2c-3"))
    parser.add_argument(
        "--address",
        type=lambda text: int(text, 0),
        default=0x27,
        help="7-bit I2C address, such as 0x27 or 0x3f",
    )
    parser.add_argument("--interval-s", type=float, default=5.0)
    parser.add_argument(
        "--dark-from", type=clock_time.fromisoformat, default=clock_time(23), help="HH:MM"
    )
    parser.add_argument(
        "--dark-until", type=clock_time.fromisoformat, default=clock_time(7), help="HH:MM"
    )
    parser.add_argument(
        "--kana",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="use katakana; turn it off for a display without them",
    )
    args = parser.parse_args(argv)

    stop = threading.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    try:
        device = open_i2c(args.bus, args.address)
    except OSError as error:
        print(f"room_display: cannot open the I2C bus: {error}", file=sys.stderr)
        return 1
    with device:
        run(
            Lcd(device),
            Sources(args.metrics_url, args.soc_temperature),
            Screen(Night(args.dark_from, args.dark_until), kana=args.kana),
            args.interval_s,
            stop,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
