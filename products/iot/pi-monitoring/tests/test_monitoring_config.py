import json
import re
from pathlib import Path
from typing import Any

import pytest

from rpi_vcgencmd import Snapshot, ThrottledFlags

_ROOT = Path(__file__).resolve().parents[1]
_DASHBOARD = _ROOT / "grafana/dashboards/raspberry-pi.json"
_DATASOURCE = _ROOT / "grafana/provisioning/datasources/pi-monitoring.yml"
_RULES = _ROOT / "prometheus/rules/raspberry-pi.yml"


def _dashboard() -> dict[str, Any]:
    dashboard: dict[str, Any] = json.loads(_DASHBOARD.read_text())
    return dashboard


def _data_panels() -> list[dict[str, Any]]:
    return [panel for panel in _dashboard()["panels"] if panel["type"] != "row"]


def _provisioned_datasource_uid() -> str:
    match = re.search(r"^\s+uid:\s*(\S+)\s*$", _DATASOURCE.read_text(), re.MULTILINE)
    assert match is not None
    return match.group(1)


def _collector_metric_names() -> set[str]:
    exposition = Snapshot(ThrottledFlags(0), 1.2, 0.0).to_exposition()
    return set(re.findall(r"^(rpi_\w+)", exposition, re.MULTILINE))


def test_panels_use_the_provisioned_datasource() -> None:
    uid = _provisioned_datasource_uid()

    for panel in _data_panels():
        assert panel["datasource"]["uid"] == uid, panel["title"]
        assert all(target["datasource"]["uid"] == uid for target in panel["targets"])


def test_panel_ids_are_unique() -> None:
    ids = [panel["id"] for panel in _dashboard()["panels"]]

    assert len(ids) == len(set(ids))


def test_panels_do_not_overlap() -> None:
    cells: set[tuple[int, int]] = set()
    for panel in _dashboard()["panels"]:
        grid = panel["gridPos"]
        assert grid["x"] + grid["w"] <= 24, panel["title"]
        panel_cells = {
            (x, y)
            for x in range(grid["x"], grid["x"] + grid["w"])
            for y in range(grid["y"], grid["y"] + grid["h"])
        }
        assert not cells & panel_cells, panel["title"]
        cells |= panel_cells


def test_every_target_has_a_query() -> None:
    for panel in _data_panels():
        assert panel["targets"], panel["title"]
        assert all(target["expr"].strip() for target in panel["targets"]), panel["title"]


@pytest.mark.parametrize("path", [_DASHBOARD, _RULES], ids=lambda path: path.name)
def test_rpi_metrics_come_from_the_collector(path: Path) -> None:
    used = set(re.findall(r"\b(rpi_[a-z_]+)", path.read_text()))

    assert used
    assert used <= _collector_metric_names()
