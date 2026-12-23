#!/usr/bin/python3
"""Write outdoor weather for the node_exporter textfile collector.

Fetches the current conditions for one location from the Open-Meteo forecast API, pinned to the
Japan Meteorological Agency models, and atomically replaces ``outdoor_weather.prom`` in the
textfile directory. Weather data by Open-Meteo.com, licensed under CC BY 4.0.
"""

import argparse
import http.client
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from textfile import write_atomically


@dataclass(frozen=True, slots=True)
class _Gauge:
    variable: str
    metric: str
    help: str


_GAUGES = (
    _Gauge("temperature_2m", "outdoor_temperature_celsius", "Air temperature 2 m above ground."),
    _Gauge(
        "apparent_temperature",
        "outdoor_apparent_temperature_celsius",
        "Feels-like temperature from wind, humidity, and sun.",
    ),
    _Gauge(
        "relative_humidity_2m",
        "outdoor_relative_humidity_percent",
        "Relative humidity 2 m above ground.",
    ),
    _Gauge("dew_point_2m", "outdoor_dew_point_celsius", "Dew point 2 m above ground."),
    _Gauge(
        "pressure_msl",
        "outdoor_sea_level_pressure_hectopascals",
        "Air pressure reduced to mean sea level.",
    ),
    _Gauge(
        "surface_pressure",
        "outdoor_surface_pressure_hectopascals",
        "Air pressure at the surface.",
    ),
    _Gauge(
        "wind_speed_10m",
        "outdoor_wind_speed_meters_per_second",
        "Wind speed 10 m above ground.",
    ),
    _Gauge(
        "wind_gusts_10m",
        "outdoor_wind_gust_meters_per_second",
        "Wind gusts 10 m above ground.",
    ),
    _Gauge(
        "wind_direction_10m",
        "outdoor_wind_direction_degrees",
        "Direction the wind blows from, clockwise from north.",
    ),
    _Gauge(
        "precipitation",
        "outdoor_precipitation_millimeters",
        "Rain, showers, and snow over the preceding interval.",
    ),
    _Gauge("cloud_cover", "outdoor_cloud_cover_percent", "Total cloud cover."),
    _Gauge("weather_code", "outdoor_weather_code", "WMO weather interpretation code."),
)

# JMA MSM (about 5 km over Japan) with JMA GSM beyond it. The JMA models have no wind gusts, so
# Open-Meteo may send wind_gusts_10m as null; parse() leaves null variables out.
_MODEL = "jma_seamless"


@dataclass(frozen=True, slots=True)
class Location:
    """Where the weather is read for, in decimal degrees."""

    latitude: float
    longitude: float

    def __post_init__(self) -> None:
        if not -90 <= self.latitude <= 90:  # noqa: PLR2004 - the latitude range itself
            raise ValueError(f"latitude out of range: {self.latitude}")
        if not -180 <= self.longitude <= 180:  # noqa: PLR2004 - the longitude range itself
            raise ValueError(f"longitude out of range: {self.longitude}")

    def request_url(self) -> str:
        """The Open-Meteo URL for the JMA current conditions, sending the location to 0.1 degree."""
        query = urllib.parse.urlencode(
            {
                "latitude": f"{self.latitude:.1f}",
                "longitude": f"{self.longitude:.1f}",
                "current": ",".join(gauge.variable for gauge in _GAUGES),
                "models": _MODEL,
                "wind_speed_unit": "ms",
                "timeformat": "unixtime",
                "timezone": "GMT",
            }
        )
        return f"https://api.open-meteo.com/v1/forecast?{query}"


@dataclass(frozen=True, slots=True)
class Conditions:
    """One set of current conditions, rendered in the Prometheus text format."""

    values: Mapping[str, float]
    valid_at_s: float
    collected_at_s: float

    def __post_init__(self) -> None:
        missing = {"temperature_2m", "relative_humidity_2m"} - self.values.keys()
        if missing:
            raise ValueError(f"current conditions lack {', '.join(sorted(missing))}")

    @classmethod
    def parse(cls, payload: Mapping[str, Any], collected_at_s: float) -> Self:
        """Read the ``current`` block of an Open-Meteo response, leaving out null variables."""
        current = payload.get("current")
        if not isinstance(current, Mapping):
            raise ValueError("response has no current block")
        values: dict[str, float] = {}
        for gauge in _GAUGES:
            value = current.get(gauge.variable)
            if value is None:
                continue
            values[gauge.variable] = _as_number(gauge.variable, value)
        return cls(values, _as_number("time", current.get("time")), collected_at_s)

    @property
    def absolute_humidity_g_per_m3(self) -> float:
        """Water vapour per cubic metre of air, from temperature and relative humidity (Magnus)."""
        temperature_c = self.values["temperature_2m"]
        relative_humidity = self.values["relative_humidity_2m"] / 100
        saturation_hpa = 6.112 * math.exp(17.62 * temperature_c / (243.12 + temperature_c))
        water_vapour_gas_constant_j_per_kg_k = 461.5
        vapour_pa = relative_humidity * saturation_hpa * 100
        kelvin = temperature_c + 273.15
        return vapour_pa / (water_vapour_gas_constant_j_per_kg_k * kelvin) * 1000

    def to_exposition(self) -> str:
        """Render the conditions as a textfile-collector ``.prom`` document."""
        samples = [
            (gauge.metric, gauge.help, self.values[gauge.variable])
            for gauge in _GAUGES
            if gauge.variable in self.values
        ]
        samples += [
            (
                "outdoor_absolute_humidity_grams_per_cubic_meter",
                "Water vapour per cubic metre of air, from temperature and humidity.",
                round(self.absolute_humidity_g_per_m3, 3),
            ),
            (
                "outdoor_weather_valid_timestamp_seconds",
                "Unix time the Open-Meteo values are valid for.",
                self.valid_at_s,
            ),
            (
                "outdoor_weather_last_success_timestamp_seconds",
                "Unix time of the last successful collection.",
                self.collected_at_s,
            ),
        ]
        lines: list[str] = []
        for metric, help_text, value in samples:
            lines += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge", f"{metric} {value}"]
        return "\n".join(lines) + "\n"


def _as_number(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} is not a number: {value!r}")
    return float(value)


def fetch_conditions(location: Location) -> Conditions:
    """Ask Open-Meteo for the current conditions at the location."""
    request = urllib.request.Request(  # noqa: S310 - request_url always builds an https URL
        location.request_url(), headers={"User-Agent": "physical-lab-pi-monitoring"}
    )
    max_response_bytes = 64 * 1024
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - same https URL
        body = response.read(max_response_bytes)
    payload = json.loads(body)
    if not isinstance(payload, Mapping):
        raise ValueError("response is not a JSON object")
    return Conditions.parse(payload, time.time())


def main(argv: list[str] | None = None) -> int:
    """Collect once and write the metrics file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latitude", type=float, required=True)
    parser.add_argument("--longitude", type=float, required=True)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("/var/lib/prometheus/node-exporter")
    )
    args = parser.parse_args(argv)
    try:
        conditions = fetch_conditions(Location(args.latitude, args.longitude))
    except (OSError, http.client.HTTPException, ValueError) as error:
        print(f"outdoor_weather: {error}", file=sys.stderr)
        return 1
    write_atomically(args.output_dir / "outdoor_weather.prom", conditions.to_exposition())
    return 0


if __name__ == "__main__":
    sys.exit(main())
