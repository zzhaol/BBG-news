"""European energy: gas (TTF), carbon (EUA), German power, EU gas storage.

Idea credit: Clifford Pang, "European Cross-Commodity Risk Monitor"
(https://github.com/cliffordpang0/EU-energy-data-LLM-automation, MIT).
This is a new implementation for this site. Only automatic free sources are
used; nothing is typed in by hand, and a missing source shows as missing.

Sources (all tested from GitHub runners):
- TTF front-month gas, EUR/MWh: Yahoo Finance TTF=F
- EUA carbon, EUR/t: Yahoo Finance CO2.L (SparkChange physical EUA ETC; proxy)
- German/Lux day-ahead power, EUR/MWh: Energy-Charts (Fraunhofer ISE) API
- EU gas storage % full: GIE AGSI API (free key in AGSI_API_KEY)
"""
from __future__ import annotations

import bisect
import logging
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from zoneinfo import ZoneInfo

import json
import time

import requests

from .config import SITE_DATA, secret

log = logging.getLogger(__name__)
CET = ZoneInfo("Europe/Berlin")
TIMEOUT = 40
UA = {"User-Agent": "Mozilla/5.0 (compatible; ficc-radar/1.0; personal research)"}
Hist = list[tuple[str, float]]

# Gas-fired plant: 50% efficiency -> 2 MWh gas per MWh power; 0.2 tCO2/MWh gas -> 0.4 t per MWh power.
HEAT_RATE = 2.0
EMISSION = 0.4


# ---------------------------------------------------------------- sources


def parse_energy_charts(data: dict) -> Hist:
    """15-min/hourly prices -> daily base-load average by Berlin calendar day."""
    ts, px = data.get("unix_seconds") or [], data.get("price") or []
    by_day: dict[str, list[float]] = defaultdict(list)
    for t, p in zip(ts, px):
        if p is None or not math.isfinite(p):
            continue
        d = datetime.fromtimestamp(t, tz=timezone.utc).astimezone(CET).date().isoformat()
        by_day[d].append(float(p))
    # keep only days with (almost) all hours: a half day is not a base-load price
    full = {d: v for d, v in by_day.items() if len(v) >= (80 if len(v) > 30 else 20)}
    return [(d, round(mean(v), 2)) for d, v in sorted(full.items())]


POWER_CACHE = SITE_DATA / "energy" / "power_cache.json"
POWER_REFRESH_H = 3  # day-ahead prices change once a day; Energy-Charts rate-limits (HTTP 429)


def _ec_get(s: date, e: date) -> Hist:
    for attempt in range(3):
        r = requests.get("https://api.energy-charts.info/price", params={"bzn": "DE-LU", "start": s.isoformat(), "end": e.isoformat()},
                         headers=UA, timeout=TIMEOUT)
        if r.status_code == 429 and attempt < 2:
            time.sleep(int(r.headers.get("Retry-After", "0") or 0) or 20 * (attempt + 1))
            continue
        r.raise_for_status()
        return parse_energy_charts(r.json())
    return []


