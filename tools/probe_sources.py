"""Temporary: print shape of C&SD API (run in CI only)."""
import json
import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; fi-dashboard/1.0)"}
for tid in ["510-60001", "210-06101", "310-31001"]:
    try:
        r = requests.get("https://www.censtatd.gov.hk/api/get.php", params={"id": tid, "lang": "en", "full_series": "1"}, headers=UA, timeout=30)
        j = r.json()
        print("\n###", tid, r.status_code, list(j.keys()))
        h = j.get("header", {})
        print("title:", h.get("title"))
        for k, v in j.items():
            if k != "header":
                if isinstance(v, list):
                    print(k, "len", len(v)); print(json.dumps(v[:3], ensure_ascii=False)[:1500]); print(json.dumps(v[-3:], ensure_ascii=False)[:1500])
                else:
                    print(k, json.dumps(v, ensure_ascii=False)[:1500])
    except Exception as e:
        print("###", tid, "FAIL", e)
