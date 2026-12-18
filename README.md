# FICC Radar

A fixed-income market dashboard with a daily AI morning note. It runs 100% on GitHub:

- **GitHub Actions** runs the pipeline on a schedule. Nothing runs on your computer.
- **GitHub Pages** serves the dashboard (static site).
- **Market data** (US, Japan, China, HK, Europe: rates, curves, 10y spreads, FX, equities, commodities, macro) is public and refreshes about every 30 min.
- **Morning note** (07:15 HKT) is built from Bloomberg newsletters in Gmail plus market data, by an LLM.
  Retrieval (RAG): before the LLM call, a BM25 search over the archive of past notes and newsletter cards adds
  related context, so the note can say if a story is new, continuing or reversing.
  The note is **encrypted** before it goes in the repo. The site decrypts it in your browser with a password.
- **Weekly report** (Saturday 09:00 HKT): the LLM sums up the week from the daily notes and the week's market moves.

```
Gmail (label BBG, read-only) ─► clean HTML in memory (EN + JA) ─┐
Yahoo / FRED / US Treasury / Japan MOF / HKMA ─► market.json ───┼─► LLM (Gemini or Claude) ─► AES-GCM encrypt ─► site/data/digests/
                                                                 └────────────────────────────────────────────► GitHub Pages dashboard
```

## Hard rules (do not break)

- Never scrape bloomberg.com or fetch article URLs. Input is only the newsletter email body. Links are kept as text.
- Never commit raw newsletter text, keys, tokens or databases. Only the encrypted note and a run log (counts, no content) are committed.
- Never print newsletter text or note text in Actions logs (logs of a public repo are public). `--dry-run` is blocked in Actions.
- Personal use only. One reader.

## Layout

```
run_daily.py            orchestrator: preflight → ingest → enrich → digest → publish
run_market.py           market data refresh for the dashboard
run_weekly.py           weekly report (Sat 09:00 HKT, idempotent per ISO week)
config.yaml             LLM provider/model, Gmail label, senders, tickers, FRED series
prompts/digest_system.md  system prompt for the note
prompts/letter_analysis.md  prompt for the per-newsletter cards
pipeline/
  gmail.py              Gmail REST API (read-only), refresh-token auth
  clean.py              MIME decode per charset, HTML → text, footer/tracker removal
  market.py             free data sources, each best-effort
  digest.py             prompt build, token estimate (CJK-aware), proportional cut, short link refs
  analysis.py           per-newsletter cards (JSON): effect on 7 markets, plain-language effect, outlook
  rag.py                BM25 retrieval over decrypted past notes/cards (no vector DB)
  weekly.py             weekly report (JSON) from the week's notes + weekly moves
  asia.py               Eastmoney (CGB curve, China macro), HK C&SD, HKMA extras, ECB
  llm.py                provider switch: gemini | anthropic (plain HTTPS, retries, fallback models)
  crypto.py             PBKDF2-SHA256 + AES-256-GCM (same format as site/assets/crypto.js)
  store.py              site/data files (encrypted notes, index, status)
site/                   static dashboard (no build step, no framework)
.github/workflows/      update.yml (schedule + deploy), ci.yml (tests + live data smoke test)
tools/get_refresh_token.py  optional one-time Gmail token helper
tests/                  unit tests; synthetic .eml fixtures (real samples stay local)
```

## First-time setup

### 1. Make the repo public and turn on Pages

GitHub Pages and unlimited Actions minutes are free for **public** repos.

1. Settings → General → Danger zone → Change visibility → Public.
2. Settings → Pages → Build and deployment → Source: **GitHub Actions**.
3. Settings → Code security → turn on **Secret scanning** and **Push protection**.

### 2. Gemini API key (default LLM)

1. Open Google AI Studio → Get API key → Create key.
2. Add GitHub secret `GEMINI_API_KEY` (Settings → Secrets and variables → Actions → New repository secret).

Note: on the free tier, Google can use your inputs to improve its products. To switch provider, change two lines in `config.yaml`:

