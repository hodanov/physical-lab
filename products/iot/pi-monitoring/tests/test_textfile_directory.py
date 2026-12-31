import re
from pathlib import Path

import pytest

_ANSIBLE = Path(__file__).resolve().parents[1] / "ansible"
_GROUP_VARS = (_ANSIBLE / "group_vars/pi_monitoring.yml").read_text()
_TMPFILES = (_ANSIBLE / "roles/node_exporter/templates/tmpfiles.conf.j2").read_text()
_COLLECTOR_UNITS = sorted(_ANSIBLE.glob("roles/*/templates/*-textfile.service.j2"))


def test_textfile_directory_is_in_memory() -> None:
    assert re.search(r"^textfile_directory: /run/[\w-]+$", _GROUP_VARS, re.MULTILINE)


def test_textfile_directory_is_made_at_boot_for_the_collectors_user() -> None:
    assert re.search(
        r"^d \{\{ textfile_directory \}\} 0755 prometheus prometheus -$", _TMPFILES, re.MULTILINE
    )


@pytest.mark.parametrize("path", _COLLECTOR_UNITS, ids=lambda path: path.name)
def test_collector_writes_only_to_the_textfile_directory(path: Path) -> None:
    unit = path.read_text()

    assert re.search(r"^User=prometheus$", unit, re.MULTILINE)
    assert "--output-dir {{ textfile_directory }}\n" in unit
    assert re.findall(r"^ReadWritePaths=(.+)$", unit, re.MULTILINE) == ["{{ textfile_directory }}"]
