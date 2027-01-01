import re
from pathlib import Path

_ROLE = Path(__file__).resolve().parents[1] / "ansible/roles/apt_collector"
_TASKS = (_ROLE / "tasks/main.yml").read_text()


def test_daily_update_reads_the_setting_that_the_role_installs() -> None:
    override = (_ROLE / "templates/apt-daily-override.conf.j2").read_text()
    setting = (_ROLE / "templates/apt-daily.conf.j2").read_text()
    config_path = re.search(r"^Environment=APT_CONFIG=(\S+)$", override, re.MULTILINE)

    assert config_path is not None
    assert f"src: apt-daily.conf.j2\n    dest: {config_path.group(1)}\n" in _TASKS
    assert 'APT::Update::Error-Mode "any";' in setting


def test_error_mode_stays_out_of_the_system_wide_apt_configuration() -> None:
    assert "/etc/apt/" not in _TASKS