```yaml
llm:
  provider: anthropic
  model: claude-haiku-5-5
  fallback_models: []
```

and add secret `ANTHROPIC_API_KEY`.

### 3. Gmail setup (read-only, newsletter account)

Use the Gmail account that receives the newsletters. Make a filter that puts Bloomberg mail under label **BBG**.

1. Google Cloud Console → create a project → APIs & Services → Library → enable **Gmail API**.
2. OAuth consent screen → External → add your newsletter Gmail as a test user → scope `.../auth/gmail.readonly`.
3. **Important:** after setup, click **Publish app** ("In production"). In "Testing" mode, refresh tokens expire after 7 days. You will see an "unverified app" warning at sign-in; that is OK for personal use.
4. Credentials → Create credentials → OAuth client ID → type **Web application** → add redirect URI
   `https://developers.google.com/oauthplayground`.
5. Open Google OAuth Playground → gear icon → "Use your own OAuth credentials" → paste client ID and secret.
   In step 1 enter scope `https://www.googleapis.com/auth/gmail.readonly` → Authorize → sign in with the **newsletter** account →
   step 2 "Exchange authorization code for tokens" → copy the **refresh token**.
6. Add GitHub secrets: `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`.

(Option: `python tools/get_refresh_token.py CLIENT_ID CLIENT_SECRET` with a Desktop-app client, one time.)

**Re-auth** (dashboard shows "GmailAuthError" or "refresh token was rejected"): do step 5 again and update `GMAIL_REFRESH_TOKEN`.

### 4. Note password

Make a long password (20+ characters, for example 5 random words). Add secret `DIGEST_PASSWORD`.
On the site, open **Morning note**, enter it, and (optional) tick "Remember on this device".
If you change the password, old notes still need the old password.

### 5. FRED API key (recommended, free)

FRED's public CSV times out from GitHub runners (seen in CI), so FRED series (SOFR, real yields, breakevens,
IG/HY OAS, CPI, payrolls) need a free key. Sign up at fred.stlouisfed.org → My Account → API Keys (email only,
no card). Add secret `FRED_API_KEY`. Without it, the rest of the dashboard still works.

### 6. GIE AGSI key for EU gas storage (free)

The **EU energy** tab needs EU gas storage from GIE AGSI. Register at agsi.gie.eu (email only, no card),
copy the API key from your account page, and add secret `AGSI_API_KEY`. Without it, the tab still shows
gas, carbon and power, and the storage part says "no data".

### 7. First run

Actions → **Update site** → Run workflow. Tick "Build the morning note now" to test the note at once.
The site URL shows in Settings → Pages.

## Schedule and behavior

| What | When | Notes |
|---|---|---|
| Market data + deploy | `7,37 * * * *` (about every 30 min) | GitHub cron can start 5-30 min late. |
| Morning note | from 07:15 HKT (`15 23 * * *` UTC) | Every later run checks "is today's note done?", so a late or dropped cron still gets the note. |
| Retries | max 3 failed tries per HKT day | then it stops until the next day (no spam). |
| EU energy note | weekdays from 07:30 HKT | once per day; max 3 failed tries; "force_energy" in Run workflow builds it now. Encrypted with the note password. |
| Weekly report | from Sat 09:00 HKT | once per ISO week; max 3 failed tries; "force_weekly" in Run workflow builds it now. |

- **Idempotent:** if `site/data/digests/YYYY-MM-DD.json` exists, the run does nothing. Use "force" to rebuild.
- **Window:** newsletters since the last successful note (first run: 26 h; max 7 days).
- **Empty inbox:** publishes a notice: "No newsletters received … check Gmail label/filter".
- **Failure:** the dashboard shows a red banner (stage + error), the run log is in the **Pipeline** tab, and the
  workflow run goes red so GitHub emails you (Settings → Notifications → Actions: "Send notifications for failed workflows only").
  If GitHub Actions itself does not run, there is no alert from this repo; the dashboard header shows the data age.
