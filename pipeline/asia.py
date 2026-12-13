"""China / HK / Europe free data sources (best-effort, no keys).

- Eastmoney data center (public JSON): China govt bond yields (CGB 2/5/10/30y),
  China CPI, PPI, PMI, M2, LPR, GDP, trade.
- HK Census and Statistics Department (C&SD) open API: HK CPI, unemployment.
- HKMA: aggregate balance, HKD trade-weighted index (TWI), HIBOR.
- ECB data API: euro area AAA 10y yield (Bund proxy).
"""
from __future__ import annotations

import csv
import io
from datetime import datetime

import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; fi-dashboard/1.0; personal research)"}
TIMEOUT = 30
EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
Hist = list[tuple[str, float]]

# Eastmoney RPTA_WEB_TREASURYYIELD field codes (checked against CI output 2026-12-12:
# 10y-2y field equals 10y minus 2y, US fields match US Treasury values).
CGB_FIELDS = {2: "EMM00588704", 5: "EMM00166462", 10: "EMM00166466", 30: "EMM00166469"}


def _num(x) -> float | None:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def eastmoney(report: str, sort: str, pages: int = 1, size: int = 500) -> list[dict]:
    rows: list[dict] = []
    for page in range(1, pages + 1):
        params = {"reportName": report, "columns": "ALL", "sortColumns": sort, "sortTypes": "-1",
                  "pageNumber": page, "pageSize": size, "source": "WEB", "client": "WEB"}
        r = requests.get(EM_URL, params=params, headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        j = r.json()
        if not j.get("success"):
            raise ValueError(f"eastmoney {report}: {j.get('message')}")
        data = (j.get("result") or {}).get("data") or []
        rows += data
        if len(data) < size:
            break
    return rows


def em_series(rows: list[dict], date_field: str, value_field: str) -> Hist:
    out = [(str(r.get(date_field, ""))[:10], v) for r in rows if (v := _num(r.get(value_field))) is not None]
    return sorted(o for o in out if o[0])


def fetch_cgb() -> dict[str, dict[float, float]]:
    rows = eastmoney("RPTA_WEB_TREASURYYIELD", "SOLAR_DATE", pages=1, size=500)
    daily: dict[str, dict[float, float]] = {}
    for r in rows:
        d = str(r.get("SOLAR_DATE", ""))[:10]
        pts = {t: v for t, f in CGB_FIELDS.items() if (v := _num(r.get(f))) is not None}
        if d and pts:
            daily[d] = pts
    if not daily:
        raise ValueError("CGB: no rows")
    return daily


def parse_censtatd(data: dict, sv: str, sv_desc: str, freq: str, extra: dict | None = None) -> Hist:
    out = []
    for row in data.get("dataSet", []):
        if row.get("sv") != sv or row.get("svDesc") != sv_desc or row.get("freq") != freq:
            continue
        if extra and any(row.get(k) != v for k, v in extra.items()):
            continue
        v = _num(row.get("figure"))
        p = str(row.get("period", ""))
        if v is None or len(p) != 6:
            continue
        out.append((f"{p[:4]}-{p[4:]}-01", v))
    if not out:
        combos = sorted({(r.get("sv"), r.get("svDesc"), r.get("freq")) for r in data.get("dataSet", [])})[:25]
        raise ValueError(f"C&SD: no rows for {sv}/{sv_desc}/{freq}; available: {combos}")
    return sorted(out)


def fetch_censtatd(table: str) -> dict:
    r = requests.get("https://www.censtatd.gov.hk/api/get.php", params={"id": table, "lang": "en", "full_series": "1"},
                     headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def parse_ecb_csv(text: str) -> Hist:
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        if (v := _num(row.get("OBS_VALUE"))) is not None and row.get("TIME_PERIOD"):
            out.append((row["TIME_PERIOD"][:10], v))
    return sorted(out)


def fetch_ecb_10y(start: str) -> Hist:
    url = "https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y"
    r = requests.get(url, params={"format": "csvdata", "startPeriod": start}, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return parse_ecb_csv(r.text)


def hkma_fields(data: dict, fields: list[str]) -> dict[str, Hist]:
    out: dict[str, Hist] = {f: [] for f in fields}
    for rec in (data.get("result") or {}).get("records") or []:
        d = str(rec.get("end_of_date") or rec.get("end_of_day") or "")[:10]
        for f in fields:
            if d and (v := _num(rec.get(f))) is not None:
                out[f].append((d, v))
    return {f: sorted(h) for f, h in out.items()}


def spread(a: Hist, b: Hist) -> Hist:
    """a - b on common dates."""
    bd = dict(b)
    return [(d, v - bd[d]) for d, v in a if d in bd]


def today_iso() -> str:
    return datetime.utcnow().date().isoformat()