def fetch_de_dayahead(start: date, end: date, now: datetime | None = None) -> Hist:
    """Daily base prices, cached in a committed file: full history once, then only the last 10 days."""
    now = now or datetime.now(timezone.utc)
    try:
        cache = json.loads(POWER_CACHE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        cache = {}
    hist = {d: v for d, v in cache.get("hist", [])}
    fetched = cache.get("fetched_utc")
    fresh = fetched and now - datetime.fromisoformat(fetched) < timedelta(hours=POWER_REFRESH_H)
    if hist and fresh and min(hist) <= (start + timedelta(days=7)).isoformat():
        return sorted((d, v) for d, v in hist.items() if d >= start.isoformat())
    s = max(start, date.fromisoformat(max(hist)) - timedelta(days=10)) if hist and min(hist) <= (start + timedelta(days=7)).isoformat() else start
    blocks = 0
    while s <= end:  # 120-day blocks, spaced out
        e = min(s + timedelta(days=119), end)
        if blocks:
            time.sleep(5)
        hist.update(dict(_ec_get(s, e)))
        blocks += 1
        s = e + timedelta(days=1)
    if not hist:
        raise ValueError("Energy-Charts: no prices")
    keep = sorted((d, v) for d, v in hist.items() if d >= (start - timedelta(days=30)).isoformat())
    POWER_CACHE.parent.mkdir(parents=True, exist_ok=True)
    POWER_CACHE.write_text(json.dumps({"fetched_utc": now.isoformat(timespec="seconds"), "hist": keep}, separators=(",", ":")) + "\n", encoding="utf-8")
    return [(d, v) for d, v in keep if d >= start.isoformat()]


def parse_agsi(rows: list[dict]) -> Hist:
    out = {}
    for row in rows:
        d, v = str(row.get("gasDayStart") or "")[:10], row.get("full")
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if d and math.isfinite(v):
            out[d] = v
    return sorted(out.items())


def fetch_agsi(start: date, end: date, key: str) -> Hist:
    rows, page = [], 1
    while page <= 30:
        r = requests.get("https://agsi.gie.eu/api", params={"type": "eu", "from": start.isoformat(), "to": end.isoformat(), "size": 300, "page": page},
                         headers={**UA, "x-key": key}, timeout=TIMEOUT)
        r.raise_for_status()
        data = r.json()
        if data.get("error"):
            raise ValueError(f"AGSI: {data.get('message') or data.get('error')}")
        rows.extend(data.get("data") or [])
        if page >= int(data.get("last_page") or 1):
            break
        page += 1
    hist = parse_agsi(rows)
    if not hist:
        raise ValueError("AGSI: no storage rows")
    return hist


# ---------------------------------------------------------------- calculations


def asof(hist: Hist):
    """Value on a date, or the last value before it (markets have holidays)."""
    days, vals = [d for d, _ in hist], [v for _, v in hist]

    def get(day: str) -> float | None:
        i = bisect.bisect_right(days, day) - 1
        return vals[i] if i >= 0 else None
    return get


def spark_spread(power: Hist, gas: Hist, carbon: Hist) -> Hist:
    """Clean spark spread on power days: power - 2.0 x gas - 0.4 x carbon (EUR/MWh)."""
    g, c = asof(gas), asof(carbon)
    out = []
    for d, p in power:
        gv, cv = g(d), c(d)
        if gv is not None and cv is not None:
            out.append((d, round(p - HEAT_RATE * gv - EMISSION * cv, 2)))
    return out


def gen_cost(gas: Hist, carbon: Hist) -> Hist:
    c = asof(carbon)
    return [(d, round(HEAT_RATE * v + EMISSION * cv, 2)) for d, v in gas if (cv := c(d)) is not None]


def realized_vol(hist: Hist, window: int = 30) -> Hist:
    """Rolling annualised volatility of daily log returns, in %."""
    rets = [(hist[i][0], math.log(hist[i][1] / hist[i - 1][1])) for i in range(1, len(hist)) if hist[i - 1][1] > 0 and hist[i][1] > 0]
    out = []
    for i in range(window, len(rets) + 1):
        xs = [r for _, r in rets[i - window:i]]
        m = sum(xs) / window
        sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (window - 1))
        out.append((rets[i - 1][0], round(sd * math.sqrt(252) * 100, 1)))
    return out


def _md(d: str) -> str:
    return d[5:10]


def seasonal(storage: Hist, years: int = 5) -> dict:
    """Current year vs the previous `years` years, by calendar day (Feb 29 dropped)."""
    if not storage:
        return {}
    by = {d: v for d, v in storage}
    cy = int(storage[-1][0][:4])
    first = date(cy, 1, 1)
    dates, cur, avg, lo, hi = [], [], [], [], []
    d = first
    while d.year == cy:
        md = d.isoformat()[5:]
        if md != "02-29":
            past = [by[f"{cy - k}-{md}"] for k in range(1, years + 1) if f"{cy - k}-{md}" in by]
            if len(past) >= max(2, years - 2):
                dates.append(d.isoformat())
                cur.append(by.get(d.isoformat()))
                avg.append(round(mean(past), 2))
                lo.append(round(min(past), 2))
                hi.append(round(max(past), 2))
        d += timedelta(days=1)
    return {"year": cy, "years": years, "dates": dates, "current": cur, "avg": avg, "min": lo, "max": hi}


def deviation(storage: Hist, years: int = 5) -> Hist:
    """Storage minus the average of the same calendar day in the previous `years` years (pp)."""
    by = {d: v for d, v in storage}
    out = []
    for d, v in storage:
        y, md = int(d[:4]), _md(d)
        past = [by[f"{y - k}-{md}"] for k in range(1, years + 1) if f"{y - k}-{md}" in by]
        if len(past) >= max(2, years - 2):
            out.append((d, round(v - mean(past), 2)))
    return out


def percentile(hist: Hist, days: int = 365) -> float | None:
    if not hist:
        return None
    cutoff = (date.fromisoformat(hist[-1][0]) - timedelta(days=days)).isoformat()
    xs = [v for d, v in hist if d >= cutoff]
    last = hist[-1][1]
    return round(100 * sum(x <= last for x in xs) / len(xs)) if xs else None


def pct_change(hist: Hist, days: int) -> float | None:
    if not hist:
        return None
    get = asof(hist)
    prev = get((date.fromisoformat(hist[-1][0]) - timedelta(days=days)).isoformat())
    return round((hist[-1][1] / prev - 1) * 100, 1) if prev else None


LEVELS = [(2, "LOW"), (4, "NEUTRAL"), (6, "ELEVATED"), (8, "HIGH"), (10, "CRITICAL")]


