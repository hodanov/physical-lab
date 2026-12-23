#!/usr/bin/python3
"""Show the room CO2 as the colour of one RGB LED, from green through yellow to red.

Reads the air monitor's ``airmon`` metrics every few seconds and sets the red and green parts of
a common-anode RGB LED with the Pi's two hardware PWM channels (``/sys/class/pwm``). The colour
moves smoothly with the CO2: green up to 600 ppm, yellow at 800 ppm, red from 1000 ppm. When
``airmon`` has no fresh reading, the LED blinks yellow.
"""

import argparse
import http.client
import itertools
import re
import signal
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from types import FrameType


@dataclass(frozen=True, slots=True)
class Color:
    """How bright the red and green parts of the LED look, each from 0 to 1."""

    red: float
    green: float

    def __post_init__(self) -> None:
        for name, level in (("red", self.red), ("green", self.green)):
            if not 0 <= level <= 1:
                raise ValueError(f"{name} level out of range: {level}")

    @classmethod
    def for_co2(cls, co2_ppm: float) -> "Color":
        """Green to 600 ppm, yellow at 800 ppm, red from 1000 ppm, blended in between."""
        stops = ((600.0, cls(0.0, 1.0)), (800.0, cls(1.0, 1.0)), (1000.0, cls(1.0, 0.0)))
        if co2_ppm <= stops[0][0]:
            return stops[0][1]
        for (low_ppm, low), (high_ppm, high) in itertools.pairwise(stops):
            if co2_ppm <= high_ppm:
                share = (co2_ppm - low_ppm) / (high_ppm - low_ppm)
                return cls(
                    low.red + (high.red - low.red) * share,
                    low.green + (high.green - low.green) * share,
                )
        return stops[-1][1]


_YELLOW = Color(1.0, 1.0)
_OFF = Color(0.0, 0.0)


@dataclass(frozen=True, slots=True)
class Reading:
    """The latest CO2 value from airmon and when the sensor took it."""

    co2_ppm: float
    read_at_s: float

    @classmethod
    def parse(cls, exposition: str) -> "Reading":
        """Read ``air_co2_ppm`` and ``air_last_reading_timestamp_seconds`` from /metrics text."""
        values = dict(re.findall(r"^(air_\w+) (\S+)$", exposition, re.MULTILINE))
        try:
            return cls(
                float(values["air_co2_ppm"]), float(values["air_last_reading_timestamp_seconds"])
            )
        except KeyError as missing:
            raise ValueError(f"airmon metrics lack {missing}") from None

    def is_fresh(self, now_s: float) -> bool:
        """Whether the sensor took the reading in the last two minutes."""
        max_age_s = 120
        return now_s - self.read_at_s <= max_age_s


@dataclass(frozen=True, slots=True)
class Led:
    """The RGB LED on two channels of a ``/sys/class/pwm`` chip: red on 0, green on 1."""

    chip: Path
    red_gain: float = 1.0
    green_gain: float = 1.0

    def show(self, color: Color) -> None:
        """Set both channels so the LED looks like ``color``, correcting for the eye's response."""
        gamma = 2.2
        for channel, level in ((0, color.red * self.red_gain), (1, color.green * self.green_gain)):
            self._set_duty(channel, min(level, 1.0) ** gamma)

    def turn_off(self) -> None:
        """Turn both channels off."""
        self.show(_OFF)

    def _set_duty(self, channel: int, duty: float) -> None:
        period_ns = 1_000_000
        channel_dir = self.chip / f"pwm{channel}"
        if not channel_dir.exists():
            (self.chip / "export").write_text(str(channel))
        if (channel_dir / "period").read_text().strip() != str(period_ns):
            (channel_dir / "duty_cycle").write_text("0")
            (channel_dir / "period").write_text(str(period_ns))
        (channel_dir / "duty_cycle").write_text(str(round(period_ns * duty)))
        (channel_dir / "enable").write_text("1")


def fetch_reading(metrics_url: str) -> Reading:
    """Read airmon's /metrics once."""
    max_response_bytes = 64 * 1024
    with urllib.request.urlopen(metrics_url, timeout=3) as response:  # noqa: S310 - loopback URL from the unit
        body: bytes = response.read(max_response_bytes)
    return Reading.parse(body.decode())


def current_color(metrics_url: str) -> Color | None:
    """The colour for airmon's latest reading, or ``None`` when there is no fresh one."""
    try:
        reading = fetch_reading(metrics_url)
    except (OSError, http.client.HTTPException, ValueError, UnicodeDecodeError) as error:
        print(f"co2_signal: {error}", file=sys.stderr)
        return None
    if not reading.is_fresh(time.time()):
        return None
    return Color.for_co2(reading.co2_ppm)


def run(metrics_url: str, led: Led, interval_s: float, stop: threading.Event) -> None:
    """Update the LED every ``interval_s`` until ``stop`` is set, then turn it off.

    Without a fresh reading the LED blinks yellow, half a second on and half off.
    """
    blink_s = 0.5
    next_read_s = time.monotonic()
    color: Color | None = None
    blink_on = False
    try:
        while not stop.is_set():
            if time.monotonic() >= next_read_s:
                color = current_color(metrics_url)
                next_read_s = time.monotonic() + interval_s
            if color is None:
                blink_on = not blink_on
                led.show(_YELLOW if blink_on else _OFF)
            else:
                led.show(color)
            stop.wait(blink_s)
    finally:
        led.turn_off()


def main(argv: list[str] | None = None) -> int:
    """Run until SIGTERM or Ctrl-C."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics-url", default="http://127.0.0.1:9101/metrics")
    parser.add_argument("--pwm-chip", type=Path, default=Path("/sys/class/pwm/pwmchip0"))
    parser.add_argument("--interval-s", type=float, default=5.0)
    parser.add_argument("--red-gain", type=float, default=1.0)
    parser.add_argument("--green-gain", type=float, default=1.0)
    args = parser.parse_args(argv)

    stop = threading.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    led = Led(args.pwm_chip, args.red_gain, args.green_gain)
    try:
        run(args.metrics_url, led, args.interval_s, stop)
    except OSError as error:
        print(f"co2_signal: cannot drive the LED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
