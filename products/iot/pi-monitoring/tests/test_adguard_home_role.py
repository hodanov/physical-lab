import re
from pathlib import Path

from adguard_home_update import Version

_ROLE = Path(__file__).resolve().parents[1] / "ansible/roles/adguard_home"
_VARS = (_ROLE / "vars/main.yml").read_text()
_UNIT = (_ROLE / "templates/adguard-home.service.j2").read_text()
_CONFIG = (_ROLE / "templates/AdGuardHome.yaml.j2").read_text()
_TASKS = (_ROLE / "tasks/main.yml").read_text()
_UPDATE_UNIT = (_ROLE / "templates/adguard-home-update.service.j2").read_text()
_UPDATE_ARGS = (_ROLE / "templates/update.args.j2").read_text()


def _var(name: str) -> str:
    match = re.search(rf"^{name}:\s*(.+)$", _VARS, re.MULTILINE)
    assert match is not None, name
    return match.group(1).strip()


def test_web_ui_listens_on_loopback_only() -> None:
    assert _var("adguard_home_http_address").startswith("127.0.0.1:")


def test_dns_listens_on_loopback_and_tailnet_only() -> None:
    bind_hosts = _var("adguard_home_bind_hosts")

    assert re.findall(r"'([^']+)'|\b(tailscale_ipv[46])\b", bind_hosts) == [
        ("127.0.0.1", ""),
        ("", "tailscale_ipv4"),
        ("", "tailscale_ipv6"),
    ]


def test_config_takes_listen_addresses_from_the_role() -> None:
    assert "address: {{ adguard_home_http_address }}" in _CONFIG
    assert "{% for host in adguard_home_bind_hosts %}" in _CONFIG
    assert re.search(r"0\.0\.0\.0", _CONFIG) is None


def test_service_runs_unprivileged_without_self_update() -> None:
    assert "--no-check-update" in _UNIT
    assert re.search(r"^User=\{\{ adguard_home_user \}\}$", _UNIT, re.MULTILINE)
    assert re.findall(r"^(?:Ambient|CapabilityBounding)\w*=(.+)$", _UNIT, re.MULTILINE) == [
        "CAP_NET_BIND_SERVICE",
        "CAP_NET_BIND_SERVICE",
    ]


def test_playbook_installs_a_release_only_when_there_is_none() -> None:
    installs = [task for task in _TASKS.split("\n- name: ") if "- --to\n" in task]

    assert len(installs) == 1
    assert 'creates: "{{ adguard_home_install_dir }}/current/AdGuardHome"' in installs[0]


def test_initial_version_is_a_stable_release() -> None:
    initial_version = _var("adguard_home_initial_version")

    assert str(Version.parse(initial_version)) == initial_version


def test_updater_writes_only_to_the_releases_and_the_configuration() -> None:
    assert "ProtectSystem=strict" in _UPDATE_UNIT
    assert re.findall(r"^ReadWritePaths=(.+)$", _UPDATE_UNIT, re.MULTILINE) == [
        "{{ adguard_home_install_dir }} {{ adguard_home_work_dir }}"
    ]


def test_updater_checks_every_listening_address_and_the_pinned_key() -> None:
    assert "{% for host in adguard_home_bind_hosts %}" in _UPDATE_ARGS
    assert "{% for fingerprint in adguard_home_release_key_fingerprints %}" in _UPDATE_ARGS
