"""Files under site/data that the workflow commits. No raw newsletter text here.

- digests/YYYY-MM-DD.json : encrypted digest (see crypto.py)
- digests/index.json      : public list (date, counts, model, kind)
- status.json             : pipeline run log (public, no content)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import DIGEST_DIR, SITE_DATA

STATUS = SITE_DATA / "status.json"
INDEX = DIGEST_DIR / "index.json"
MAX_RUNS = 120


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_status() -> dict:
    return _read(STATUS, {"last_success_utc": None, "attempts": {}, "runs": []})


def save_status(status: dict) -> None:
    status["runs"] = status.get("runs", [])[-MAX_RUNS:]
    # Keep only recent attempt counters.
    att = status.get("attempts", {})
    status["attempts"] = {k: att[k] for k in sorted(att)[-7:]}
    _write(STATUS, status)


def digest_path(run_date: str) -> Path:
    return DIGEST_DIR / f"{run_date}.json"


def digest_exists(run_date: str) -> bool:
    return digest_path(run_date).exists()


def save_digest(run_date: str, blob: dict, meta: dict) -> None:
    _write(digest_path(run_date), blob)
    index = [e for e in _read(INDEX, []) if e.get("date") != run_date]
    index.append({"date": run_date, **meta})
    index.sort(key=lambda e: e["date"], reverse=True)
    _write(INDEX, index)


def index_entry(run_date: str) -> dict | None:
    return next((e for e in _read(INDEX, []) if e.get("date") == run_date), None)
