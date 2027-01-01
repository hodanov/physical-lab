#!/usr/bin/python3
"""Keep AdGuard Home on its newest stable release, and go back when a release does not work.

Each run checks that AdGuard Home answers DNS, looks for a newer stable release on GitHub, and
installs it only when the binary carries a good signature from AdGuard's pinned release key.
After the switch it asks AdGuard Home for a name again; without an answer it restores the
previous release together with the configuration that release had, and holds the failed one.

``--to`` installs one given version at once: the first install, or a new major version.

Exit status: 0 when nothing is left to do, 1 for a problem that may pass by itself (the network),
2 when a person has to look.
"""

import argparse
import http.client
import json
import os
import platform
import re
import secrets
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Self

_BINARY = "AdGuardHome"
_SIGNATURE = f"{_BINARY}.sig"


class NeedsAttentionError(Exception):
    """A state that another run cannot fix, so a person has to look."""


@dataclass(frozen=True, slots=True, order=True)
class Version:
    """A stable AdGuard Home version."""

    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, tag: str) -> Self:
        """Parse a stable release tag such as ``v1.0.3``; pre-release tags are rejected."""
        match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag, re.ASCII)
        if match is None:
            raise ValueError(f"not a stable version tag: {tag!r}")
        return cls(*map(int, match.groups()))

    def __str__(self) -> str:
        """The release tag."""
        return f"v{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True, slots=True)
class Release:
    """A stable release and when it was published."""

    version: Version
    published_at: datetime

    def has_settled(self, installed: Version, now: datetime) -> bool:
        """Whether the release has been out long enough for its first bugs to surface."""
        is_patch = (self.version.major, self.version.minor) == (installed.major, installed.minor)
        return now - self.published_at >= timedelta(days=3 if is_patch else 14)


def parse_releases(payload: object) -> list[Release]:
    """Read the stable releases from a GitHub ``/releases`` response."""
    if not isinstance(payload, list):
        raise ValueError("the release list is not a JSON array")
    releases: list[Release] = []
    for entry in payload:
        if not isinstance(entry, Mapping):
            raise ValueError("a release is not a JSON object")
        if entry.get("draft") or entry.get("prerelease"):
            continue
        try:
            version = Version.parse(str(entry.get("tag_name")))
        except ValueError:
            continue
        releases.append(Release(version, datetime.fromisoformat(str(entry.get("published_at")))))
    return releases


def newest_update(releases: Iterable[Release], installed: Version, now: datetime) -> Version | None:
    """The newest settled release of the installed major version, if it is newer."""
    return max(
        (
            release.version
            for release in releases
            if release.version > installed
            and release.version.major == installed.major
            and release.has_settled(installed, now)
        ),
        default=None,
    )


def newest_major(releases: Iterable[Release], installed: Version, now: datetime) -> Version | None:
    """The newest settled release of a later major version, if there is one."""
    return max(
        (
            release.version
            for release in releases
            if release.version.major > installed.major and release.has_settled(installed, now)
        ),
        default=None,
    )


def _open_url(url: str) -> http.client.HTTPResponse:
    request = urllib.request.Request(  # noqa: S310 - every caller passes a fixed https URL
        url, headers={"User-Agent": "physical-lab-pi-monitoring"}
    )
    response: http.client.HTTPResponse = urllib.request.urlopen(  # noqa: S310 - same https URL
        request, timeout=60
    )
    return response


def fetch_releases() -> list[Release]:
    """Ask GitHub for the latest AdGuard Home releases."""
    max_response_bytes = 16 * 1024 * 1024
    with _open_url(
        "https://api.github.com/repos/AdguardTeam/AdGuardHome/releases?per_page=30"
    ) as response:
        payload: Any = json.loads(response.read(max_response_bytes))
    return parse_releases(payload)


@dataclass(frozen=True, slots=True)
class ReleaseKey:
    """AdGuard's public key and the fingerprints it may have."""

    path: Path
    fingerprints: frozenset[str]

    def check_signature(self, signed: Path, signature: Path) -> None:
        """Raise unless the key made a good signature that is neither expired nor revoked."""
        with tempfile.TemporaryDirectory() as home:
            gpg = ["/usr/bin/gpg", "--homedir", home, "--batch", "--status-fd", "1"]
            subprocess.run(  # noqa: S603 - fixed executable, paths chosen by this script
                [*gpg, "--import", str(self.path)], check=True, capture_output=True, timeout=60
            )
            verification = subprocess.run(  # noqa: S603 - same
                [*gpg, "--verify", str(signature), str(signed)],
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
            )
        status = [line.split() for line in verification.stdout.splitlines()]
        keywords = {words[1] for words in status if len(words) > 1}
        signers = {words[-1] for words in status if words[1:2] == ["VALIDSIG"]}
        if (
            verification.returncode != 0
            or "GOODSIG" not in keywords
            or not signers
            or not signers <= self.fingerprints
        ):
            raise NeedsAttentionError(
                f"no good signature from {', '.join(sorted(self.fingerprints))}; "
                f"gpg said: {verification.stderr.strip()}"
            )


