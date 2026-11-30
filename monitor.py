"""Qatar Economy Monitor - data retrieval, transformation, validation and state handling.

All sources are public, key-free APIs:
  * Qatar Open Data Portal (Planning and Statistics Authority / Ministry of Finance datasets), Opendatasoft API v2.1
  * IMF SDMX 2.1 JSON API (api.imf.org)
  * World Bank Indicators API
"""
from __future__ import annotations
import json, hashlib, os, time, datetime as dt
from pathlib import Path
import requests

ODS = "https://www.data.gov.qa/api/explore/v2.1/catalog/datasets/{id}/records"
ODS_PAGE = "https://www.data.gov.qa/explore/dataset/{id}/"
IMF = "https://api.imf.org/external/sdmx/2.1/data/IMF.STA,{flow}/{key}"
WB = "https://api.worldbank.org/v2/country/QAT/indicator/{code}"
BLS = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
GDP_ID = "estimates-of-quarterly-gross-domestic-product-by-economic-activities-at-constant-prices-2018-100-in"
FISCAL_ID = "fiscal-performance"
EXPORT_ID = "export-qe-dataset"
CPI_ID = "consumer-price-index-cpi-by-expenditure-group-monthly"
UA = {"User-Agent": "QatarEconomyMonitor/1.0 (course project; contact via GitHub repo)"}
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
DATA_FILE = Path(__file__).parent / "data" / "latest.json"
DOHA = dt.timezone(dt.timedelta(hours=3), "AST (UTC+3)")

