"""Tests for services/whitelist.py: TOML whitelist loading."""

from __future__ import annotations

from pathlib import Path

from rq_mcp.services.whitelist import load_whitelist


def test_load_whitelist_returns_empty_when_path_is_none() -> None:
    assert load_whitelist(None) == []


def test_load_whitelist_returns_empty_when_file_missing(tmp_path: Path) -> None:
    assert load_whitelist(str(tmp_path / "does-not-exist.toml")) == []


def test_load_whitelist_parses_valid_file(tmp_path: Path) -> None:
    toml_file = tmp_path / "whitelist.toml"
    toml_file.write_text(
        """
[[functions]]
name = "tasks.add"
description = "Add two integers"

  [[functions.args]]
  name = "a"
  type = "int"
"""
    )

    result = load_whitelist(str(toml_file))

    assert result == [
        {
            "name": "tasks.add",
            "description": "Add two integers",
            "args": [{"name": "a", "type": "int"}],
        }
    ]


def test_load_whitelist_skips_malformed_entry_missing_name(tmp_path: Path) -> None:
    toml_file = tmp_path / "whitelist.toml"
    toml_file.write_text(
        """
[[functions]]
description = "no name field, should be skipped"

[[functions]]
name = "tasks.add"
"""
    )

    result = load_whitelist(str(toml_file))

    assert len(result) == 1
    assert result[0]["name"] == "tasks.add"


def test_load_whitelist_returns_empty_on_parse_error(tmp_path: Path) -> None:
    toml_file = tmp_path / "whitelist.toml"
    toml_file.write_text("this is not [ valid toml")

    assert load_whitelist(str(toml_file)) == []


def test_load_whitelist_defaults_description_and_args(tmp_path: Path) -> None:
    toml_file = tmp_path / "whitelist.toml"
    toml_file.write_text('[[functions]]\nname = "tasks.add"\n')

    result = load_whitelist(str(toml_file))

    assert result == [{"name": "tasks.add", "description": "", "args": []}]
