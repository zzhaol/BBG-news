"""Free market data -> site/data/market.json and a text block for the LLM.

Every source is best-effort: a failure is recorded in "errors" and the rest
continues. Nothing here needs a paid key. Quotes are delayed (often ~15 min).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import requests

from . import asia, energy
from .config import SITE_DATA, redact, secret

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (compatible; fi-dashboard/1.0; personal research)"}
TIMEOUT = 40
Hist = list[tuple[str, float]]  # [(YYYY-MM-DD, value)] ascending


# ---------------------------------------------------------------- helpers


def _http_text(url: str, params: dict | None = None) -> str:
    r = requests.get(url, params=params, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return r.content.decode(r.encoding or "utf-8", errors="replace")


def _num(x: Any) -> float | None:
    try:
        v = float(str(x).replace(",", "").strip())
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _value_at_or_before(hist: Hist, day: str) -> float | None:
    for d, v in reversed(hist):
        if d <= day:
            return v
    return None


def summarize(hist: Hist, unit: str) -> dict:
    """last, changes over 1d / 1w / 1m / YTD. yield -> bp, price -> %, else abs."""
    if not hist:
        return {}
    last_d, last = hist[-1]
    ld = date.fromisoformat(last_d)

    def chg(prev: float | None) -> float | None:
        if prev is None:
            return None
        if unit in ("yield", "spread"):
            return round((last - prev) * 100, 1)  # bp
        if unit == "price":
            return round((last / prev - 1) * 100, 2) if prev else None  # %
        return round(last - prev, 4)

    prev_1d = hist[-2][1] if len(hist) > 1 else None
    out = {
        "last": round(last, 4),
        "last_date": last_d,
        "chg_1d": chg(prev_1d),
        "chg_1w": chg(_value_at_or_before(hist, (ld - timedelta(days=7)).isoformat())),
        "chg_1m": chg(_value_at_or_before(hist, (ld - timedelta(days=30)).isoformat())),
        "chg_ytd": chg(_value_at_or_before(hist, f"{ld.year - 1}-12-31")),
    }
    return out


def _trim(hist: Hist, days: int) -> Hist:
    if not hist:
        return hist
    cutoff = (date.fromisoformat(hist[-1][0]) - timedelta(days=days)).isoformat()
    return [(d, round(v, 4)) for d, v in hist if d >= cutoff]


# ---------------------------------------------------------------- Yahoo


def fetch_yahoo(items: list[dict], days: int) -> dict[str, Hist]:
    import yfinance as yf

    import tempfile

    yf.set_tz_cache_location(tempfile.mkdtemp(prefix="yf-tz-"))  # avoid shared sqlite cache locks
    symbols = [i["symbol"] for i in items]
    df = yf.download(symbols, period=f"{max(days // 365 + 1, 1)}y", interval="1d", group_by="ticker",
                     auto_adjust=False, progress=False, threads=False)
    out: dict[str, Hist] = {}
    for s in symbols:
        try:
            col = df[s]["Close"] if len(symbols) > 1 else df["Close"]
            if hasattr(col, "columns"):  # single-ticker MultiIndex shape
                col = col.iloc[:, 0]
            hist = [(idx.strftime("%Y-%m-%d"), float(v)) for idx, v in col.dropna().items()]
            if hist:
                out[s] = hist
        except Exception as exc:  # one bad ticker must not stop the others
            log.warning("yahoo %s: %s", s, exc)
    return out


# ---------------------------------------------------------------- FRED


def parse_fred_csv(text: str) -> Hist:
    rows = list(csv.reader(io.StringIO(text)))
    hist = []
    for row in rows[1:]:
        if len(row) >= 2 and (v := _num(row[1])) is not None:
            hist.append((row[0][:10], v))
    return hist


def fetch_fred(series_id: str, start: date) -> Hist:
    key = secret("FRED_API_KEY", required=False)
    if key:
        r = requests.get(
            "https://api.stlouisfed.org/fred/series/observations",
            params={"series_id": series_id, "api_key": key, "file_type": "json", "observation_start": start.isoformat()},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        return [(o["date"], v) for o in r.json().get("observations", []) if (v := _num(o["value"])) is not None]
    r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": series_id, "cosd": start.isoformat()},
                     headers=UA, timeout=15)
    r.raise_for_status()
    text = r.text
    return parse_fred_csv(text)


def yoy(hist: Hist) -> Hist:
    """Monthly index -> YoY % change."""
    by_month = {d[:7]: v for d, v in hist}
    out = []
    for d, v in hist:
        y, m = int(d[:4]), d[5:7]
        prev = by_month.get(f"{y - 1}-{m}")
        if prev:
            out.append((d, (v / prev - 1) * 100))
    return out


def diff(hist: Hist) -> Hist:
    return [(hist[i][0], hist[i][1] - hist[i - 1][1]) for i in range(1, len(hist))]


# ---------------------------------------------------------------- curves

TENOR = re.compile(r"(\d+(?:\.\d+)?)\s*-?\s*(mo|month|m|yr|year|y)\b", re.IGNORECASE)


def tenor_years(label: str) -> float | None:
    m = TENOR.search(label.strip())
    if not m:
        return None
    n = float(m.group(1))
    return round(n / 12, 4) if m.group(2).lower().startswith("m") else n


def parse_curve_csv(text: str, date_fmt: str) -> dict[str, dict[float, float]]:
    """Generic curve CSV: header row starts with a date column, other columns are tenors."""
    rows = list(csv.reader(io.StringIO(text)))
    hi = next((i for i, r in enumerate(rows) if r and r[0].strip().lower() in ("date", "基準日")), None)
    if hi is None:
        raise ValueError("curve CSV: no header row")
    cols = [(j, tenor_years(h)) for j, h in enumerate(rows[hi]) if j > 0]
    out: dict[str, dict[float, float]] = {}
    for r in rows[hi + 1 :]:
        if not r or not r[0].strip():
            continue
        try:
            d = datetime.strptime(r[0].strip(), date_fmt).date().isoformat()
        except ValueError:
            continue
        pts = {t: v for j, t in cols if t is not None and j < len(r) and (v := _num(r[j])) is not None}
        if pts:
            out[d] = pts
    return out


def curve_view(daily: dict[str, dict[float, float]]) -> dict:
    """Latest curve plus 1 week and 1 month ago, on the latest date's tenors."""
    days = sorted(daily)
    last = days[-1]
    ld = date.fromisoformat(last)

    def at(back: int) -> tuple[str, dict[float, float]] | None:
        target = (ld - timedelta(days=back)).isoformat()
        prior = [d for d in days if d <= target]
        return (prior[-1], daily[prior[-1]]) if prior else None

    tenors = sorted(daily[last])
    view = {"date": last, "tenors": tenors, "lines": [{"label": f"{last}", "values": [daily[last][t] for t in tenors]}]}
    for back, name in ((7, "1w ago"), (30, "1m ago")):
        got = at(back)
        if got:
            view["lines"].append({"label": f"{name} ({got[0]})", "values": [got[1].get(t) for t in tenors]})
    return view