# ---------------------------------------------------------------- series catalogue
SERIES = {
    "gov_exp": dict(theme="Government spending", title="Government expenditure, annual growth",
        unit="% y/y (annual)", freq="Annual", kind="growth",
        transform="Annual total expenditures (QAR million), growth vs previous year = value / value(t-1) - 1",
        scope="General budget actual outturn (Ministry of Finance fiscal performance); annual because no quarterly outturn is published in a machine-readable source",
        source="Qatar Open Data Portal: Fiscal Performance (Ministry of Finance)", url=ODS_PAGE.format(id=FISCAL_ID), table="dataset fiscal-performance, item 'Total Expenditures'", stale_days=540),
    "nonhydro": dict(theme="Non-hydrocarbon growth and business demand", title="Real non-hydrocarbon GDP, y/y",
        unit="% y/y", freq="Quarterly", kind="growth",
        transform="Sum of all real activities (2018 prices, incl. FISIM and import duties) except Mining and Quarrying; growth vs same quarter of previous year",
        scope="Derived proxy for the non-hydrocarbon aggregate (GDP minus Mining and Quarrying, which holds oil and gas extraction)",
        source="Qatar Open Data Portal: Quarterly GDP by economic activity, constant 2018 prices (PSA)", url=ODS_PAGE.format(id=GDP_ID), table="dataset " + GDP_ID, stale_days=200),
    "construction": dict(theme="Non-hydrocarbon growth and business demand", title="Real construction value added, y/y (demand proxy)",
        unit="% y/y", freq="Quarterly", kind="growth",
        transform="Construction value added at constant 2018 prices; growth vs same quarter of previous year",
        scope="Official proxy for construction activity. It measures output already produced, not future demand. The monthly building-permit series on the same portal stops in Dec 2023 and cannot be refreshed",
        source="Qatar Open Data Portal: Quarterly GDP by economic activity, constant 2018 prices (PSA)", url=ODS_PAGE.format(id=GDP_ID), table="dataset " + GDP_ID + ", activity 'Construction'", stale_days=200),
    "lng": dict(theme="LNG and the broader economy", title="LNG export volume, annual",
        unit="million tonnes", freq="Annual", kind="level",
        transform="None (level as published)",
        scope="LNG exports only (product line 'LNG Export'); annual is the highest frequency this source publishes",
        source="Qatar Open Data Portal: Exports by product, QatarEnergy data (PSA)", url=ODS_PAGE.format(id=EXPORT_ID), table="dataset export-qe-dataset, product 'LNG Export'", stale_days=540),
    "gdp": dict(theme="LNG and the broader economy", title="Real GDP, y/y",
        unit="% y/y", freq="Quarterly", kind="growth",
        transform="Sum of all 19 real activities (2018 prices); growth vs same quarter of previous year",
        scope="GDP at market prices, constant 2018 prices",
        source="Qatar Open Data Portal: Quarterly GDP by economic activity, constant 2018 prices (PSA)", url=ODS_PAGE.format(id=GDP_ID), table="dataset " + GDP_ID, stale_days=200),
    "cpi": dict(theme="Riyal purchasing power", title="Headline CPI inflation, y/y (domestic purchasing power)",
        unit="% y/y", freq="Monthly", kind="growth",
        transform="CPI General Index (2018=100); growth vs same month of previous year",
        scope="All items. Higher inflation means a fixed amount of riyals buys fewer goods at home",
        source="Qatar Open Data Portal: CPI by expenditure group, monthly (PSA)", url=ODS_PAGE.format(id=CPI_ID), table="dataset " + CPI_ID + ", group_code 0 (General Index)", stale_days=120),
    "reer": dict(theme="Riyal purchasing power", title="Real exchange rate vs the US dollar (derived)",
        unit="index, Jan 2020 = 100", freq="Monthly", kind="level",
        transform="100 x [Qatar CPI(t) / Qatar CPI(Jan 2020)] / [US CPI-U(t) / US CPI-U(Jan 2020)]. The riyal-dollar rate is fixed, so it cancels out and the index is the ratio of the two countries' price levels in a common currency",
        scope="Substitute: no published real effective rate exists for Qatar (IMF EER holds the nominal index only; World Bank PX.REX.REER has no Qatar values). Increase = real appreciation (Qatari prices rising faster than US prices); decrease = real depreciation. Bilateral against the US only, not trade-weighted",
        source="Qatar Open Data Portal CPI (PSA) and US Bureau of Labor Statistics CPI-U", url="https://data.bls.gov/timeseries/CUUR0000SA0", table="Qatar CPI General Index (dataset " + CPI_ID + ") and BLS series CUUR0000SA0", stale_days=120),
    "neer": dict(theme="Riyal purchasing power", title="Nominal effective exchange rate (monthly, IMF)",
        unit="index, 2010 = 100", freq="Monthly", kind="level",
        transform="None (level as published). Nominal, so it does not adjust for inflation differences and is not the RER",
        scope="Trade-weighted value of the riyal. Higher = stronger riyal. The IMF publishes no real effective rate for Qatar",
        source="IMF Effective Exchange Rate (EER) dataset", url="https://data.imf.org/en/datasets/IMF.STA:EER", table="IMF.STA:EER, QAT.NEER_IX_RY2010_ACW.M", stale_days=120),
}

# ---------------------------------------------------------------- fetchers
def _get(url, params=None, headers=None, tries=3, json_body=None):
    last = None
    for i in range(tries):
        try:
            if json_body is not None:
                r = requests.post(url, json=json_body, headers={**UA, **(headers or {})}, timeout=40)
            else:
                r = requests.get(url, params=params, headers={**UA, **(headers or {})}, timeout=40)
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"request failed after {tries} tries: {url}: {last}")

PUB = {}

def ods_modified(dataset_id):
    try:
        j = _get(ODS.replace("/records", "").format(id=dataset_id)).json()
        return j["metas"]["default"]["modified"]
    except Exception:  # noqa: BLE001
        return None

def ods_rows(dataset_id, where=None):
    rows, off = [], 0
    while True:
        p = {"limit": 100, "offset": off}
        if where:
            p["where"] = where
        j = _get(ODS.format(id=dataset_id), params=p).json()
        part = j.get("results", [])
        rows += part
        if len(part) < 100 or off >= 9900:
            return rows
        off += 100

