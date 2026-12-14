from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = ".push-to-ticket.yml"


def load_config(path: str | Path = DEFAULT_PATH) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {p}")
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    cfg.setdefault("branches", ["dev"])
    cfg.setdefault("skip_marker", "[skip-doc]")
    cfg.setdefault("exclude", [])
    cfg.setdefault("sensitive", [])
    cfg.setdefault("limits", {})
    cfg["limits"].setdefault("max_chars_per_file", 12000)
    cfg["limits"].setdefault("max_chars_total", 120000)
    cfg.setdefault("ai", {})
    cfg["ai"].setdefault("model", "claude-sonnet-5-5")
    cfg["ai"].setdefault("max_tokens", 8000)
    cfg["ai"].setdefault("retries", 3)
    cfg["ai"].setdefault("provider", "claude-code")
    if os.environ.get("PTT_AI_PROVIDER"):
        cfg["ai"]["provider"] = os.environ["PTT_AI_PROVIDER"]
    cfg.setdefault("output_dir", "push-to-ticket-output")
    cfg.setdefault("monday", {})
    cfg["monday"].setdefault("enabled", False)
    return cfg