def curve_series(daily: dict[str, dict[float, float]], tenor: float) -> Hist:
    return [(d, daily[d][tenor]) for d in sorted(daily) if tenor in daily[d]]


def fetch_ust_curve(today: date) -> dict[str, dict[float, float]]:
    base = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all"
    daily: dict[str, dict[float, float]] = {}
    for y in (today.year - 1, today.year):
        text = _http_text(base.format(y=y), {"type": "daily_treasury_yield_curve", "field_tdr_date_value": y, "page": "", "_format": "csv"})
        daily.update(parse_curve_csv(text, "%m/%d/%Y"))
    if not daily:
        raise ValueError("UST curve: no rows")
    return daily


def fetch_jgb_curve() -> dict[str, dict[float, float]]:
    url = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv"
    text = _http_text(url)
    daily = parse_curve_csv(text, "%Y/%m/%d")
    try:  # current month is in a separate file
        daily.update(parse_curve_csv(_http_text("https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv"), "%Y/%m/%d"))
    except Exception as exc:
        log.warning("jgb current month: %s", exc)
    if not daily:
        raise ValueError("JGB curve: no rows")
    return daily


HIBOR_KEY = re.compile(r"hibor_(?:fixing_)?(overnight|\d+[wm])$")


def parse_hkma(data: dict) -> dict[str, dict[str, float]]:
    """HKMA records -> {date: {tenor: rate}}."""
    recs = (data.get("result") or {}).get("records") or []
    out: dict[str, dict[str, float]] = {}
    for rec in recs:
        d = str(rec.get("end_of_date") or rec.get("end_of_day") or "")[:10]
        pts = {}
        for k, v in rec.items():
            m = HIBOR_KEY.search(k)
            if m and (x := _num(v)) is not None:
                pts["O/N" if m.group(1) == "overnight" else m.group(1).upper()] = x
        if d and pts:
            out[d] = pts
    return out