def imf_series(flow, key):
    r = _get(IMF.format(flow=flow, key=key), params={"dimensionAtObservation": "TIME_PERIOD"}, headers={"Accept": "application/json"})
    return parse_sdmx(r.json())

def parse_sdmx(j):
    od = j["structure"]["dimensions"]["observation"][0]["values"]
    out = {}
    for sk, s in j["dataSets"][0]["series"].items():
        out[sk] = {od[int(i)]["id"]: float(v[0]) for i, v in s["observations"].items() if v and v[0] is not None}
    return out

def wb_rows(code):
    j = _get(WB.format(code=code), params={"format": "json", "per_page": 200}).json()
    return j[1] or []

def bls_cpi(series_id="CUUR0000SA0", start=2019):
    """US CPI-U (all items, not seasonally adjusted) from the BLS public API, in 3-year windows (the keyless limit)."""
    out, y = {}, start
    while y <= now().year:
        body = {"seriesid": [series_id], "startyear": str(y), "endyear": str(min(y + 2, now().year))}
        j = _get(BLS, json_body=body).json()   # POST: the GET form ignores the year range
        if j.get("status") != "REQUEST_SUCCEEDED":
            raise RuntimeError(f"BLS: {j.get('message')}")
        for r in j["Results"]["series"][0]["data"]:
            if r["period"].startswith("M") and r["period"] != "M13" and r["value"] not in ("-", ""):
                out[(int(r["year"]), int(r["period"][1:]))] = float(r["value"])
        y += 3
    return out

def real_rate(qa, us, base=(2020, 1)):
    """Bilateral real exchange rate index vs the USD with a fixed nominal rate: ratio of price levels, base month = 100."""
    ks = sorted(k for k in qa if k in us)
    if base not in qa or base not in us:
        raise RuntimeError("base month missing in CPI data")
    return [(f"{y}-{m:02d}", 100 * (qa[(y, m)] / qa[base]) / (us[(y, m)] / us[base])) for y, m in ks]

# ---------------------------------------------------------------- transformations
def yoy_quarterly(levels: dict[str, float]):
    """levels: {'2025-Q2': value}. Returns [(period, growth_pct, level)] using same quarter of previous year."""
    out = []
    for p in sorted(levels):
        y, q = p.split("-")
        prev = f"{int(y) - 1}-{q}"
        if prev in levels and levels[prev]:
            out.append((p, (levels[p] / levels[prev] - 1) * 100, levels[p]))
    return out

def gdp_levels(rows):
    """Returns (gdp, nonhydro, construction) level dicts keyed 'YYYY-Qn' from the activity table."""
    by = {}
    for r in rows:
        if r.get("value") is None:
            continue
        k = f"{int(r['year'])}-{r['quarter']}"
        by.setdefault(k, {})[r["economic_activity"].strip().lower()] = float(r["value"])
    gdp, nh, con = {}, {}, {}
    for k, acts in by.items():
        if len(acts) < 19:   # incomplete quarter -> treat as a gap rather than a wrong total
            continue
        gdp[k] = sum(acts.values())
        nh[k] = gdp[k] - acts["mining and quarrying"]
        con[k] = acts["construction"]
    return gdp, nh, con

def annual_growth(levels: dict[int, float]):
    return [(str(y), (levels[y] / levels[y - 1] - 1) * 100, levels[y]) for y in sorted(levels) if y - 1 in levels]

def cpi_yoy(rows):
    idx = {}
    for r in rows:
        m = MONTHS[str(r["month"])[:3].lower()]
        idx[(int(r["year"]), m)] = float(r["cpi_index"])
    return [(f"{y}-{m:02d}", (v / idx[(y - 1, m)] - 1) * 100, v) for (y, m), v in sorted(idx.items()) if (y - 1, m) in idx]

