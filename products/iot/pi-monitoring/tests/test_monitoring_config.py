import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from apt_periodic import LastSuccesses, Step
from outdoor_weather import Conditions, Location
from rpi_vcgencmd import Snapshot, ThrottledFlags

_ROOT = Path(__file__).resolve().parents[1]
_DASHBOARDS = sorted((_ROOT / "grafana/dashboards").glob("*.json"))
_DATASOURCE = _ROOT / "grafana/provisioning/datasources/pi-monitoring.yml"
_RULES = sorted((_ROOT / "prometheus/rules").glob("*.yml"))
_AIRMON_METRICS = _ROOT.parents[0] / "air-monitor/software/cmd/airmon/metrics.go"


def _dashboard(path: Path) -> dict[str, Any]:
    dashboard: dict[str, Any] = json.loads(path.read_text())
    return dashboard


def _data_panels(path: Path) -> list[dict[str, Any]]:
    return [panel for panel in _dashboard(path)["panels"] if panel["type"] != "row"]


def _provisioned_datasource_uid() -> str:
    match = re.search(r"^\s+uid:\s*(\S+)\s*$", _DATASOURCE.read_text(), re.MULTILINE)
    assert match is not None
    return match.group(1)


def _collector_metric_names() -> set[str]:
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(Location(0.0, 0.0).request_url()).query)
    every_variable = dict.fromkeys(query["current"][0].split(","), 1.0)
    expositions = (
        Snapshot(ThrottledFlags(0), 1.2, 0.0).to_exposition(),
        Conditions.parse({"current": {**every_variable, "time": 0}}, 0.0).to_exposition(),
        LastSuccesses(dict.fromkeys(Step, 0.0)).to_exposition(),
    )
    collector_names = {
        name
        for exposition in expositions
        for name in re.findall(r"^(?!#)(\w+)", exposition, re.MULTILINE)
    }
    return collector_names | _airmon_metric_names()


def _airmon_metric_names() -> set[str]:
    """Metric names that the air monitor's airmon serves, read from its Go source."""
    names = set(
        re.findall(r'^\s+metric\w+\s*=\s*"(air_\w+)"', _AIRMON_METRICS.read_text(), re.MULTILINE)
    )
    assert names, f"no metric constants found in {_AIRMON_METRICS}"
    return names


@pytest.fixture(params=_DASHBOARDS, ids=lambda path: path.name)
def dashboard_path(request: pytest.FixtureRequest) -> Path:
    path: Path = request.param
    return path


def test_dashboard_uids_are_unique() -> None:
    uids = [_dashboard(path)["uid"] for path in _DASHBOARDS]

    assert len(uids) == len(set(uids))


def test_panels_use_the_provisioned_datasource(dashboard_path: Path) -> None:
    uid = _provisioned_datasource_uid()

    for panel in _data_panels(dashboard_path):
        assert panel["datasource"]["uid"] == uid, panel["title"]
        assert all(target["datasource"]["uid"] == uid for target in panel["targets"])


def test_panel_ids_are_unique(dashboard_path: Path) -> None:
    ids = [panel["id"] for panel in _dashboard(dashboard_path)["panels"]]

    assert len(ids) == len(set(ids))


def test_panels_do_not_overlap(dashboard_path: Path) -> None:
    cells: set[tuple[int, int]] = set()
    for panel in _dashboard(dashboard_path)["panels"]:
        grid = panel["gridPos"]
        assert grid["x"] + grid["w"] <= 24, panel["title"]
        panel_cells = {
            (x, y)
            for x in range(grid["x"], grid["x"] + grid["w"])
            for y in range(grid["y"], grid["y"] + grid["h"])
        }
        assert not cells & panel_cells, panel["title"]
        cells |= panel_cells


def test_every_target_has_a_query(dashboard_path: Path) -> None:
    for panel in _data_panels(dashboard_path):
        assert panel["targets"], panel["title"]
        assert all(target["expr"].strip() for target in panel["targets"]), panel["title"]


@pytest.mark.parametrize("path", [*_DASHBOARDS, *_RULES], ids=lambda path: path.name)
def test_collector_metrics_exist(path: Path) -> None:
    used = set(re.findall(r"\b((?:rpi|outdoor|air)_[a-z0-9_]+)", path.read_text()))

    assert used
    assert used <= _collector_metric_names()