def _extract_signed_binary(archive: Path, destination: Path) -> None:
    max_member_bytes = 256 * 1024 * 1024
    wanted = {f"{_BINARY}/{name}": destination / name for name in (_BINARY, _SIGNATURE)}
    with tarfile.open(archive, "r:gz") as members:
        for member in members:
            target = wanted.get(member.name.removeprefix("./"))
            source = members.extractfile(member) if target and member.isfile() else None
            if target is None or source is None:
                continue
            if member.size > max_member_bytes:
                raise NeedsAttentionError(f"{member.name} is too large: {member.size} bytes")
            with target.open("wb") as output:
                shutil.copyfileobj(source, output)
    missing = [name for name, target in wanted.items() if not target.exists()]
    if missing:
        raise NeedsAttentionError(f"the release archive has no {', '.join(missing)}")


def _release_archive_url(version: Version) -> str:
    archs = {"aarch64": "arm64", "armv7l": "armv7", "x86_64": "amd64"}
    machine = platform.machine()
    if machine not in archs:
        raise NeedsAttentionError(f"no AdGuard Home build is known for {machine}")
    return (
        "https://github.com/AdguardTeam/AdGuardHome/releases/download/"
        f"{version}/AdGuardHome_linux_{archs[machine]}.tar.gz"
    )


@dataclass(frozen=True, slots=True)
class Installation:
    """The releases under one root-owned directory, with ``current`` linking to the one in use."""

    directory: Path
    config_file: Path

    @property
    def _current(self) -> Path:
        return self.directory / "current"

    @property
    def _held(self) -> Path:
        return self.directory / "held-version"

    def _config_backup(self, version: Version) -> Path:
        return self.directory / str(version) / self.config_file.name

    def installed_version(self) -> Version | None:
        """The release in use, or None before the first install."""
        if not (self._current / _BINARY).is_file():
            return None
        return Version.parse(self._current.resolve().name)

    def is_held(self, version: Version) -> bool:
        """Whether this release already failed here."""
        return self._held.exists() and self._held.read_text().strip() == str(version)

    def hold(self, version: Version) -> None:
        """Remember that this release failed here, so later runs leave it alone."""
        self._held.write_text(f"{version}\n")

    def add_release(self, version: Version, key: ReleaseKey) -> None:
        """Download a release and keep it once its signature and its own version check out."""
        release_dir = self.directory / str(version)
        if release_dir.exists():
            return
        with tempfile.TemporaryDirectory(dir=self.directory, prefix=".staging-") as scratch:
            staging = Path(scratch)
            archive = staging / "release.tar.gz"
            with _open_url(_release_archive_url(version)) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
            unpacked = staging / str(version)
            unpacked.mkdir()
            _extract_signed_binary(archive, unpacked)
            binary = unpacked / _BINARY
            key.check_signature(binary, unpacked / _SIGNATURE)
            binary.chmod(0o755)
            _check_reported_version(binary, version)
            os.sync()
            unpacked.replace(release_dir)

    def use_release(self, version: Version) -> None:
        """Point ``current`` at a release in one step."""
        link = self.directory / ".current.new"
        link.unlink(missing_ok=True)
        link.symlink_to(self.directory / str(version))
        link.replace(self._current)

    def back_up_config(self, version: Version) -> None:
        """Store the configuration beside the release that can read it."""
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with open(self.config_file, "rb", opener=lambda path, _: os.open(path, flags)) as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise NeedsAttentionError(f"{self.config_file} is not a regular file")
            content = source.read()
        _replace_private_file(self._config_backup(version), content, self.directory.stat())

    def restore_config(self, version: Version) -> None:
        """Put back the configuration stored for a release, owned by the service user."""
        content = self._config_backup(version).read_bytes()
        _replace_private_file(self.config_file, content, self.config_file.parent.stat())

    def remove_releases_except(self, *kept: Version) -> None:
        """Delete every other release to keep the microSD free."""
        kept_names = {str(version) for version in kept}
        for release_dir in self.directory.glob("v*"):
            if release_dir.name not in kept_names:
                shutil.rmtree(release_dir)


# AdGuard signs older and pre-release binaries with the same key, so the signature alone does not
# show that the binary belongs to this tag.
def _check_reported_version(binary: Path, version: Version) -> None:
    reported = subprocess.run(  # noqa: S603 - the binary's signature was just checked
        [str(binary), "--version"], check=True, capture_output=True, text=True, timeout=60
    ).stdout
    if str(version) not in reported.split():
        raise NeedsAttentionError(f"the {version} binary calls itself {reported.strip()!r}")


# The service user owns the configuration directory, so writing through the existing path could
# follow a symlink planted there; replacing the file cannot.
def _replace_private_file(target: Path, content: bytes, owner: os.stat_result) -> None:
    with tempfile.NamedTemporaryFile(
        dir=target.parent, prefix=f".{target.name}.", delete=False
    ) as staging:
        staging.write(content)
        os.fchown(staging.fileno(), owner.st_uid, owner.st_gid)
        staging.flush()
        os.fsync(staging.fileno())
    Path(staging.name).replace(target)


