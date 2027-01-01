import contextlib
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import tarfile
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import adguard_home_update
from adguard_home_update import (
    Installation,
    NeedsAttentionError,
    Release,
    ReleaseKey,
    Version,
    answers_dns,
    keeps_answering_dns,
    main,
    newest_major,
    newest_update,
    parse_releases,
)

_NOW = datetime(2030, 6, 30, tzinfo=UTC)
_V102 = Version(1, 0, 2)
_CONFIG = "schema_version: 35\n"


def _release(tag: str, age_days: float) -> Release:
    return Release(Version.parse(tag), _NOW - timedelta(days=age_days))


def _entry(tag: str, age_days: float = 30, **overrides: object) -> dict[str, object]:
    published_at = datetime.now(UTC) - timedelta(days=age_days)
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "published_at": published_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        **overrides,
    }


@pytest.mark.parametrize("tag", ["1.0.3", "v1.0", "v1.1.0-b.3", "v1.0.3\n", "../v1.0.3", "v1.0.٣"])
def test_only_stable_tags_are_versions(tag: str) -> None:
    with pytest.raises(ValueError, match="not a stable version tag"):
        Version.parse(tag)


def test_versions_compare_as_numbers() -> None:
    assert Version.parse("v1.0.10") > Version.parse("v1.0.9")
    assert str(Version.parse("v1.0.10")) == "v1.0.10"


def test_parse_releases_leaves_out_drafts_and_prereleases() -> None:
    payload = [
        _entry("v1.1.0-b.3", prerelease=True),
        _entry("v1.1.0-b.2"),
        _entry("v1.0.5", draft=True),
        _entry("v1.0.4", prerelease=True),
        _entry("v1.0.3"),
    ]

    assert [release.version for release in parse_releases(payload)] == [Version(1, 0, 3)]


@pytest.mark.parametrize("payload", [{"message": "rate limited"}, ["v1.0.3"]])
def test_parse_releases_rejects_other_responses(payload: object) -> None:
    with pytest.raises(ValueError, match="not a JSON"):
        parse_releases(payload)


@pytest.mark.parametrize(
    ("releases", "expected"),
    [
        ([("v1.0.2", 40)], None),
        ([("v1.0.3", 2.9)], None),
        ([("v1.0.3", 3)], "v1.0.3"),
        ([("v1.0.4", 1), ("v1.0.3", 9)], "v1.0.3"),
        ([("v1.0.3", 9), ("v1.0.4", 4)], "v1.0.4"),
        ([("v1.1.0", 13), ("v1.0.3", 20)], "v1.0.3"),
        ([("v1.1.0", 14), ("v1.0.3", 20)], "v1.1.0"),
        ([("v2.0.0", 90)], None),
        ([("v1.0.1", 50)], None),
    ],
)
def test_newest_update(releases: list[tuple[str, float]], expected: str | None) -> None:
    update = newest_update([_release(*release) for release in releases], _V102, _NOW)

    assert update == (None if expected is None else Version.parse(expected))


def test_newest_major_waits_until_the_release_settles() -> None:
    assert newest_major([_release("v2.0.0", 13)], _V102, _NOW) is None
    assert newest_major([_release("v2.0.0", 14)], _V102, _NOW) == Version(2, 0, 0)


@dataclass(frozen=True, slots=True)
class _Signer:
    home: Path
    fingerprint: str
    clock: tuple[str, ...] = ()

    @classmethod
    def create(cls, home: Path, *, expired: bool = False) -> "_Signer":
        home.mkdir(mode=0o700)
        clock = ("--faked-system-time", "20200101T000000") if expired else ()
        lifetime = "1d" if expired else "never"
        signer = cls(home, "", clock)
        signer.gpg(
            *("--pinentry-mode", "loopback", "--passphrase", ""),
            *("--quick-generate-key", "Test <test@example.com>", "ed25519", "sign", lifetime),
        )
        listing = signer.gpg("--with-colons", "--list-keys").decode()
        fingerprint = next(line for line in listing.splitlines() if line.startswith("fpr:"))
        return cls(home, fingerprint.split(":")[9], clock)

    def gpg(self, *args: str) -> bytes:
        command = ["/usr/bin/gpg", "--homedir", str(self.home), "--batch", *self.clock, *args]
        return subprocess.run(command, check=True, capture_output=True).stdout  # noqa: S603 - fixed gpg call

    def sign(self, path: Path) -> bytes:
        return self.gpg("--output", "-", "--detach-sign", str(path))

    def export_key(self, target: Path) -> ReleaseKey:
        target.write_bytes(self.gpg("--armor", "--export"))
        return ReleaseKey(target, frozenset({self.fingerprint}))