def imf_month(p):  # '2026-M09' -> '2026-09'
    return p.replace("-M", "-")

def build_all():
    """Fetch every source. Returns {series_id: {'points': [...]} or {'error': str}} - one failure never blocks the others."""
    res = {}
    PUB.clear()
    def run(ids, fn):
        try:
            out = fn()
            for sid, pts in out.items():
                res[sid] = {"points": pts, "published": PUB.get(sid)}
        except Exception as e:  # noqa: BLE001
            for sid in ids:
                res[sid] = {"error": f"{type(e).__name__}: {e}"[:400]}
    def f_gdp():
        PUB.update(gdp=ods_modified(GDP_ID), nonhydro=ods_modified(GDP_ID), construction=ods_modified(GDP_ID))
        g, nh, c = gdp_levels(ods_rows(GDP_ID))
        pack = lambda t: [dict(period=p, value=v, level=l) for p, v, l in yoy_quarterly(t)]
        return {"gdp": pack(g), "nonhydro": pack(nh), "construction": pack(c)}
    def f_gov():
        PUB["gov_exp"] = ods_modified(FISCAL_ID)
        rows = [r for r in ods_rows(FISCAL_ID) if str(r["item"]).strip().lower() == "total expenditures"]
        return {"gov_exp": [dict(period=p, value=v, level=l) for p, v, l in annual_growth({int(r["year"]): float(r["amount"]) for r in rows})]}
    def f_lng():
        PUB["lng"] = ods_modified(EXPORT_ID)
        rows = [r for r in ods_rows(EXPORT_ID) if str(r["products_description"]).strip().lower() == "lng export"]
        return {"lng": [dict(period=str(r["year"]), value=float(r["value"]), level=float(r["value"])) for r in sorted(rows, key=lambda r: int(r["year"]))]}
    def f_cpi():
        PUB["cpi"] = ods_modified(CPI_ID)
        rows = ods_rows(CPI_ID, where='group_code="0"')
        return {"cpi": [dict(period=p, value=v, level=l) for p, v, l in cpi_yoy(rows)]}
    def f_reer():
        PUB["reer"] = ods_modified(CPI_ID)
        qa = {(int(r["year"]), MONTHS[str(r["month"])[:3].lower()]): float(r["cpi_index"]) for r in ods_rows(CPI_ID, where='group_code="0"')}
        return {"reer": [dict(period=p, value=v, level=v) for p, v in real_rate(qa, bls_cpi())]}
    def f_neer():
        s = imf_series("EER", "QAT.NEER_IX_RY2010_ACW.M")
        obs = next(iter(s.values()))
        return {"neer": [dict(period=imf_month(p), value=v, level=v) for p, v in sorted(obs.items())]}
    run(["gdp", "nonhydro", "construction"], f_gdp); run(["gov_exp"], f_gov); run(["lng"], f_lng)
    run(["cpi"], f_cpi); run(["reer"], f_reer); run(["neer"], f_neer)
    return res

# ---------------------------------------------------------------- validation
RANGES = {"gov_exp": (-40, 60), "nonhydro": (-40, 60), "construction": (-60, 100), "gdp": (-40, 60),
          "lng": (30, 130), "cpi": (-10, 30), "reer": (40, 200), "neer": (50, 250)}
MIN_POINTS = {"gov_exp": 3, "nonhydro": 20, "construction": 20, "gdp": 20, "lng": 4, "cpi": 24, "reer": 24, "neer": 100}

