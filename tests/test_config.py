from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from helpers import init_clone

from aoast import config
from aoast.errors import AoastError


def test_load_missing_and_init_comment_only(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert config.load(plain) == {}

    clone = init_clone(tmp_path / "clone")
    assert config.load(clone) == {}
    assert config.timezone(clone) is None


def test_load_valid_and_invalid_files(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    cfg = clone / ".aoast" / "config.toml"

    cfg.write_text('timezone = "Europe/Budapest"\nother = "keep"\n', encoding="utf-8")
    assert config.load(clone) == {"timezone": "Europe/Budapest", "other": "keep"}
    assert config.timezone(clone) == ZoneInfo("Europe/Budapest")

    cfg.write_text("timezone = [unclosed\n", encoding="utf-8")
    with pytest.raises(AoastError, match=f"invalid config file {cfg}"):
        config.load(clone)

    cfg.write_bytes(b"\xff")
    with pytest.raises(AoastError, match=f"invalid config file {cfg}"):
        config.load(clone)

    cfg.write_text("timezone = 42\n", encoding="utf-8")
    with pytest.raises(AoastError, match=f"invalid config file {cfg}: 'timezone' must be a string"):
        config.load(clone)


def test_set_value_exact_text_and_keeps_other_keys(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    cfg = clone / ".aoast" / "config.toml"
    cfg.write_text('# comment\nz_other = "val"\n', encoding="utf-8")

    config.set_value(clone, "timezone", "Europe/Budapest")
    assert cfg.read_text(encoding="utf-8") == (
        '# aoast settings, owned by you.\n"timezone" = "Europe/Budapest"\n"z_other" = "val"\n'
    )


@pytest.mark.parametrize(
    ("key", "value", "expected_msg"),
    [
        ("timezone", "Nope/Zone", "not an IANA zone name|must be an IANA zone name"),
        ("timezone", "../etc/passwd", "must be an IANA zone name"),
        ("timezone", "/etc/passwd", "must be an IANA zone name"),
        ("timezone", "", "must be an IANA zone name"),
        ("foo", "Europe/Budapest", "unknown config key 'foo'; valid keys: timezone"),
        ("foo", "Nope/Zone", "unknown config key 'foo'; valid keys: timezone"),
    ],
)
def test_set_value_rejections_leave_file_unchanged(
    tmp_path: Path, key: str, value: str, expected_msg: str
) -> None:
    clone = init_clone(tmp_path / "clone")
    cfg = clone / ".aoast" / "config.toml"
    before = cfg.read_text(encoding="utf-8")

    with pytest.raises(AoastError, match=expected_msg):
        config.set_value(clone, key, value)
    assert cfg.read_text(encoding="utf-8") == before


def test_timezone_rejects_hand_edited_bad_zone_naming_file(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    cfg = clone / ".aoast" / "config.toml"
    cfg.write_text('timezone = "Mars/Olympus"\n', encoding="utf-8")

    with pytest.raises(AoastError, match=f"invalid timezone in {cfg}"):
        config.timezone(clone)


def test_config_io_errors_and_atomic_replace_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from aoast import repo

    clone = init_clone(tmp_path / "clone")
    cfg = clone / ".aoast" / "config.toml"

    def fail_replace(src: Path, dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(AoastError, match=f"cannot write {cfg}"):
        config.set_value(clone, "timezone", "Europe/Budapest")
    assert not (clone / ".aoast" / ".config.toml.tmp").exists()

    seen: list[tuple[Path, bytes]] = []
    monkeypatch.setattr(repo, "write_bytes_atomic", lambda p, d: seen.append((p, d)))
    config.set_value(clone, "timezone", "Europe/Budapest")
    assert seen == [(cfg, b'# aoast settings, owned by you.\n"timezone" = "Europe/Budapest"\n')]

    cfg.unlink()
    cfg.mkdir()
    with pytest.raises(AoastError, match=f"cannot read {cfg}"):
        config.load(clone)
