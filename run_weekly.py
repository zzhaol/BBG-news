#!/usr/bin/env python3
"""Weekly report orchestrator. Due on the configured HKT weekday/time (default Sat 09:00).

  python run_weekly.py            # build this week's report if due and not done
  python run_weekly.py --force    # build now (current week)
  python run_weekly.py --week-of 2026-12-07 --force   # rebuild the week that holds this date
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date

from pipeline import crypto, market, store, weekly
from pipeline.config import SITE_DATA, hkt_date, load_config, now_utc, redact, secret

log = logging.getLogger("run_weekly")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", force=True)
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--week-of", help="any date (YYYY-MM-DD) inside the week to build")
    args = ap.parse_args(argv)

    cfg = load_config()
    wcfg = cfg.get("weekly", {})
    if not wcfg.get("enabled", True):
        return 0
    now = now_utc()
    key, start, end = weekly.week_of(date.fromisoformat(args.week_of or hkt_date(now)))
    status = store.load_status()
    wst = status.setdefault("weekly", {"attempts": {}})

    if not args.force:
        if weekly.exists(key):
            log.info("Weekly report %s already published.", key)
            return 0
        if not weekly.due(now, wcfg.get("day", "Sat"), wcfg.get("time_hkt", "09:00")):
            log.info("Weekly report not due yet.")
            return 0
        if wst["attempts"].get(key, 0) >= wcfg.get("max_attempts", 3):
            log.error("Weekly report %s failed %d times. Not retrying.", key, wst["attempts"][key])
            return 0

    run = {"week": key, "started_at": now.isoformat(timespec="seconds"), "status": "running", "error_text": None}
    code = 0
    try:
        password = secret("DIGEST_PASSWORD")
        mpath = SITE_DATA / "market.json"
        mdata = json.loads(mpath.read_text()) if mpath.exists() else market.build(cfg)
        payload, meta = weekly.build(cfg, password, mdata, start, end)
        blob = crypto.encrypt(json.dumps(payload, ensure_ascii=False), password)
        weekly.save(key, blob, {**meta, "start": start.isoformat(), "end": end.isoformat(),
                                "created_utc": now_utc().isoformat(timespec="seconds")})
        run.update(status="ok", **meta)
        log.info("Weekly report %s published (%d daily notes).", key, meta["notes_used"])
    except Exception as exc:
        run.update(status="failed", error_text=redact(f"{type(exc).__name__}: {exc}")[:600])
        wst["attempts"][key] = wst["attempts"].get(key, 0) + 1
        log.error("Weekly report failed: %s", run["error_text"])
        print(f"::error title=Weekly report failed::{run['error_text']}")
        code = 1
    finally:
        run["finished_at"] = now_utc().isoformat(timespec="seconds")
        wst["last_run"] = run
        wst["attempts"] = {k: wst["attempts"][k] for k in sorted(wst["attempts"])[-8:]}
        store.save_status(status)
    return code


if __name__ == "__main__":
    sys.exit(main())