def validate(sid, points, previous=None):
    """Return list of problems (empty = passes)."""
    bad = []
    if len(points) < MIN_POINTS[sid]:
        bad.append(f"only {len(points)} observations (< {MIN_POINTS[sid]})")
    per = [p["period"] for p in points]
    if len(set(per)) != len(per):
        bad.append("duplicate periods")
    lo, hi = RANGES[sid]
    for p in points:
        if not isinstance(p["value"], (int, float)) or p["value"] != p["value"]:
            bad.append(f"non-numeric value at {p['period']}"); break
        if not lo <= p["value"] <= hi:
            bad.append(f"value {p['value']:.2f} outside plausible range [{lo}, {hi}] at {p['period']}"); break
    if previous:
        pl = max(q["period"] for q in previous)
        if per and max(per) < pl:
            bad.append(f"latest period regressed from {pl} to {max(per)}")
        if len(per) < 0.8 * len(previous):
            bad.append(f"series shrank from {len(previous)} to {len(per)} observations")
    return bad

# ---------------------------------------------------------------- state
def now():
    return dt.datetime.now(dt.timezone.utc)

def fmt_ts(iso):
    if not iso:
        return "never"
    t = dt.datetime.fromisoformat(iso).astimezone(DOHA)
    return t.strftime("%d %b %Y, %H:%M ") + "Doha time (UTC+3)"

def empty_state():
    return {"last_success": None, "last_attempt": None, "series": {}, "log": []}

def load_state(path=None):
    try:
        return json.loads(Path(path or DATA_FILE).read_text())
    except Exception:  # noqa: BLE001
        return empty_state()

def save_state(state, path=None):
    path = Path(path or DATA_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1))

def digest(points):
    return hashlib.sha256(json.dumps([(p["period"], round(p["value"], 9)) for p in points]).encode()).hexdigest()[:12]

def refresh(state, trigger="scheduled", fetcher=build_all):
    """Run a refresh against `state` (mutated and returned) with the rule set from the brief:
    - each series validated; failures keep last verified data and are flagged and logged
    - dashboard-wide last_success advances only if ALL series pass
    - an all-pass run with unchanged data is still a success ("no new observations")."""
    t = now().isoformat(timespec="seconds")
    fetched = fetcher()
    entry = {"time": t, "trigger": trigger, "series": {}}
    all_ok, changed = True, False
    for sid in SERIES:
        s = state["series"].setdefault(sid, {"points": [], "status": "never", "error": None})
        r = fetched.get(sid, {"error": "not returned"})
        problems = [r["error"]] if "error" in r else validate(sid, r["points"], s["points"] or None)
        if problems:
            all_ok = False
            s["status"], s["error"], s["last_checked"] = "failed", "; ".join(problems), t
            entry["series"][sid] = {"result": "FAILED", "detail": s["error"], "kept_latest": latest(s["points"])}
            continue
        new_d, old_d = digest(r["points"]), s.get("digest")
        was_new = new_d != old_d
        prev_latest = latest(s["points"])
        s.update(points=r["points"], status="ok", error=None, last_checked=t, digest=new_d, published=r.get("published"))
        if was_new:
            s["last_changed"] = t; changed = True
        entry["series"][sid] = {"result": "updated" if was_new else "unchanged", "latest": latest(r["points"]),
                                "previous_latest": prev_latest, "n": len(r["points"]), "digest": new_d}
    state["last_attempt"] = t
    entry["outcome"] = ("FAILED_PARTIAL" if not all_ok else ("SUCCESS_UPDATED" if changed else "SUCCESS_NO_NEW_DATA"))
    if all_ok:
        state["last_success"] = t
    state["log"] = (state.get("log", []) + [entry])[-60:]
    return state, entry

def latest(points):
    return max((p["period"] for p in points), default=None)

def staleness(sid, s):
    """Flag series whose latest period is older than expected, even when the refresh itself succeeded."""
    lp = latest(s.get("points", []))
    if not lp:
        return None
    y = int(lp[:4])
    if "-Q" in lp:
        end = dt.date(y, int(lp[-1]) * 3, 28)
    elif len(lp) == 7:
        end = dt.date(y, int(lp[5:7]), 28)
    else:
        end = dt.date(y, 12, 28)
    age = (now().date() - end).days
    return age if age > SERIES[sid]["stale_days"] else None
