#!/usr/bin/env python3
"""Refresh market data for the dashboard (site/data/market.json).

Always exits 0 unless every source failed, so one bad source does not stop
the site deploy. Prints only counts and source errors (no secrets).
"""
from __future__ import annotations

import logging
import sys

from pipeline import market
from pipeline.config import load_config


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    data = market.build(load_config())
    market.save(data)
    print(f"series: {len(data['series'])}, curves: {list(data['curves'])}")
    for k, v in data["errors"].items():
        print(f"::warning title=market source {k}::{v}")
    return 0 if data["series"] else 1


if __name__ == "__main__":
    sys.exit(main())