def answers_dns(server: str) -> bool:
    """Whether the server resolves a public name over UDP."""
    query_id = secrets.randbits(16)
    recursion_desired = 0x0100
    labels = b"".join(bytes([len(label)]) + label for label in (b"example", b"com"))
    type_a_class_in = struct.pack("!HH", 1, 1)
    query = struct.pack("!6H", query_id, recursion_desired, 1, 0, 0, 0)
    query += labels + b"\0" + type_a_class_in
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as client:
            client.settimeout(5)
            client.connect((server, 53))
            client.send(query)
            reply = client.recv(4096)
    except OSError:
        return False
    header_format = "!4H"
    if len(reply) < struct.calcsize(header_format):
        return False
    reply_id, flags, _, answer_count = struct.unpack_from(header_format, reply)
    return_code = flags & 0xF
    return bool(reply_id == query_id and return_code == 0 and answer_count > 0)


def keeps_answering_dns(servers: Sequence[str]) -> bool:
    """Whether every server answers several times in a row within two minutes."""
    required_rounds = 3
    deadline_s = time.monotonic() + 120
    rounds = 0
    while rounds < required_rounds:
        if all(answers_dns(server) for server in servers):
            rounds += 1
        elif time.monotonic() > deadline_s:
            return False
        else:
            rounds = 0
        time.sleep(5)
    return True


def _control_service(action: str) -> None:
    subprocess.run(  # noqa: S603 - fixed executable and unit
        ["/usr/bin/systemctl", action, "adguard-home.service"], check=False, timeout=180
    )


def switch_release(
    installation: Installation, installed: Version, target: Version, servers: Sequence[str]
) -> None:
    """Run the target release, or put everything back when it does not answer DNS."""
    installation.back_up_config(installed)
    installation.use_release(target)
    _control_service("restart")
    if keeps_answering_dns(servers):
        installation.remove_releases_except(installed, target)
        print(f"updated AdGuard Home from {installed} to {target}")
        return

    _control_service("stop")
    installation.restore_config(installed)
    installation.use_release(installed)
    _control_service("start")
    if not keeps_answering_dns(servers):
        raise OSError(f"no DNS answer from {target}, nor from {installed} after going back to it")
    installation.hold(target)
    raise NeedsAttentionError(
        f"{target} did not answer DNS, so {installed} is running again; "
        f"{target} is held until a newer release comes out"
    )


def update(installation: Installation, key: ReleaseKey, servers: Sequence[str]) -> None:
    """Move to the newest settled release of the installed major version."""
    installed = installation.installed_version()
    if installed is None:
        raise NeedsAttentionError("AdGuard Home is not installed yet; give a version with --to")
    if not keeps_answering_dns(servers):
        raise OSError(f"{installed} does not answer DNS on {', '.join(servers)}; nothing changed")
    releases = fetch_releases()
    now = datetime.now(UTC)
    target = newest_update(releases, installed, now)
    if target is None:
        print(f"AdGuard Home {installed} is up to date")
    elif installation.is_held(target):
        raise NeedsAttentionError(f"{target} failed here before, so {installed} stays in use")
    else:
        installation.add_release(target, key)
        switch_release(installation, installed, target, servers)
    major = newest_major(releases, installed, now)
    if major is not None:
        raise NeedsAttentionError(
            f"{major} is a new major version; read its release notes, then install it with --to"
        )


def install_version(
    installation: Installation, key: ReleaseKey, servers: Sequence[str], version: Version
) -> None:
    """Install one version now; the first install leaves starting the service to the caller."""
    installed = installation.installed_version()
    if installed is not None and version <= installed:
        raise NeedsAttentionError(f"{version} is not newer than the installed {installed}")
    installation.add_release(version, key)
    if installed is None:
        installation.use_release(version)
        print(f"installed AdGuard Home {version}")
    else:
        switch_release(installation, installed, version, servers)


def main(argv: list[str] | None = None) -> int:
    """Update once."""
    parser = argparse.ArgumentParser(description=__doc__, fromfile_prefix_chars="@")
    parser.add_argument("--install-dir", type=Path, required=True)
    parser.add_argument("--config-file", type=Path, required=True)
    parser.add_argument("--release-key", type=Path, required=True)
    parser.add_argument("--fingerprint", action="append", required=True)
    parser.add_argument("--dns-server", action="append", required=True)
    parser.add_argument("--to", type=Version.parse, metavar="VERSION")
    args = parser.parse_args(argv)
    installation = Installation(args.install_dir, args.config_file)
    key = ReleaseKey(args.release_key, frozenset(args.fingerprint))
    try:
        if args.to is None:
            update(installation, key, args.dns_server)
        else:
            install_version(installation, key, args.dns_server, args.to)
    except NeedsAttentionError as error:
        print(f"adguard_home_update: {error}", file=sys.stderr)
        return 2
    except (
        OSError,
        http.client.HTTPException,
        subprocess.SubprocessError,
        tarfile.TarError,
        ValueError,
    ) as error:
        print(f"adguard_home_update: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
