#!/usr/bin/python3
"""Show the room CO2 as the colour of one RGB LED, from blue through green and yellow to red.

Reads the air monitor's ``airmon`` metrics every few seconds and sets the red, green, and blue
parts of a common-anode RGB LED through ``/sys/class/pwm``. Red and green use the Pi's two
hardware PWM channels; blue uses the kernel's GPIO PWM driver. The colour moves smoothly with
the CO2: blue at outdoor air, cyan, green, yellow at 800 ppm, red from 1000 ppm. When ``airmon``
has no fresh reading, the LED blinks yellow.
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
    """How bright the red, green, and blue parts of the LED look, each from 0 to 1."""

    red: float
    green: float
    blue: float

    def __post_init__(self) -> None:
        for name, level in (("red", self.red), ("green", self.green), ("blue", self.blue)):
            if not 0 <= level <= 1:
                raise ValueError(f"{name} level out of range: {level}")

    def blend(self, other: "Color", share: float) -> "Color":
        """The colour ``share`` of the way from this one to ``other``."""
        return Color(
            self.red + (other.red - self.red) * share,
            self.green + (other.green - self.green) * share,
            self.blue + (other.blue - self.blue) * share,
        )

    @classmethod
    def for_co2(cls, co2_ppm: float) -> "Color":
        """Blue to 420 ppm, cyan at 500, green at 600, yellow at 800, red from 1000."""
        stops = (
            (420.0, cls(0.0, 0.0, 1.0)),
            (500.0, cls(0.0, 1.0, 1.0)),
            (600.0, cls(0.0, 1.0, 0.0)),
            (800.0, cls(1.0, 1.0, 0.0)),
            (1000.0, cls(1.0, 0.0, 0.0)),
        )
        if co2_ppm <= stops[0][0]:
            return stops[0][1]
        for (low_ppm, low), (high_ppm, high) in itertools.pairwise(stops):
            if co2_ppm <= high_ppm:
                return low.blend(high, (co2_ppm - low_ppm) / (high_ppm - low_ppm))
        return stops[-1][1]


# 3125 Hz (a 320 us period) is above the about 3 kHz that IEEE 1789 counts as no
# flicker effect for a light that switches fully on and off.
DEFAULT_PWM_HZ = 3125
_MIN_PWM_HZ = 100
_MAX_PWM_HZ = 20_000
_NS_PER_S = 1_000_000_000

_YELLOW = Color(1.0, 1.0, 0.0)
_OFF = Color(0.0, 0.0, 0.0)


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
class PwmOutput:
    """One PWM channel under ``/sys/class/pwm``."""

    chip: Path
    channel: int
    period_ns: int = _NS_PER_S // DEFAULT_PWM_HZ

    def set_duty(self, duty: float) -> None:
        """Run the channel with ``duty`` (0 to 1) of each period on."""
        period_ns = self.period_ns
        channel_dir = self.chip / f"pwm{self.channel}"
        if not channel_dir.exists():
            (self.chip / "export").write_text(str(self.channel))
        if (channel_dir / "period").read_text().strip() != str(period_ns):
            (channel_dir / "duty_cycle").write_text("0")
            (channel_dir / "period").write_text(str(period_ns))
        (channel_dir / "duty_cycle").write_text(str(round(period_ns * duty)))
        (channel_dir / "enable").write_text("1")


def period_ns(hz: int) -> int:
    """The PWM period in nanoseconds for ``hz`` switches per second."""
    if not _MIN_PWM_HZ <= hz <= _MAX_PWM_HZ:
        raise ValueError(f"PWM frequency out of range {_MIN_PWM_HZ}-{_MAX_PWM_HZ} Hz: {hz}")
    return round(_NS_PER_S / hz)


def find_outputs(
    pwm_root: Path, hz: int = DEFAULT_PWM_HZ, blue_hz: int = DEFAULT_PWM_HZ
) -> tuple[PwmOutput, PwmOutput, PwmOutput]:
    """Red and green on the two-channel hardware chip, blue on the one-channel GPIO chip.

    Blue has its own frequency because the GPIO PWM switches in software timers, which
    may waver at a high frequency where the hardware channels do not.
    """
    chips_by_size: dict[int, list[Path]] = {}
    for chip in sorted(pwm_root.glob("pwmchip*")):
        chips_by_size.setdefault(int((chip / "npwm").read_text()), []).append(chip)
    hardware = chips_by_size.get(2, [])
    gpio = chips_by_size.get(1, [])
    if len(hardware) != 1 or len(gpio) != 1:
        raise OSError(f"expected one 2-channel and one 1-channel PWM chip under {pwm_root}")
    return (
        PwmOutput(hardware[0], 0, period_ns(hz)),
        PwmOutput(hardware[0], 1, period_ns(hz)),
        PwmOutput(gpio[0], 0, period_ns(blue_hz)),
    )


@dataclass(frozen=True, slots=True)
class Gains:
    """How bright each part is at full level, from 0 to 1, to balance the three colours."""

    red: float = 1.0
    green: float = 1.0
    blue: float = 1.0


@dataclass(frozen=True, slots=True)
class Led:
    """The RGB LED on three PWM outputs."""

    red: PwmOutput
    green: PwmOutput
    blue: PwmOutput
    gains: Gains = Gains()

    def show(self, color: Color) -> None:
        """Set the outputs so the LED looks like ``color``, correcting for the eye's response."""
        gamma = 2.2
        for output, level in (
            (self.red, color.red * self.gains.red),
            (self.green, color.green * self.gains.green),
            (self.blue, color.blue * self.gains.blue),
        ):
            output.set_duty(min(level, 1.0) ** gamma)

    def turn_off(self) -> None:
        """Turn every part off."""
        self.show(_OFF)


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
    parser.add_argument("--pwm-root", type=Path, default=Path("/sys/class/pwm"))
    parser.add_argument("--interval-s", type=float, default=5.0)
    parser.add_argument("--red-gain", type=float, default=1.0)
    parser.add_argument("--green-gain", type=float, default=1.0)
    parser.add_argument("--blue-gain", type=float, default=1.0)
    parser.add_argument(
        "--pwm-hz", type=int, default=DEFAULT_PWM_HZ, help="PWM frequency of red and green"
    )
    parser.add_argument("--blue-pwm-hz", type=int, help="PWM frequency of blue (default: --pwm-hz)")
    args = parser.parse_args(argv)

    stop = threading.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    blue_hz = args.pwm_hz if args.blue_pwm_hz is None else args.blue_pwm_hz
    for hz in (args.pwm_hz, blue_hz):
        try:
            period_ns(hz)
        except ValueError as error:
            parser.error(str(error))
    try:
        led = Led(
            *find_outputs(args.pwm_root, args.pwm_hz, blue_hz),
            Gains(args.red_gain, args.green_gain, args.blue_gain),
        )
        run(args.metrics_url, led, args.interval_s, stop)
    except OSError as error:
        print(f"co2_signal: cannot drive the LED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
