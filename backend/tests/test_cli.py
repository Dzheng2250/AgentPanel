"""Tests for the reproducible database initialization command."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def test_init_command_creates_schema_and_seed_data(tmp_path: Path) -> None:
    data_dir = tmp_path / "fresh-data"
    env = os.environ.copy()
    env["AGENT_PANEL_DATA_DIR"] = str(data_dir)

    result = subprocess.run(
        [sys.executable, "-m", "agent_panel.cli", "init"],
        cwd=Path(__file__).parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    database = data_dir / "panel.db"
    assert database.is_file()
    with sqlite3.connect(database) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        profile_count = connection.execute("SELECT COUNT(*) FROM agent_profiles").fetchone()[0]
    assert {"tasks", "agent_profiles", "task_workflows", "wake_requests"} <= tables
    assert profile_count > 0
