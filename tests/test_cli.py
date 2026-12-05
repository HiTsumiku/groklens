from __future__ import annotations

import json
from pathlib import Path

from groklens.cli import main


def test_cli_pasted_markdown_and_json(tmp_path: Path, monkeypatch, capsys) -> None:
    db_file = tmp_path / "cli_test.db"
    monkeypatch.setenv("GROKLENS_DB_PATH", str(db_file))
    monkeypatch.setenv("LLM_API_KEY", "")

    code = main(["--text", "GrokLens CLI test post with #OpenSource insight.", "--offline"])
    assert code == 0
    out = capsys.readouterr().out
    assert "# GrokLens Report" in out
    assert "## TL;DR" in out
    assert "Offline demo mode" in out

    code_json = main(["--text", "Another test post.", "--offline", "--json"])
    assert code_json == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["analysis_mode"] == "offline"
    assert parsed["tldr"]
