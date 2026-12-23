#!/usr/bin/python3
"""Show the room CO2 on three LEDs: green, yellow, red.

Reads the air monitor's ``airmon`` metrics every few seconds and lights the LED that matches the
latest CO2 reading. The LEDs are kernel LEDs registered by the Raspberry Pi ``gpio-led`` overlay
as ``co2-green``, ``co2-yellow``, and ``co2-red`` under ``/sys/class/leds``. When ``airmon`` has
no fresh reading, the yellow LED blinks.
"""

import argparse
import http.client
import re
import signal
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import FrameType


class Light(Enum):
    """What the signal shows."""

    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"
    NO_READING = "no-reading"

    @property
    def led_name(self) -> str:
        """The kernel LED this light uses; with no reading, the yellow one blinks."""
        color = Light.YELLOW if self is Light.NO_READING else self
        return f"co2-{color.value}"

    @classmethod
    def for_co2(cls, co2_ppm: float, previous: "Light") -> "Light":
        """The light for a reading, falling back a step only 50 ppm below each threshold."""
        hysteresis_ppm = 50
        red_at_ppm = 1000
        yellow_at_ppm = 800
        if previous is cls.RED:
            red_at_ppm -= hysteresis_ppm
        if previous in {cls.RED, cls.YELLOW}:
            yellow_at_ppm -= hysteresis_ppm
        if co2_ppm >= red_at_ppm:
            return cls.RED
        if co2_ppm >= yellow_at_ppm:
            return cls.YELLOW
        return cls.GREEN


_COLORS = (Light.GREEN, Light.YELLOW, Light.RED)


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

    def light(self, now_s: float, previous: Light) -> Light:
        """The light to show at ``now_s``; a reading older than two minutes counts as none."""
        max_age_s = 120
        if now_s - self.read_at_s > max_age_s:
            return Light.NO_READING
        return Light.for_co2(self.co2_ppm, previous)


@dataclass(frozen=True, slots=True)
class Leds:
    """The three kernel LEDs under a ``/sys/class/leds`` directory."""

    root: Path

    def show(self, light: Light) -> None:
        """Turn on only the LED for ``light``; with no reading, blink yellow if the kernel can."""
        for led in _COLORS:
            self._set(led.led_name, trigger="none", brightness=led.led_name == light.led_name)
        if light is Light.NO_READING:
            self._blink(light.led_name)

    def turn_off(self) -> None:
        """Turn every LED off."""
        for led in _COLORS:
            self._set(led.led_name, trigger="none", brightness=False)

    def _blink(self, name: str) -> None:
        led_dir = self.root / name
        try:
            (led_dir / "trigger").write_text("timer")
        except OSError as error:
            print(f"co2_signal: {name} stays lit, no timer trigger: {error}", file=sys.stderr)
            return
        (led_dir / "delay_on").write_text("500")
        (led_dir / "delay_off").write_text("500")

    def _set(self, name: str, *, trigger: str, brightness: bool) -> None:
        led_dir = self.root / name
        (led_dir / "trigger").write_text(trigger)
        (led_dir / "brightness").write_text("1" if brightness else "0")


def fetch_reading(metrics_url: str) -> Reading:
    """Read airmon's /metrics once."""
    max_response_bytes = 64 * 1024
    with urllib.request.urlopen(metrics_url, timeout=3) as response:  # noqa: S310 - loopback URL from the unit
        body: bytes = response.read(max_response_bytes)
    return Reading.parse(body.decode())


def next_light(metrics_url: str, previous: Light) -> Light:
    """The light to show now, or ``NO_READING`` when airmon cannot be read."""
    try:
        reading = fetch_reading(metrics_url)
    except (OSError, http.client.HTTPException, ValueError, UnicodeDecodeError) as error:
        print(f"co2_signal: {error}", file=sys.stderr)
        return Light.NO_READING
    return reading.light(time.time(), previous)


def run(metrics_url: str, leds: Leds, interval_s: float, stop: threading.Event) -> None:
    """Update the LEDs every ``interval_s`` until ``stop`` is set, then turn them off."""
    shown: Light | None = None
    previous = Light.GREEN
    try:
        while not stop.is_set():
            light = next_light(metrics_url, previous)
            if light is not shown:
                leds.show(light)
                shown = light
            if light is not Light.NO_READING:
                previous = light
            stop.wait(interval_s)
    finally:
        leds.turn_off()


def main(argv: list[str] | None = None) -> int:
    """Run until SIGTERM or Ctrl-C."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics-url", default="http://127.0.0.1:9101/metrics")
    parser.add_argument("--leds-dir", type=Path, default=Path("/sys/class/leds"))
    parser.add_argument("--interval-s", type=float, default=5.0)
    args = parser.parse_args(argv)

    stop = threading.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    try:
        run(args.metrics_url, Leds(args.leds_dir), args.interval_s, stop)
    except OSError as error:
        print(f"co2_signal: cannot drive the LEDs: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
