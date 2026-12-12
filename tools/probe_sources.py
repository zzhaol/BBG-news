"""Temporary: print shape of candidate free data APIs (run in CI only)."""
import json
import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; fi-dashboard/1.0)"}
EM = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def show(name, fn):
    try:
        out = fn()
        print(f"\n### {name}: OK\n{out[:1500]}")
    except Exception as e:
        print(f"\n### {name}: FAIL {type(e).__name__}: {str(e)[:300]}")


def em(report, sort="REPORT_DATE", extra=None):
    def f():
        p = {"reportName": report, "columns": "ALL", "sortColumns": sort, "sortTypes": "-1", "pageNumber": 1, "pageSize": 3, "source": "WEB", "client": "WEB"}
        if extra:
            p.update(extra)
        r = requests.get(EM, params=p, headers=UA, timeout=20)
        r.raise_for_status()
        j = r.json()
        res = j.get("result") or {}
        return json.dumps({"success": j.get("success"), "msg": j.get("message"), "count": res.get("count"), "data": (res.get("data") or [])[:2]}, ensure_ascii=False)
    return f


def get(url, params=None, n=1500):
    def f():
        r = requests.get(url, params=params, headers=UA, timeout=25)
        r.raise_for_status()
        return f"status={r.status_code} type={r.headers.get('content-type')}\n" + r.text[:n]
    return f


show("em treasury yield", em("RPTA_WEB_TREASURYYIELD", "SOLAR_DATE"))
show("em cpi", em("RPT_ECONOMY_CPI"))
show("em ppi", em("RPT_ECONOMY_PPI"))
show("em pmi", em("RPT_ECONOMY_PMI"))
show("em m2", em("RPT_ECONOMY_CURRENCY_SUPPLY"))
show("em lpr", em("RPTA_WEB_RATE", "TRADE_DATE"))
show("em tsf", em("RPT_ECONOMY_SOCIAL_FINANCING"))
show("em gdp", em("RPT_ECONOMY_GDP"))
show("em exports", em("RPT_ECONOMY_CUSTOMS"))
show("em hk cpi", em("RPT_ECONOMYVALUE_HK", "REPORT_DATE", {"filter": '(INDICATOR_ID="EMG00341602")'}))
show("chinabond", get("https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery", {"startDate": "2026-12-01", "endDate": "2026-12-11", "gjqx": "0", "qxId": "ycqx", "locale": "cn_ZH"}, 800))
show("ecb 10y", get("https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y", {"format": "csvdata", "lastNObservations": 3}))
show("hkma liquidity", get("https://api.hkma.gov.hk/public/market-data-and-statistics/daily-monetary-statistics/daily-figures-interbank-liquidity", {"pagesize": 1}))
show("hkma hibor daily", get("https://api.hkma.gov.hk/public/market-data-and-statistics/monthly-statistical-bulletin/er-ir/hk-interbank-ir-daily", {"pagesize": 1}))
show("censtatd cpi", get("https://www.censtatd.gov.hk/api/get.php", {"id": "510-60001", "lang": "en", "param": "N4KQ7SBQ-a4TpGBqpX8A"}, 600))
for sid in ["INTGSTCNM193N", "CHNCPIALLMINMEI", "HKGCPIALLMINMEI", "LRUNTTTTHKQ156S", "IRLTLT01JPM156N"]:
    show("fred csv " + sid, get("https://fred.stlouisfed.org/graph/fredgraph.csv", {"id": sid, "cosd": "2026-01-01"}, 200))
import yfinance as yf
df = yf.download(["CNH=X", "CNY=X", "000300.SS", "000001.SS", "^HSCE", "HSTECH.HK", "2800.HK", "^STOXX50E", "^GDAXI"], period="5d", progress=False, group_by="ticker", threads=False)
print("\n### yahoo extra\n", df.xs("Close", axis=1, level=1).tail(2).T)