def fetch_hkma_raw() -> dict:
    url = "https://api.hkma.gov.hk/public/market-data-and-statistics/daily-monetary-statistics/daily-figures-interbank-liquidity"
    r = requests.get(url, params={"pagesize": 400, "sortby": "end_of_date", "sortorder": "desc"}, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def fetch_hkma() -> dict[str, dict[str, float]]:
    url = "https://api.hkma.gov.hk/public/market-data-and-statistics/daily-monetary-statistics/daily-figures-interbank-liquidity"
    r = requests.get(url, params={"pagesize": 400, "sortby": "end_of_date", "sortorder": "desc"}, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    out = parse_hkma(r.json())
    if not out:
        raise ValueError("HKMA: no HIBOR fields in response")
    return out


# ---------------------------------------------------------------- build


def build(cfg: dict, now: datetime | None = None) -> dict:
    mcfg = cfg["market"]
    now = now or datetime.now(timezone.utc)
    days = mcfg.get("history_days", 400)
    start = (now - timedelta(days=days + 400)).date()  # extra year for YoY
    series: dict[str, dict] = {}
    curves: dict[str, dict] = {}
    errors: dict[str, str] = {}
    raw_yahoo: dict[str, Hist] = {}

    def add(key: str, meta: dict, hist: Hist) -> None:
        low_freq = meta.get("freq") in ("M", "Q")
        hist = _trim(hist, days * 5 if low_freq else days)
        if hist:
            summ = summarize(hist, meta["unit"])
            if low_freq:  # monthly data: "1d" = change vs prior release
                summ.update(chg_1w=None, chg_1m=None)
            series[key] = {**meta, **summ, "hist": hist}

    def guard(name: str, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception as exc:
            errors[name] = redact(f"{type(exc).__name__}: {str(exc)}")[:240]
            log.warning("market source %s failed: %s", name, errors[name])

    def do_yahoo() -> None:
        items = mcfg.get("yahoo", [])
        got = fetch_yahoo(items, days)
        raw_yahoo.update(got)
        for i in items:
            if i["symbol"] in got:
                add("y:" + i["symbol"], {"name": i["name"], "group": i["group"], "unit": i["unit"], "source": "Yahoo Finance"}, got[i["symbol"]])
        missing = [i["symbol"] for i in items if i["symbol"] not in got]
        if missing:
            errors["yahoo_missing"] = ", ".join(missing)

    def do_fred() -> None:
        failed: list[str] = []
        timeouts = 0
        for i in mcfg.get("fred", []):
            if timeouts >= 2:  # FRED's public CSV often times out from cloud runners: stop early
                failed.append(f"{i['id']} (skipped)")
                continue
            try:
                hist = fetch_fred(i["id"], start)
                timeouts = 0
            except Exception as exc:
                timeouts += isinstance(exc, (requests.Timeout, requests.ConnectionError))
                failed.append(f"{i['id']} ({type(exc).__name__})")
                continue
            unit = i["unit"]
            if i.get("yoy"):
                hist, unit = yoy(hist), "pct"
            elif i.get("diff"):
                hist, unit = diff(hist), "level"
            add("f:" + i["id"], {"name": i["name"] + (" YoY %" if i.get("yoy") else " (m/m)" if i.get("diff") else ""),
                                 "group": i["group"], "unit": unit, "source": "FRED"}, hist)
        if failed:
            hint = "" if secret("FRED_API_KEY", required=False) else " Add free FRED_API_KEY secret to fix."
            errors["fred"] = "failed: " + ", ".join(failed) + hint

    def do_ust() -> None:
        daily = fetch_ust_curve(now.date())
        curves["ust"] = {"name": "US Treasury par curve", "source": "US Treasury", **curve_view(daily)}
        meta = {"group": "fi", "unit": "yield", "source": "US Treasury"}
        for t, n in ((2, "UST 2y"), (5, "UST 5y"), (10, "UST 10y"), (30, "UST 30y")):
            add(f"ust:{t}y", {**meta, "name": n}, curve_series(daily, t))
        add("ust:0.0833y", {**meta, "name": "UST 1M bill"}, curve_series(daily, round(1 / 12, 4)))
        two, ten, five, thirty = (dict(curve_series(daily, t)) for t in (2, 10, 5, 30))
        add("ust:2s10s", {**meta, "unit": "spread", "name": "UST 2s10s (Treasury)"}, [(d, ten[d] - two[d]) for d in sorted(ten) if d in two])
        add("ust:5s30s", {**meta, "unit": "spread", "name": "UST 5s30s (Treasury)"}, [(d, thirty[d] - five[d]) for d in sorted(thirty) if d in five])

    def do_jgb() -> None:
        daily = fetch_jgb_curve()
        curves["jgb"] = {"name": "JGB curve", "source": "Japan MOF", **curve_view(daily)}
        meta = {"group": "fi", "unit": "yield", "source": "Japan MOF"}
        for t, n in ((2, "JGB 2y"), (10, "JGB 10y"), (30, "JGB 30y")):
            add(f"jgb:{t}y", {**meta, "name": n}, curve_series(daily, t))

    def do_hkma() -> None:
        raw = fetch_hkma_raw()
        daily = parse_hkma(raw)
        if not daily:
            raise ValueError("HKMA: no HIBOR fields in response")
        last = max(daily)
        curves["hibor"] = {"name": "HIBOR fixings", "source": "HKMA", "date": last,
                           "tenors": list(daily[last]), "lines": [{"label": last, "values": list(daily[last].values())}]}
        meta = {"group": ["fi", "chinahk"], "unit": "yield", "source": "HKMA"}
        for t in ("O/N", "1M", "3M"):
            add(f"hibor:{t}", {**meta, "name": f"HIBOR {t}"}, [(d, daily[d][t]) for d in sorted(daily) if t in daily[d]])
        extra = asia.hkma_fields(raw, ["closing_balance", "twi"])
        add("hkma:aggbal", {"group": "chinahk", "unit": "level", "source": "HKMA", "name": "HK aggregate balance (HK$ mn)"}, extra["closing_balance"])
        add("hkma:twi", {"group": "chinahk", "unit": "price", "source": "HKMA", "name": "HKD trade-weighted index"}, extra["twi"])

    def do_cgb() -> None:
        daily = asia.fetch_cgb()
        curves["cgb"] = {"name": "China govt bond curve", "source": "Eastmoney (ChinaBond)", **curve_view(daily)}
        meta = {"group": ["fi", "chinahk"], "unit": "yield", "source": "Eastmoney"}
        for t in (2, 5, 10, 30):
            add(f"cgb:{t}y", {**meta, "name": f"CGB {t}y"}, curve_series(daily, t))
        ten, two = dict(curve_series(daily, 10)), dict(curve_series(daily, 2))
        add("cgb:2s10s", {**meta, "unit": "spread", "name": "CGB 2s10s"}, [(d, ten[d] - two[d]) for d in sorted(ten) if d in two])

    def do_china_macro() -> None:
        failed = []
        for i in mcfg.get("china_macro", []):
            try:
                rows = asia.eastmoney(i["report"], i["date_field"])
                hist = asia.em_series(rows, i["date_field"], i["field"])
                if not hist:
                    raise ValueError(f"no values in {i['field']}")
                add("cn:" + i["key"], {"name": i["name"], "group": "chinahk", "unit": i.get("unit", "pct"),
                                       "source": "Eastmoney (NBS/PBOC)", "freq": i.get("freq", "M")}, hist)
            except Exception as exc:
                failed.append(f"{i['key']} ({type(exc).__name__}: {str(exc)[:80]})")
        if failed:
            errors["china_macro"] = "failed: " + "; ".join(failed)

    def do_hk_macro() -> None:
        failed = []
        cache: dict[str, dict] = {}
        for i in mcfg.get("hk_macro", []):
            try:
                data = cache.get(i["table"]) or cache.setdefault(i["table"], asia.fetch_censtatd(i["table"]))
                hist = asia.parse_censtatd(data, i["sv"], i["sv_desc"], i["freq"], i.get("filter"))
                add("hk:" + i["key"], {"name": i["name"], "group": "chinahk", "unit": i.get("unit", "pct"),
                                       "source": "HK C&SD", "freq": "M"}, hist)
            except Exception as exc:
                failed.append(f"{i['key']} ({type(exc).__name__}: {str(exc)[:300]})")
        if failed:
            errors["hk_macro"] = "failed: " + "; ".join(failed)

    def do_ecb() -> None:
        add("ecb:10y", {"group": "fi", "unit": "yield", "source": "ECB", "name": "Euro AAA govt 10y (Bund proxy)"},
            asia.fetch_ecb_10y(start.isoformat()))

    def do_spreads() -> None:
        meta = {"group": ["fi", "chinahk"], "unit": "spread", "source": "Calculated"}
        pairs = [("ust:10y", "jgb:10y", "UST 10y − JGB 10y"), ("ust:10y", "cgb:10y", "UST 10y − CGB 10y"),
                 ("cgb:10y", "jgb:10y", "CGB 10y − JGB 10y"), ("ust:10y", "ecb:10y", "UST 10y − Euro AAA 10y")]
        for a, b, name in pairs:
            if a in series and b in series:
                add(f"spr:{a.split(':')[0]}-{b.split(':')[0]}", {**meta, "name": name}, asia.spread(series[a]["hist"], series[b]["hist"]))
        if "hibor:1M" in series and "ust:0.0833y" in series:
            add("spr:hibor-usd1m", {**meta, "name": "HIBOR 1M − UST 1M bill"}, asia.spread(series["hibor:1M"]["hist"], series["ust:0.0833y"]["hist"]))

    guard("yahoo", do_yahoo)
    guard("fred", do_fred)
    if mcfg.get("ust_curve"):
        guard("ust_curve", do_ust)
    if mcfg.get("jgb_curve"):
        guard("jgb_curve", do_jgb)
    if mcfg.get("hkma_hibor"):
        guard("hkma_hibor", do_hkma)
    if mcfg.get("cgb_curve"):
        guard("cgb_curve", do_cgb)
    if mcfg.get("ecb_10y"):
        guard("ecb_10y", do_ecb)
    guard("china_macro", do_china_macro)
    guard("hk_macro", do_hk_macro)
    guard("spreads", do_spreads)
    energy_block = None
    if mcfg.get("energy", True):
        try:
            energy_block = energy.build_into(add, raw_yahoo, now, errors, guard)
        except Exception as exc:
            errors["energy"] = redact(f"{type(exc).__name__}: {exc}")[:240]

    return {"generated_utc": now.isoformat(timespec="seconds"), "series": series, "curves": curves, "errors": errors,
            "energy": energy_block}


def save(data: dict) -> None:
    SITE_DATA.mkdir(parents=True, exist_ok=True)
    (SITE_DATA / "market.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")


def fmt_change(v: float | None, unit: str) -> str:
    if v is None:
        return "n/a"
    if unit in ("yield", "spread"):
        return f"{v:+.1f}bp"
    if unit == "price":
        return f"{v:+.2f}%"
    return f"{v:+.2f}"


def text_block(data: dict) -> str | None:
    """Compact plain-text table for the LLM prompt."""
    rows = []
    seen = set()
    for group in ("fi", "chinahk", "macro", "commodity", "energy"):
        for key, s in data.get("series", {}).items():
            groups = s["group"] if isinstance(s["group"], list) else [s["group"]]
            if group not in groups or key in seen:
                continue
            seen.add(key)
            lab = "vs prior" if s.get("freq") in ("M", "Q") else "1d"
            rows.append(
                f"{s['name'][:30]:<30} {s['last']:>10.3f}  {lab} {fmt_change(s.get('chg_1d'), s['unit']):>9}  "
                f"1w {fmt_change(s.get('chg_1w'), s['unit']):>9}  ({s['last_date']}, {s['source']})"
            )
    if not rows:
        return None
    note = ""
    if data.get("errors"):
        note = "\nUnavailable sources: " + "; ".join(f"{k}" for k in data["errors"])
    return "\n".join(rows) + note