- **Oversized input:** each newsletter body is cut proportionally from the end (footers first) to fit `max_input_tokens`.
  Token estimate counts CJK characters as 1 token each.
- **LLM errors:** 3 tries with backoff on 429/5xx/network, then the next model in `fallback_models`.
- **Market data:** each source is independent; failures show under Pipeline → Data sources. The note says if market data is missing.
- GitHub disables schedules after 60 days with no repo activity. The daily note commit keeps the repo active.

## Data sources

| Source | What | Key? |
|---|---|---|
| Yahoo Finance | UST futures, ^TNX/^TYX, MOVE, VIX, DXY, USDJPY, USDCNH/CNY, EURUSD, USDHKD, S&P, Nikkei, HSI, HSCEI, HS Tech, CSI 300, Euro Stoxx, oil, gas, metals | no |
| US Treasury | daily par yield curve | no |
| Japan MOF | JGB curve | no |
| Eastmoney data center | CGB 2/5/10/30y (ChinaBond), China CPI, PPI, PMI, M2, LPR, exports, GDP | no |
| HKMA | HIBOR, aggregate balance, HKD TWI | no |
| HK C&SD | HK CPI, unemployment | no |
| ECB | euro area AAA 10y (Bund proxy) | no |
| FRED | SOFR, fed funds, real yields, breakevens, IG/HY OAS, US CPI/PCE/payrolls/claims | free key |
| Yahoo Finance | TTF gas (TTF=F), EUA carbon proxy (CO2.L, SparkChange physical EUA ETC) | no |
| Energy-Charts (Fraunhofer ISE) | German/Lux day-ahead power, daily base average | no |
| GIE AGSI | EU gas storage % full (6 years, for the 5-year seasonal range) | free key |

Calculated: UST−JGB, UST−CGB, CGB−JGB, UST−Euro 10y spreads; HIBOR 1M − UST 1M bill; curve slopes.
EU energy: TTF 30d realised vol, gas plant cost (2 × TTF + 0.4 × EUA), clean spark spread, storage gap to the
5-year average, and a rule-based 0-10 risk score. Only automatic sources are used; German forward power has no
free source and is not shown. The EU energy idea comes from Clifford Pang's
[European Cross-Commodity Risk Monitor](https://github.com/cliffordpang0/EU-energy-data-LLM-automation) (MIT);
this is a new implementation.

## Rebuild a past day

Actions → Update site → Run workflow → tick force, set date `YYYY-MM-DD`. It reads Gmail again for the 26 h before 07:15 HKT that day.

## Add or remove newsletters

Ingestion keys on **sender domain**, not newsletter name. New Bloomberg newsletters flow in automatically if they
come from a domain in `gmail.sender_domains` and have the BBG label. To add a domain, edit `config.yaml`.

## Local development (optional)

```bash
pip install -r requirements.txt
python -m pytest -q
cp .env.example .env    # fill in values for a local test only
python run_daily.py --force --dry-run   # prints the note, writes nothing
python run_market.py && python -m http.server -d site 8000
```

Put real sample newsletters as `tests/fixtures/*.eml` to test the cleaner. They are gitignored (only `synthetic_*.eml` are committed).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Banner: `MissingSecret` | Add the named secret in Settings → Secrets and variables → Actions. |
| Banner: `GmailAuthError` | Re-auth (Gmail setup step 5). Check the consent screen is "In production". |
| Banner: `gemini HTTP 429` | Free-tier quota. Wait, or set a fallback model / switch provider. |
| Notice: no newsletters | Check the Gmail filter adds label BBG, and sender domains in `config.yaml`. |
| Site 404 | Settings → Pages → Source must be "GitHub Actions"; repo must be public on the free plan. |
| A market source fails | See Pipeline tab. Yahoo sometimes blocks cloud IPs; FRED needs `FRED_API_KEY`. |

## Roadmap

- Calls hit-rate tracker: score past note views against later price moves.
- Rates relative-value monitor (curve, fly, swap spread z-scores) and a weekly trade pitch.
- Credit spread monitor; central-bank tone vs yields.
