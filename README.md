# Qatar Economy Monitor

Public Streamlit dashboard for International Finance (FINC 470). It tracks government spending, LNG exports, non-hydrocarbon growth, a construction demand proxy, real GDP, CPI inflation and the riyal's effective exchange rates.

## Files
- `app.py` Streamlit dashboard (charts, reading, Refresh button with 5-minute shared cooldown, audit log)
- `monitor.py` retrieval, transformations, validation and state handling (one place for all logic)
- `refresh.py` command-line refresh; run daily by `.github/workflows/refresh.yml`
- `data/latest.json` last verified data and the refresh log (written by the refresh)

## Run locally
```
pip install -r requirements.txt
python refresh.py          # fetch and validate everything
streamlit run app.py
```

## How the refresh works
1. Every series is fetched from its public API (Qatar Open Data Portal, IMF SDMX, World Bank). No keys or credentials are used.
2. Each series is validated (minimum length, no duplicate periods, plausible range, latest period must not move backwards, no sudden shrinkage).
3. A series that fails keeps its last verified data, is flagged on the dashboard and is logged.
4. The dashboard-wide "last successful refresh" advances only if all series pass. A run where nothing changed still counts as a success ("no new observations").
5. The daily GitHub Action commits `data/latest.json`; Streamlit Community Cloud redeploys from that commit. The Refresh button runs the same code on the server, with a shared 5-minute cooldown.

## Change things
- Add or edit a series: `SERIES` (metadata), `build_all()` (fetch), `RANGES`/`MIN_POINTS` (validation) in `monitor.py`.
- Change the schedule: the `cron` line in `.github/workflows/refresh.yml`.
- Change the cooldown: `COOLDOWN_S` in `app.py`.