@pytest.fixture(scope="session")
def signer(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Signer]:
    with _temporary_signer(tmp_path_factory.mktemp("gpg")) as created:
        yield created


@contextlib.contextmanager
def _temporary_signer(directory: Path, *, expired: bool = False) -> Iterator[_Signer]:
    created = _Signer.create(directory / "home", expired=expired)
    yield created
    subprocess.run(  # noqa: S603 - fixed executable
        ["/usr/bin/gpgconf", "--homedir", str(created.home), "--kill", "gpg-agent"], check=False
    )


def _archive(signer: _Signer, scratch: Path, reported: str, *, tampered: bool = False) -> bytes:
    binary = scratch / "signed-binary"
    binary.write_text(f"#!/bin/sh\necho 'AdGuard Home, version {reported}'\n")
    members = {"AdGuardHome.sig": signer.sign(binary)}
    if tampered:
        binary.write_text("#!/bin/sh\necho tampered\n")
    members["AdGuardHome"] = binary.read_bytes()
    members["README.md"] = b"not installed\n"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in members.items():
            entry = tarfile.TarInfo(f"./AdGuardHome/{name}")
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    return buffer.getvalue()


@dataclass(slots=True)
class _Pi:
    """An installation in a temporary directory with GitHub, systemd, and DNS replaced."""

    root: Path
    signer: _Signer
    monkeypatch: pytest.MonkeyPatch
    broken: set[str] = field(default_factory=set)
    responses: dict[str, bytes] = field(default_factory=dict)
    actions: list[str] = field(default_factory=list)
    running: str = ""

    def __post_init__(self) -> None:
        for directory in (self.install_dir, self.config_file.parent):
            directory.mkdir()
        self.signer.export_key(self.root / "release-key.asc")
        self.monkeypatch.setattr(urllib.request, "urlopen", self._urlopen)
        self.monkeypatch.setattr(adguard_home_update, "_control_service", self._control_service)
        self.monkeypatch.setattr(
            adguard_home_update, "keeps_answering_dns", lambda _: self.running not in self.broken
        )
        self.monkeypatch.setattr("platform.machine", lambda: "aarch64")

    @property
    def install_dir(self) -> Path:
        return self.root / "opt"

    @property
    def config_file(self) -> Path:
        return self.root / "var" / "AdGuardHome.yaml"

    @property
    def current(self) -> str:
        return (self.install_dir / "current").resolve().name

    @property
    def releases(self) -> set[str]:
        return {path.name for path in self.install_dir.glob("v*")}

    def publish(self, tag: str, *, age_days: float = 30, **archive: Any) -> None:
        listing_url = "https://api.github.com/repos/AdguardTeam/AdGuardHome/releases?per_page=30"
        listing = json.loads(self.responses.get(listing_url, b"[]"))
        self.responses[listing_url] = json.dumps([_entry(tag, age_days), *listing]).encode()
        archive_url = (
            "https://github.com/AdguardTeam/AdGuardHome/releases/download/"
            f"{tag}/AdGuardHome_linux_arm64.tar.gz"
        )
        content = _archive(self.signer, self.root, **{"reported": tag, **archive})
        self.responses[archive_url] = content

    def install(self, tag: str) -> None:
        self.publish(tag)
        assert self.run("--to", tag) == 0
        self.config_file.write_text(_CONFIG)
        self.running = tag

    def run(self, *args: str) -> int:
        return main(
            [
                f"--install-dir={self.install_dir}",
                f"--config-file={self.config_file}",
                f"--release-key={self.root / 'release-key.asc'}",
                f"--fingerprint={self.signer.fingerprint}",
                "--dns-server=127.0.0.1",
                *args,
            ]
        )

    def _urlopen(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        assert timeout > 0
        if request.full_url not in self.responses:
            raise urllib.error.URLError("unreachable")
        return io.BytesIO(self.responses[request.full_url])

    def _control_service(self, action: str) -> None:
        self.actions.append(action)
        if action == "stop":
            self.running = ""
            return
        self.running = self.current
        self.config_file.write_text(f"{_CONFIG}rewritten_by: {self.current}\n")


@pytest.fixture
def pi(tmp_path: Path, signer: _Signer, monkeypatch: pytest.MonkeyPatch) -> _Pi:
    return _Pi(tmp_path, signer, monkeypatch)


def test_first_install_links_the_release_and_leaves_the_service_alone(pi: _Pi) -> None:
    pi.publish("v1.0.2")

    assert pi.run("--to", "v1.0.2") == 0

    assert pi.current == "v1.0.2"
    assert os.access(pi.install_dir / "current/AdGuardHome", os.X_OK)
    assert pi.actions == []


def test_update_before_the_first_install_needs_a_person(pi: _Pi) -> None:
    assert pi.run() == 2


def test_update_installs_the_newest_release_and_keeps_one_to_go_back_to(pi: _Pi) -> None:
    pi.install("v1.0.1")
    pi.publish("v1.0.2")
    assert pi.run() == 0
    pi.publish("v1.0.3")

    assert pi.run() == 0

    assert pi.running == "v1.0.3"
    assert pi.releases == {"v1.0.2", "v1.0.3"}
    assert not list(pi.install_dir.glob(".staging-*"))


def test_update_backs_up_the_configuration_privately(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3")

    pi.run()

    backup = pi.install_dir / "v1.0.2/AdGuardHome.yaml"
    assert backup.read_text() == _CONFIG
    assert backup.stat().st_mode & 0o777 == 0o600


def test_nothing_changes_when_up_to_date(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3", age_days=1)

    assert pi.run() == 0

    assert pi.running == "v1.0.2"
    assert pi.actions == []


def test_release_without_a_dns_answer_is_rolled_back_with_its_configuration(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3")
    pi.broken = {"v1.0.3"}
    config_when_started: list[str] = []
    control_service: Callable[[str], None] = pi._control_service

    def watch_service(action: str) -> None:
        config_when_started.append(pi.config_file.read_text())
        control_service(action)

    pi.monkeypatch.setattr(adguard_home_update, "_control_service", watch_service)

    assert pi.run() == 2

    assert pi.running == "v1.0.2"
    assert pi.actions == ["restart", "stop", "start"]
    assert config_when_started[-1] == _CONFIG


def test_rolled_back_release_is_held_until_a_newer_one(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3")
    pi.broken = {"v1.0.3"}
    pi.run()
    pi.actions.clear()

    assert pi.run() == 2
    assert pi.actions == []

    pi.publish("v1.0.4")
    assert pi.run() == 0
    assert pi.running == "v1.0.4"


def test_release_is_not_held_when_the_previous_one_does_not_answer_either(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3")
    answers = iter([True, False, False])
    pi.monkeypatch.setattr(adguard_home_update, "keeps_answering_dns", lambda _: next(answers))

    assert pi.run() == 1

    assert pi.current == "v1.0.2"
    assert not (pi.install_dir / "held-version").exists()


def test_nothing_changes_while_dns_is_already_down(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3")
    pi.broken = {"v1.0.2"}

    assert pi.run() == 1
    assert pi.actions == []


def test_unreachable_github_can_be_retried(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.responses.clear()

    assert pi.run() == 1


def test_new_major_version_waits_for_a_person(pi: _Pi, capsys: pytest.CaptureFixture[str]) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3")
    pi.publish("v2.0.0")

    assert pi.run() == 2
    assert pi.running == "v1.0.3"
    assert "v2.0.0 is a new major version" in capsys.readouterr().err

    assert pi.run("--to", "v2.0.0") == 0
    assert pi.running == "v2.0.0"


def test_a_given_version_must_be_newer(pi: _Pi) -> None:
    pi.install("v1.0.2")

    assert pi.run("--to", "v1.0.2") == 2


@pytest.mark.parametrize(
    "archive",
    [{"tampered": True}, {"reported": "v1.0.1"}, {"reported": "v1.0.3-b.1"}],
    ids=["tampered", "older-binary", "pre-release-binary"],
)
def test_untrusted_binary_is_never_installed(pi: _Pi, archive: dict[str, Any]) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3", **archive)

    assert pi.run() == 2

    assert pi.running == "v1.0.2"
    assert pi.releases == {"v1.0.2"}
    assert pi.actions == []


def test_archive_without_a_signature_is_rejected(pi: _Pi) -> None:
    pi.install("v1.0.2")
    pi.publish("v1.0.3")
    empty = io.BytesIO()
    tarfile.open(fileobj=empty, mode="w:gz").close()
    url = next(url for url in pi.responses if "v1.0.3" in url)
    pi.responses[url] = empty.getvalue()

    assert pi.run() == 2
    assert pi.releases == {"v1.0.2"}


def test_unknown_cpu_needs_a_person(pi: _Pi) -> None:
    pi.publish("v1.0.2")
    pi.monkeypatch.setattr("platform.machine", lambda: "riscv64")

    assert pi.run("--to", "v1.0.2") == 2


def test_signature_from_another_key_is_rejected(tmp_path: Path, signer: _Signer) -> None:
    signed = tmp_path / "AdGuardHome"
    signed.write_text("binary")
    signature = tmp_path / "AdGuardHome.sig"
    signature.write_bytes(signer.sign(signed))
    exported = signer.export_key(tmp_path / "key.asc")

    exported.check_signature(signed, signature)
    with pytest.raises(NeedsAttentionError, match="no good signature"):
        ReleaseKey(exported.path, frozenset({"0" * 40})).check_signature(signed, signature)


def test_signature_from_an_expired_key_is_rejected(tmp_path: Path) -> None:
    signed = tmp_path / "AdGuardHome"
    signed.write_text("binary")
    signature = tmp_path / "AdGuardHome.sig"
    with _temporary_signer(tmp_path, expired=True) as signer:
        signature.write_bytes(signer.sign(signed))
        expired = signer.export_key(tmp_path / "key.asc")

    with pytest.raises(NeedsAttentionError, match="no good signature"):
        expired.check_signature(signed, signature)


def test_configuration_symlink_is_not_followed(tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text("root only")
    config_file = tmp_path / "AdGuardHome.yaml"
    config_file.symlink_to(secret)
    installation = Installation(tmp_path, config_file)
    (tmp_path / "v1.0.2").mkdir()

    with pytest.raises(OSError, match="symbolic link"):
        installation.back_up_config(_V102)

    (tmp_path / "v1.0.2/AdGuardHome.yaml").write_text(_CONFIG)
    installation.restore_config(_V102)
    assert secret.read_text() == "root only"
    assert config_file.read_text() == _CONFIG
    assert not config_file.is_symlink()


def test_configuration_must_be_a_regular_file(tmp_path: Path) -> None:
    config_file = tmp_path / "AdGuardHome.yaml"
    os.mkfifo(config_file)

    with pytest.raises(NeedsAttentionError, match="not a regular file"):
        Installation(tmp_path, config_file).back_up_config(_V102)


class _FakeDnsSocket:
    def __init__(self, flags: int, answer_count: int, *, same_id: bool) -> None:
        self._flags = flags
        self._answer_count = answer_count
        self._same_id = same_id
        self._query = b""

    def __enter__(self) -> "_FakeDnsSocket":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def settimeout(self, timeout_s: float) -> None:
        assert timeout_s > 0

    def connect(self, address: tuple[str, int]) -> None:
        assert address == ("127.0.0.1", 53)

    def send(self, query: bytes) -> None:
        assert query[12:] == b"\x07example\x03com\x00\x00\x01\x00\x01"
        self._query = query

    def recv(self, _: int) -> bytes:
        (query_id,) = struct.unpack_from("!H", self._query)
        reply_id = query_id if self._same_id else query_id ^ 1
        return struct.pack("!6H", reply_id, self._flags, 1, self._answer_count, 0, 0)


@pytest.mark.parametrize(
    ("flags", "answer_count", "same_id", "expected"),
    [
        (0x8180, 1, True, True),
        (0x8182, 0, True, False),
        (0x8180, 0, True, False),
        (0x8180, 1, False, False),
    ],
    ids=["answer", "servfail", "empty", "other-query"],
)
def test_answers_dns(
    monkeypatch: pytest.MonkeyPatch, flags: int, answer_count: int, same_id: bool, expected: bool
) -> None:
    fake = _FakeDnsSocket(flags, answer_count, same_id=same_id)
    monkeypatch.setattr(socket, "socket", lambda *_: fake)

    assert answers_dns("127.0.0.1") is expected


def test_silent_server_does_not_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object) -> socket.socket:
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "socket", refuse)

    assert not answers_dns("::1")


@pytest.mark.parametrize(
    ("answers", "expected"),
    [([True, True, True], True), ([False, True, False, True, True, True], True), ([False], False)],
    ids=["steady", "settles", "never"],
)
def test_keeps_answering_dns(
    monkeypatch: pytest.MonkeyPatch, answers: list[bool], expected: bool
) -> None:
    clock_s = 0.0
    replies = iter(answers)

    def sleep(seconds: float) -> None:
        nonlocal clock_s
        clock_s += seconds

    monkeypatch.setattr("time.sleep", sleep)
    monkeypatch.setattr("time.monotonic", lambda: clock_s)
    monkeypatch.setattr(adguard_home_update, "answers_dns", lambda _: next(replies, False))

    assert keeps_answering_dns(["127.0.0.1"]) is expected


@pytest.fixture(autouse=True)
def _require_gpg() -> None:
    if shutil.which("gpg") is None:
        pytest.skip("gpg is not installed")
