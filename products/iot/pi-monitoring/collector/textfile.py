"""Shared output step for the node_exporter textfile collectors."""

import tempfile
from pathlib import Path


def write_atomically(target: Path, text: str) -> None:
    """Replace ``target`` in one step so node_exporter never reads a partial file."""
    with tempfile.NamedTemporaryFile(
        "w", dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False
    ) as staging:
        staging.write(text)
    staging_path = Path(staging.name)
    staging_path.chmod(0o644)
    staging_path.replace(target)