def risk_score(ttf: Hist, vol: Hist, dev: Hist, eua: Hist, spark: Hist) -> dict:
    """Supply-risk score 0-10 for European gas and power. Missing inputs score 0 and are listed."""
    comps = []

    def add(name, value, points, mx, signal):
        comps.append({"name": name, "value": value, "points": points, "max": mx, "signal": signal})

    p = percentile(ttf)
    if p is None:
        add("Gas price", None, 0, 2, "no data")
    else:
        pts = 2 if p >= 80 else 1 if p >= 50 else 0
        add("Gas price", f"TTF at {p}th percentile of 1y", pts, 2, ["low in 1y range", "upper half of 1y range", "near 1y high"][pts])
    if not vol:
        add("Gas volatility", None, 0, 3, "no data")
    else:
        v = vol[-1][1]
        pts = 3 if v > 50 else 2 if v > 35 else 0
        add("Gas volatility", f"{v:.0f}% (30d realised)", pts, 3, "very high" if pts == 3 else "elevated" if pts else "calm")
    if not dev:
        add("Gas storage", None, 0, 3, "no data (AGSI key not set?)")
    else:
        x = dev[-1][1]
        pts = 3 if x < -10 else 2 if x < -5 else 1 if x <= 5 else 0
        add("Gas storage", f"{x:+.1f}pp vs 5y average", pts, 3, ["comfortable", "normal", "tight", "critically low"][pts])
    ch = pct_change(eua, 30)
    if ch is None:
        add("Carbon", None, 0, 1, "no data")
    else:
        pts = 1 if ch > 5 else 0
        add("Carbon", f"EUA {ch:+.1f}% in 1m", pts, 1, "cost push" if pts else "stable")
    if not spark:
        add("Spark spread", None, 0, 1, "no data")
    else:
        s = spark[-1][1]
        pts = 1 if s < 0 else 0
        add("Spark spread", f"{s:+.1f} EUR/MWh", pts, 1, "gas plants lose money" if pts else "gas plants profitable")
    score = sum(c["points"] for c in comps)
    level = next(name for top, name in LEVELS if score <= top)
    return {"score": score, "max": 10, "level": level, "components": comps,
            "missing": [c["name"] for c in comps if c["value"] is None]}


def build_into(series_add, yahoo_hist: dict[str, Hist], now: datetime, errors: dict, guard) -> dict:
    """Fetch power + storage, add energy series via series_add(key, meta, hist), return the energy block."""
    ttf, eua = yahoo_hist.get("TTF=F") or [], yahoo_hist.get("CO2.L") or []
    today = now.astimezone(CET).date()
    got: dict[str, Hist] = {}

    def do_power():
        got["power"] = fetch_de_dayahead(today - timedelta(days=400), today + timedelta(days=1), now)

    def do_storage():
        key = secret("AGSI_API_KEY", required=False)
        if not key:
            raise ValueError("AGSI_API_KEY secret not set (free key from agsi.gie.eu)")
        got["storage"] = fetch_agsi(date(today.year - 6, 1, 1), today, key)

    guard("energy_power", do_power)
    guard("energy_storage", do_storage)
    power, storage = got.get("power", []), got.get("storage", [])

    meta = {"group": "energy"}
    vol = realized_vol(ttf) if len(ttf) > 31 else []
    spark = spark_spread(power, ttf, eua) if power and ttf and eua else []
    dev = deviation(storage) if storage else []
    if power:
        series_add("en:de_da", {**meta, "name": "German day-ahead power (EUR/MWh, base)", "unit": "price", "dp": 2, "source": "Energy-Charts (EPEX)"}, power)
    if vol:
        series_add("en:ttf_vol", {**meta, "name": "TTF 30d realised vol (%)", "unit": "pct", "dp": 1, "suffix": "%", "source": "Calculated (Yahoo)"}, vol)
    if ttf and eua:
        series_add("en:gen_cost", {**meta, "name": "Gas plant cost: 2×TTF + 0.4×EUA (EUR/MWh)", "unit": "price", "dp": 2, "source": "Calculated"}, gen_cost(ttf, eua))
    if spark:
        series_add("en:spark", {**meta, "name": "Clean spark spread DE (EUR/MWh)", "unit": "level", "dp": 1, "sign": True, "source": "Calculated"}, spark)
    if storage:
        series_add("en:storage", {**meta, "name": "EU gas storage (% full)", "unit": "pct", "dp": 1, "suffix": "%", "source": "GIE AGSI"}, storage)
    if dev:
        series_add("en:storage_dev", {**meta, "name": "EU storage vs 5y average (pp)", "unit": "pct", "dp": 1, "suffix": "pp", "sign": True, "source": "Calculated (GIE AGSI)"}, dev)
    return {"risk": risk_score(ttf, vol, dev, eua, spark), "storage_season": seasonal(storage) if storage else None,
            "credit": {"text": "Idea from Clifford Pang's European Cross-Commodity Risk Monitor (MIT)",
                       "url": "https://github.com/cliffordpang0/EU-energy-data-LLM-automation"}}
