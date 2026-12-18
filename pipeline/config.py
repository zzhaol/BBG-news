"""Load config.yaml and secrets from the environment."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
SITE_DATA = ROOT / "site" / "data"
DIGEST_DIR = SITE_DATA / "digests"
HKT = ZoneInfo("Asia/Hong_Kong")

try:  # .env is only for local tests; GitHub Actions passes secrets as env vars.
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass


def load_config(path: Path | None = None) -> dict[str, Any]:
    with open(path or ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def secret(name: str, required: bool = True) -> str | None:
    value = os.environ.get(name, "").strip()
    if not value and required:
        raise MissingSecret(name)
    return value or None


class MissingSecret(RuntimeError):
    def __init__(self, name: str):
        super().__init__(
            f"Secret {name} is not set. Add it in GitHub: Settings > Secrets and "
            f"variables > Actions > New repository secret (or in .env for local runs)."
        )
        self.name = name


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_hkt() -> datetime:
    return now_utc().astimezone(HKT)


def digest_due(now: datetime, digest_time: str) -> bool:
    """True if `now` (any tz) is at or after the daily digest time in HKT."""
    local = now.astimezone(HKT)
    hh, mm = (int(x) for x in digest_time.split(":"))
    return (local.hour, local.minute) >= (hh, mm)


def hkt_date(now: datetime) -> str:
    return now.astimezone(HKT).strftime("%Y-%m-%d")


def lookback_start(last_success_utc: str | None, now: datetime, hours: int) -> datetime:
    if last_success_utc:
        try:
            ts = datetime.fromisoformat(last_success_utc)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            # Never look back more than 7 days (e.g. after a long outage).
            return max(ts, now - timedelta(days=7))
        except ValueError:
            pass
    return now - timedelta(hours=hours)


SECRET_NAMES = ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET",
                "GMAIL_REFRESH_TOKEN", "DIGEST_PASSWORD", "FRED_API_KEY", "AGSI_API_KEY")


def redact(text: str) -> str:
    """Remove secret values and key-like URL params from text that goes to public files."""
    import re

    for name in SECRET_NAMES:
        v = os.environ.get(name, "").strip()
        if len(v) >= 6:
            text = text.replace(v, f"[{name}]")
    return re.sub(r"(api_key|key|token|access_token)=[^&\s'\"]+", r"\1=[redacted]", text, flags=re.IGNORECASE)
