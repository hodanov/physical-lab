#!/usr/bin/python3
"""Write when apt's daily jobs last succeeded for the node_exporter textfile collector.

Debian's ``apt.systemd.daily`` touches a stamp file after each step that succeeded and hides a
failure from systemd, so the age of a stamp is what shows that automatic updates stopped.
"""

import argparse
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Self

from textfile import write_atomically


class Step(Enum):
    """A step of the automatic updates, valued by the stamp file that marks its success."""

    UPDATE = "update-stamp"
    UPGRADE = "upgrade-stamp"

    @property
    def label(self) -> str:
        """The value used for the ``step`` metric label."""
        return self.name.lower()


@dataclass(frozen=True, slots=True)
class LastSuccesses:
    """When each step last succeeded; a step that never did is left out."""

    timestamps_s: Mapping[Step, float]

    @classmethod
    def read(cls, stamp_dir: Path) -> Self:
        """Read the modification times of the stamp files."""
        timestamps_s: dict[Step, float] = {}
        for step in Step:
            try:
                timestamps_s[step] = (stamp_dir / step.value).stat().st_mtime
            except FileNotFoundError:
                continue
        return cls(timestamps_s)

    def to_exposition(self) -> str:
        """Render the timestamps as a textfile-collector ``.prom`` document."""
        metric = "rpi_apt_last_success_timestamp_seconds"
        lines = [
            f"# HELP {metric} Unix time an automatic update step last succeeded.",
            f"# TYPE {metric} gauge",
            *(
                f'{metric}{{step="{step.label}"}} {timestamp_s}'
                for step, timestamp_s in self.timestamps_s.items()
            ),
        ]
        return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Collect once and write the metrics file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("/run/pi-monitoring-textfile"))
    parser.add_argument("--stamp-dir", type=Path, default=Path("/var/lib/apt/periodic"))
    args = parser.parse_args(argv)
    try:
        last_successes = LastSuccesses.read(args.stamp_dir)
    except OSError as error:
        print(f"apt_periodic: {error}", file=sys.stderr)
        return 1
    write_atomically(args.output_dir / "apt_periodic.prom", last_successes.to_exposition())
    return 0


if __name__ == "__main__":
    sys.exit(main())
