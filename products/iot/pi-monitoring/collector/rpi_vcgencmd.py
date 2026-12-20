#!/usr/bin/python3
"""Write Raspberry Pi firmware health metrics for the node_exporter textfile collector.

Runs ``vcgencmd`` once and atomically replaces ``rpi_vcgencmd.prom`` in the textfile directory.
"""

import argparse
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Self


class Condition(Enum):
    """A firmware condition from ``vcgencmd get_throttled``, valued by its "active now" bit."""

    UNDER_VOLTAGE = 0
    ARM_FREQUENCY_CAPPED = 1
    THROTTLED = 2
    SOFT_TEMPERATURE_LIMIT = 3

    @property
    def label(self) -> str:
        """The value used for the ``condition`` metric label."""
        return self.name.lower()


@dataclass(frozen=True, slots=True)
class ThrottledFlags:
    """The 32-bit mask reported by ``vcgencmd get_throttled``."""

    raw: int

    def __post_init__(self) -> None:
        if not 0 <= self.raw < 1 << 32:
            raise ValueError(f"throttled mask out of range: {self.raw:#x}")

    @classmethod
    def parse(cls, output: str) -> Self:
        """Parse output such as ``throttled=0x50005``."""
        key, separator, value = output.strip().partition("=")
        if key != "throttled" or not separator:
            raise ValueError(f"unexpected get_throttled output: {output!r}")
        return cls(int(value, 16))

    def active_now(self, condition: Condition) -> bool:
        """Whether the condition is in effect at the moment of reading."""
        return bool(self.raw >> condition.value & 1)

    def occurred_since_boot(self, condition: Condition) -> bool:
        """Whether the condition has happened at any point since the last boot."""
        since_boot_bit_offset = 16
        return bool(self.raw >> (condition.value + since_boot_bit_offset) & 1)


def parse_core_voltage(output: str) -> float:
    """Parse ``vcgencmd measure_volts core`` output such as ``volt=1.2000V``."""
    key, separator, value = output.strip().partition("=")
    if key != "volt" or not separator or not value.endswith("V"):
        raise ValueError(f"unexpected measure_volts output: {output!r}")
    return float(value.removesuffix("V"))


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One collection of firmware readings, rendered in the Prometheus text format."""

    throttled: ThrottledFlags
    core_voltage_volts: float
    collected_at_s: float

    def to_exposition(self) -> str:
        """Render the snapshot as a textfile-collector ``.prom`` document."""
        lines = [
            "# HELP rpi_throttled_raw Raw bitmask reported by vcgencmd get_throttled.",
            "# TYPE rpi_throttled_raw gauge",
            f"rpi_throttled_raw {self.throttled.raw}",
            "# HELP rpi_throttled Firmware condition flag, in effect now or seen since boot.",
            "# TYPE rpi_throttled gauge",
        ]
        for condition in Condition:
            for when, is_set in (
                ("now", self.throttled.active_now(condition)),
                ("since_boot", self.throttled.occurred_since_boot(condition)),
            ):
                labels = f'condition="{condition.label}",when="{when}"'
                lines.append(f"rpi_throttled{{{labels}}} {int(is_set)}")
        lines += [
            "# HELP rpi_core_voltage_volts SoC core voltage reported by vcgencmd measure_volts.",
            "# TYPE rpi_core_voltage_volts gauge",
            f"rpi_core_voltage_volts {self.core_voltage_volts}",
            "# HELP rpi_vcgencmd_last_success_timestamp_seconds Unix time of the last collection.",
            "# TYPE rpi_vcgencmd_last_success_timestamp_seconds gauge",
            f"rpi_vcgencmd_last_success_timestamp_seconds {self.collected_at_s}",
        ]
        return "\n".join(lines) + "\n"


def collect(vcgencmd: Path) -> Snapshot:
    """Read the firmware state through the given ``vcgencmd`` executable."""

    def run(*args: str) -> str:
        return subprocess.run(  # noqa: S603 - the executable is an absolute path given by the unit
            [str(vcgencmd), *args], check=True, capture_output=True, text=True, timeout=10
        ).stdout

    return Snapshot(
        throttled=ThrottledFlags.parse(run("get_throttled")),
        core_voltage_volts=parse_core_voltage(run("measure_volts", "core")),
        collected_at_s=time.time(),
    )


def write_atomically(target: Path, text: str) -> None:
    """Replace ``target`` in one step so node_exporter never reads a partial file."""
    with tempfile.NamedTemporaryFile(
        "w", dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False
    ) as staging:
        staging.write(text)
    staging_path = Path(staging.name)
    staging_path.chmod(0o644)
    staging_path.replace(target)


def main(argv: list[str] | None = None) -> int:
    """Collect once and write the metrics file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("/var/lib/prometheus/node-exporter")
    )
    parser.add_argument("--vcgencmd", type=Path, default=Path("/usr/bin/vcgencmd"))
    args = parser.parse_args(argv)
    try:
        snapshot = collect(args.vcgencmd)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"rpi_vcgencmd: {error}", file=sys.stderr)
        return 1
    write_atomically(args.output_dir / "rpi_vcgencmd.prom", snapshot.to_exposition())
    return 0


if __name__ == "__main__":
    sys.exit(main())
