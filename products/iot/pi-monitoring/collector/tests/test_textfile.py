from pathlib import Path

from textfile import write_atomically


def test_write_atomically_leaves_only_the_target(tmp_path: Path) -> None:
    target = tmp_path / "rpi_vcgencmd.prom"
    target.write_text("old\n")

    write_atomically(target, "new\n")

    assert target.read_text() == "new\n"
    assert [path.name for path in tmp_path.iterdir()] == [target.name]
    assert target.stat().st_mode & 0o777 == 0o644
