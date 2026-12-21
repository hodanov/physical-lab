import io
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from outdoor_weather import Conditions, Location, fetch_conditions, main

_PAYLOAD: dict[str, Any] = {
    "latitude": 35.7,
    "longitude": 139.75,
    "current_units": {"time": "unixtime", "temperature_2m": "°C"},
    "current": {
        "time": 1798530300,
        "interval": 900,
        "temperature_2m": 20.0,
        "apparent_temperature": 18.4,
        "relative_humidity_2m": 50,
        "dew_point_2m": 9.3,
        "pressure_msl": 1018.2,
        "surface_pressure": 1015.9,
        "wind_speed_10m": 3.4,
        "wind_gusts_10m": 7.1,
        "wind_direction_10m": 315,
        "precipitation": 0.0,
        "cloud_cover": 25,
        "weather_code": 1,
    },
}


class _FakeResponse(io.BytesIO):
    def __enter__(self) -> "_FakeResponse":
        return self


def _serve(monkeypatch: pytest.MonkeyPatch, body: bytes) -> list[urllib.request.Request]:
    requests: list[urllib.request.Request] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> _FakeResponse:
        assert timeout > 0
        requests.append(request)
        return _FakeResponse(body)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return requests


def _fail(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(*_: object, **__: object) -> _FakeResponse:
        raise urllib.error.URLError("unreachable")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


@pytest.mark.parametrize(("latitude", "longitude"), [(91.0, 0.0), (-90.5, 0.0), (0.0, 180.5)])
def test_location_out_of_range_is_rejected(latitude: float, longitude: float) -> None:
    with pytest.raises(ValueError, match="out of range"):
        Location(latitude, longitude)


def test_request_url_sends_coarse_coordinates_and_fixed_units() -> None:
    url = Location(35.681236, 139.767125).request_url()

    parsed = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert parsed.netloc == "api.open-meteo.com"
    assert query["latitude"] == ["35.68"]
    assert query["longitude"] == ["139.77"]
    assert query["wind_speed_unit"] == ["ms"]
    assert query["timeformat"] == ["unixtime"]
    assert set(query["current"][0].split(",")) == set(_PAYLOAD["current"]) - {"time", "interval"}


def test_parse_reads_every_current_variable() -> None:
    conditions = Conditions.parse(_PAYLOAD, 1798530400.0)

    assert conditions.values["temperature_2m"] == 20.0
    assert conditions.values["weather_code"] == 1.0
    assert len(conditions.values) == len(_PAYLOAD["current"]) - 2
    assert conditions.valid_at_s == 1798530300.0


def test_parse_leaves_out_null_variables() -> None:
    payload = {"current": {**_PAYLOAD["current"], "wind_gusts_10m": None}}

    conditions = Conditions.parse(payload, 0.0)

    assert "wind_gusts_10m" not in conditions.values
    assert "outdoor_wind_gust_meters_per_second" not in conditions.to_exposition()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"current": []},
        {"current": {**_PAYLOAD["current"], "temperature_2m": None}},
        {"current": {**_PAYLOAD["current"], "relative_humidity_2m": "50"}},
        {"current": {**_PAYLOAD["current"], "cloud_cover": True}},
        {"current": {**_PAYLOAD["current"], "time": None}},
    ],
    ids=["no-current", "current-not-object", "no-temperature", "text", "bool", "no-time"],
)
def test_parse_rejects_unusable_responses(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"current|number"):
        Conditions.parse(payload, 0.0)


@pytest.mark.parametrize(
    ("temperature_c", "relative_humidity", "expected_g_per_m3"),
    [(20.0, 50, 8.63), (0.0, 100, 4.85), (30.0, 60, 18.2)],
)
def test_absolute_humidity(
    temperature_c: float, relative_humidity: float, expected_g_per_m3: float
) -> None:
    conditions = Conditions(
        {"temperature_2m": temperature_c, "relative_humidity_2m": relative_humidity}, 0.0, 0.0
    )

    assert conditions.absolute_humidity_g_per_m3 == pytest.approx(expected_g_per_m3, rel=0.01)


def test_exposition_lists_each_value_once() -> None:
    text = Conditions.parse(_PAYLOAD, 1798530400.0).to_exposition()

    assert "outdoor_temperature_celsius 20.0\n" in text
    assert "outdoor_relative_humidity_percent 50.0\n" in text
    assert "outdoor_absolute_humidity_grams_per_cubic_meter 8.6" in text
    assert "outdoor_weather_valid_timestamp_seconds 1798530300.0\n" in text
    assert text.endswith("outdoor_weather_last_success_timestamp_seconds 1798530400.0\n")
    assert text.count("# TYPE ") == len(_PAYLOAD["current"]) - 2 + 3


def test_fetch_conditions_identifies_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _serve(monkeypatch, json.dumps(_PAYLOAD).encode())

    conditions = fetch_conditions(Location(35.68, 139.77))

    assert conditions.values["dew_point_2m"] == 9.3
    assert requests[0].get_header("User-agent") == "physical-lab-pi-monitoring"


def test_main_writes_metrics_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _serve(monkeypatch, json.dumps(_PAYLOAD).encode())

    exit_code = main(
        ["--latitude", "35.68", "--longitude", "139.77", "--output-dir", str(tmp_path)]
    )

    assert exit_code == 0
    assert "outdoor_temperature_celsius 20.0" in (tmp_path / "outdoor_weather.prom").read_text()


@pytest.mark.parametrize("broken", ["network", "not-json", "json-list"])
def test_main_keeps_previous_file_on_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, broken: str
) -> None:
    if broken == "network":
        _fail(monkeypatch)
    else:
        _serve(monkeypatch, b"<html>" if broken == "not-json" else b"[]")
    target = tmp_path / "outdoor_weather.prom"
    target.write_text("previous\n")

    exit_code = main(
        ["--latitude", "35.68", "--longitude", "139.77", "--output-dir", str(tmp_path)]
    )

    assert exit_code == 1
    assert target.read_text() == "previous\n"
