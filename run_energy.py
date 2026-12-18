#!/usr/bin/env python3
"""Daily EU energy desk note (LLM). Runs after run_market.py in the same job.

Skips if not due, already done today, or out of attempts. The note is
encrypted with DIGEST_PASSWORD (same as the morning note). Logs show status only.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone

from pipeline import crypto, energy_note
from pipeline.config import SITE_DATA, hkt_date, load_config, redact, secret


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="build now even if not due or already done")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    ncfg = cfg.get("energy_note", {})
    if not ncfg.get("enabled", False):
        print("energy note disabled")
        return 0
    now = datetime.now(timezone.utc)
    day = hkt_date(now)
    notes = energy_note.load()
    prev = energy_note.state_for(notes, day)
    if not args.force:
        if not energy_note.due(now, ncfg):
            print("energy note: not due")
            return 0
        if prev and prev.get("status") == "ok":
            print("energy note: already done today")
            return 0
        if prev and prev.get("attempts", 0) >= ncfg.get("max_attempts", 3):
            print("energy note: out of attempts today")
            return 0
    try:
        market = json.loads((SITE_DATA / "market.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"::error::energy note: market.json missing ({exc})")
        return 1
    try:
        password = secret("DIGEST_PASSWORD")
    except Exception as exc:
        print(f"::error::energy note: {exc}")
        return 1
    entry = {"date": day, "started_utc": now.isoformat(timespec="seconds"), "attempts": (prev or {}).get("attempts", 0) + 1}
    try:
        note, meta = energy_note.build(cfg, market)
        # The note is encrypted like the morning note; only run facts stay readable.
        entry.update(status="ok", blob=crypto.encrypt(json.dumps(note, ensure_ascii=False), password), **meta)
        code = 0
        print(f"energy note: ok ({meta['model']}, {meta['input_tokens']}/{meta['output_tokens']} tokens)")
    except Exception as exc:
        entry.update(status="failed", error=redact(f"{type(exc).__name__}: {exc}")[:300])
        if prev and prev.get("blob"):  # keep an earlier good note of the same day
            entry["blob"] = prev["blob"]
        code = 1
        print(f"::error::energy note failed: {entry['error']}")
    energy_note.save([n for n in notes if n["date"] != day] + [entry])
    return code


if __name__ == "__main__":
    sys.exit(main())
