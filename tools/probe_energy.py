"""Temporary probe: which EU energy sources answer from GitHub runners."""
import json, time, requests, yfinance as yf

def show(name, fn):
    t = time.time()
    try:
        r = fn()
        print(f"OK   {name} ({time.time()-t:.1f}s): {r}")
    except Exception as e:
        print(f"FAIL {name} ({time.time()-t:.1f}s): {type(e).__name__}: {str(e)[:200]}")

for t in ["TTF=F", "MTF=F", "KEUA", "KRBN", "CO2.L", "CARB.L", "EUAS.L", "BZ=F"]:
    def f(t=t):
        h = yf.Ticker(t).history(period="1mo")
        if h.empty: raise ValueError("empty")
        return f"{len(h)} rows, last {h.index[-1].date()} close {h['Close'].iloc[-1]:.2f}"
    show("yahoo " + t, f)

def ec(path):
    def f():
        r = requests.get("https://api.energy-charts.info/" + path, timeout=20)
        r.raise_for_status(); d = r.json()
        keys = list(d)[:6] if isinstance(d, dict) else type(d).__name__
        n = len(d.get("price", d.get("unix_seconds", []))) if isinstance(d, dict) else "?"
        last = d.get("price", [None])[-1] if isinstance(d, dict) and d.get("price") else None
        return f"keys={keys} n={n} last={last}"
    return f
show("energy-charts DE-LU day-ahead", ec("price?bzn=DE-LU"))
show("energy-charts public_power", ec("public_power?country=de"))

def agsi():
    r = requests.get("https://agsi.gie.eu/api?type=eu&size=1", timeout=20)
    return f"HTTP {r.status_code} {r.text[:150]!r}"
show("agsi no key", agsi)

def ember():
    r = requests.get("https://api.ember-energy.org/v1/", timeout=20)
    return f"HTTP {r.status_code}"
show("ember", ember)
