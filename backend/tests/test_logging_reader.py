from __future__ import annotations

import json

from agent_panel.config import settings
from agent_panel.core.logging import read_recent_logs


def test_read_recent_logs_keeps_latest_lines_across_rotated_files(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "agent_panel_data_dir", tmp_path)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    older = log_dir / "panel-2026-07-04.log"
    newer = log_dir / "panel-2026-07-05.log"
    older.write_text(
        "\n".join(
            json.dumps({"ts": f"old-{index}", "level": "INFO", "msg": "old"}) for index in range(5)
        ),
        encoding="utf-8",
    )
    newer.write_text(
        "\n".join(
            json.dumps({"ts": f"new-{index}", "level": "INFO", "msg": "new"}) for index in range(3)
        ),
        encoding="utf-8",
    )

    entries = read_recent_logs(max_lines=4)

    assert [entry["ts"] for entry in entries] == [
        "old-4",
        "new-0",
        "new-1",
        "new-2",
    ]
