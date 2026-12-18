#!/usr/bin/env python3
"""Saving a desk rewrites that setup only, and will not replace a bad document."""

import argparse
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import tempfile
import tomllib
from pathlib import Path


def load_cli(path: Path):
    loader = importlib.machinery.SourceFileLoader("tableau_preserve_tables_test", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONFIG = '''\
# file header comment

[options]
grace = 8 # keep this comment
restore_last = false
save_on_switch = true

[[setups]]
name = "Work"
icon = "W"
note = """
[not-a-table]
still inside the string
"""
services = [
  "docker-desktop",
]

  [[setups.workspaces]]
  number = 1
  columns = [
    { width = 1, windows = [{ term = "original" }] },
  ]

# between setups
[scratch]
note = "keep-between"

[[setups]]
name = "Browse"
services = []

  [[ setups.workspaces ]]
  number = 1
  columns = [{ width = 1, windows = [{ term = "browse" }] }]

# user table after the last setup
[plugins]
enabled = true
theme = "dark"

[bookmarks]
file = "~/notes.md"
'''

CAPTURED = [{"number": 1, "columns": [{"width": 1, "windows": [{"term": "btop"}]}]}]


TAIL = CONFIG[CONFIG.index("# user table after the last setup"):]
BETWEEN = CONFIG[CONFIG.index("# between setups"):]


def assert_unrelated(text: str) -> None:
    parsed = tomllib.loads(text)
    assert parsed["plugins"] == {"enabled": True, "theme": "dark"}
    assert parsed["bookmarks"] == {"file": "~/notes.md"}
    assert parsed["scratch"] == {"note": "keep-between"}
    assert parsed["options"]["grace"] == 8
    assert parsed["options"]["save_on_switch"] is True
    assert "# file header comment" in text
    assert "grace = 8 # keep this comment" in text
    assert text.count("[plugins]") == 1
    assert text.count("[bookmarks]") == 1
    assert text.count("[scratch]") == 1
    assert TAIL.strip() in text


def assert_work_updated(text: str) -> None:
    parsed = tomllib.loads(text)
    work = parsed["setups"][0]
    browse = parsed["setups"][1]
    assert work["name"] == "Work"
    assert work["icon"] == "W"
    assert work["services"] == ["docker-desktop"]
    assert work["workspaces"][0]["columns"][0]["windows"][0]["term"] == "btop"
    assert browse["workspaces"][0]["columns"][0]["windows"][0]["term"] == "browse"
    assert "[not-a-table]" not in text
    assert 'term = "original"' not in text
    assert text[text.index("# between setups"):] == BETWEEN
    assert text[:text.index("[[setups]]")] == CONFIG[:CONFIG.index("[[setups]]")]
    assert_unrelated(text)


def assert_browse_updated(text: str) -> None:
    parsed = tomllib.loads(text)
    work = parsed["setups"][0]
    browse = parsed["setups"][1]
    assert [item["name"] for item in parsed["setups"]] == ["Work", "Browse"]
    assert work["workspaces"][0]["columns"][0]["windows"][0]["term"] == "original"
    assert "still inside the string" in text
    assert browse["workspaces"][0]["columns"][0]["windows"][0]["term"] == "btop"
    assert 'term = "browse"' not in text
    assert text[:text.index('name = "Browse"')] == CONFIG[:CONFIG.index('name = "Browse"')]
    assert text[text.index("# user table after the last setup"):] == TAIL
    assert_unrelated(text)


# The block splice itself, including a header hidden inside a multiline string
# and a top-level table that sits between two setups.
cli = load_cli(Path(__file__).parents[1] / "bin/omarchy-tableau")
work_block = cli.render_setup("Work", CAPTURED, ["docker-desktop"], "W")
browse_block = cli.render_setup("Browse", CAPTURED, [], "")
assert_work_updated(cli.replace_setup_block(CONFIG, "Work", work_block))
assert_browse_updated(cli.replace_setup_block(CONFIG, "Browse", browse_block))
browse_only = cli.setup_block(CONFIG, "Browse")
assert browse_only is not None
assert "[plugins]" not in browse_only
assert "[scratch]" not in browse_only
assert 'name = "Browse"' in browse_only

# A rewrite that parses but drops or alters an unrelated table is not usable,
# and neither is a document that is no longer TOML.
assert cli.rewritten_config_is_valid(CONFIG, CONFIG.replace('theme = "dark"', 'theme = "lost"'), "Browse") is False
assert cli.rewritten_config_is_valid(CONFIG, "[[setups]\n", "Browse") is False
assert cli.rewritten_config_is_valid(CONFIG, cli.replace_setup_block(CONFIG, "Browse", browse_block), "Browse") is True


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    config = root / "tableau.toml"
    state_home = root / "state"
    os.environ["OMARCHY_TABLEAU_CONFIG"] = str(config)
    os.environ["XDG_STATE_HOME"] = str(state_home)
    cli = load_cli(Path(__file__).parents[1] / "bin/omarchy-tableau")
    cli.snapshot = lambda: CAPTURED
    cli.fingerprint = lambda *args, **kwargs: "screen"
    cli.fingerprint_label = lambda *args, **kwargs: "screen"
    cli.monitors = lambda: []
    cli.notify = lambda *args, **kwargs: None
    cli.dispatch = lambda *args, **kwargs: ""
    cli.build_workspace = lambda *args, **kwargs: []
    cli.start_services = lambda specs, report: []
    cli.stop_services = lambda *args, **kwargs: None
    closed = {"n": 0}

    def close_windows(*args, **kwargs):
        closed["n"] += 1
        return []

    cli.close_windows = close_windows

    def write_config():
        config.write_text(CONFIG)

    def load(name):
        before = closed["n"]
        result = cli.cmd_load(argparse.Namespace(name=name, force=False))
        assert result == 0, result
        assert closed["n"] == before + 1
        return config.read_text()

    def backups():
        return list(config.parent.glob(".tableau.toml.bak.*.toml"))

    # Saving the last setup on an ordinary switch must keep the tables after it.
    write_config()
    cli.save_state(setup="Browse", currentKnown=True, phase="idle", error="")
    assert_browse_updated(load("Work"))
    assert cli.read_state().get("setup") == "Work"
    assert cli.read_state().get("error") == ""

    # Saving an earlier setup must keep a table that sits before the next one.
    write_config()
    cli.save_state(setup="Work", currentKnown=True, phase="idle", error="")
    assert_work_updated(load("Browse"))
    assert cli.read_state().get("setup") == "Browse"

    # An ordinary save updates that setup and leaves every other table alone.
    write_config()
    assert cli.cmd_save(argparse.Namespace(name="Work")) == 0
    saved = config.read_text()
    assert_work_updated(saved)
    assert cli.read_state().get("setup") == "Work"

    # Capturing a new name appends a setup without rewriting the tables above it.
    write_config()
    assert cli.cmd_save(argparse.Namespace(name="Research")) == 0
    added = config.read_text()
    assert_unrelated(added)
    assert 'term = "original"' in added
    assert 'term = "browse"' in added
    assert added.index('name = "Research"') > added.index("# user table after the last setup")
    parsed = tomllib.loads(added)
    assert [item["name"] for item in parsed["setups"]] == ["Work", "Browse", "Research"]
    assert parsed["setups"][2]["workspaces"][0]["columns"][0]["windows"][0]["term"] == "btop"

    # Delete and duplicate use the same block bounds. A trailing table stays once.
    write_config()
    assert cli.cmd_duplicate(argparse.Namespace(source="Browse", new="Browse copy")) == 0
    duplicated = config.read_text()
    assert_unrelated(duplicated)
    parsed = tomllib.loads(duplicated)
    assert [item["name"] for item in parsed["setups"]] == ["Work", "Browse", "Browse copy"]

    write_config()
    assert cli.cmd_delete(argparse.Namespace(name="Browse")) == 0
    deleted = config.read_text()
    assert_unrelated(deleted)
    assert deleted[deleted.index("# user table after the last setup"):] == TAIL
    assert 'name = "Browse"' not in deleted
    assert 'name = "Work"' in deleted
    assert tomllib.loads(deleted)["setups"][0]["name"] == "Work"

    # Validation failure: the original bytes stay, and the failure is reported.
    write_config()
    for backup in backups():
        backup.unlink()
    original = config.read_text()
    real_replace = cli.replace_setup_block

    def alter_unrelated(text, name, block):
        return real_replace(text, name, block).replace('theme = "dark"', 'theme = "lost"')

    cli.replace_setup_block = alter_unrelated
    cli.save_state(setup="Browse", currentKnown=True, phase="idle", error="")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        status, count = cli.store_snapshot("Browse", cli.load_config(), create=False)
    assert status == "invalid", status
    assert count == 0
    assert "left unchanged" in err.getvalue()
    assert "failed validation" in err.getvalue()
    assert config.read_text() == original
    assert backups() == []
    log_path = state_home / "omarchy/tableau/load.log"
    assert "failed validation" in log_path.read_text()

    cli.replace_setup_block = lambda text, name, block: "[[setups]\n"
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = cli.cmd_save(argparse.Namespace(name="Work"))
    assert result == 1
    assert "left unchanged" in err.getvalue()
    assert config.read_text() == original
    assert backups() == []

    # The switch still proceeds, but it does not replace the file.
    cli.save_state(setup="Browse", currentKnown=True, phase="idle", error="")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert cli.cmd_load(argparse.Namespace(name="Work", force=False)) == 0
    assert "could not save 'Browse'" in err.getvalue()
    assert config.read_text() == original
    assert cli.read_state().get("setup") == "Work"

print("save preserves unrelated tables")
