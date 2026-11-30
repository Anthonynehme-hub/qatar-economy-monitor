import datetime as dt, threading
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import monitor as m

COOLDOWN_S = 300
st.set_page_config(page_title="Qatar Economy Monitor", page_icon="📊", layout="wide")
THEMES = ["Government spending", "Non-hydrocarbon growth and business demand", "LNG and the broader economy", "Riyal purchasing power"]
COL = {"gov_exp": "#7a1f3d", "nonhydro": "#1d6f8a", "construction": "#c27c0e", "lng": "#3b7d3b", "gdp": "#333333", "cpi": "#b3261e", "reer": "#5a4fcf", "neer": "#0f8b8d"}

@st.cache_resource
def shared():
    """Server-side state shared by all visitors: data, cooldown clock, last outcome."""
    return {"lock": threading.Lock(), "state": m.load_state(), "last_run": 0.0, "last_entry": None}

S = shared()

def run_refresh(trigger):
    with S["lock"]:
        wait = COOLDOWN_S - (dt.datetime.now().timestamp() - S["last_run"])
        if wait > 0:
            return None, int(wait)
        S["last_run"] = dt.datetime.now().timestamp()
        try:
            S["state"], S["last_entry"] = m.refresh(S["state"], trigger=trigger)
            m.save_state(S["state"])
        except Exception as e:  # noqa: BLE001
            S["last_entry"] = {"time": m.now().isoformat(timespec="seconds"), "trigger": trigger, "outcome": "ERROR", "detail": str(e)[:300], "series": {}}
        return S["last_entry"], 0

if not S["state"]["series"]:                       # first start on a fresh server: fetch once
    run_refresh("first-load")

state = S["state"]

# ------------------------------------------------------------------ header
st.title("Qatar Economy Monitor")
st.markdown("**How are government spending and LNG activity moving alongside Qatar's non-hydrocarbon economy and business demand, "
            "and how is the Qatari riyal's purchasing power changing at home and abroad?**")
st.caption("Built for International Finance (FINC 470). Official sources only; every chart states its source, units, frequency and transformation. "
           "Prepared as a demand read for sellers of construction equipment, power tools and HVAC products.")

c1, c2, c3 = st.columns([2, 2, 3])
ph1, ph2 = c1.empty(), c2.empty()
def show_times():
    ph1.markdown("**Last successful refresh (all series passed)**\n\n#### " + m.fmt_ts(state.get("last_success")))
    ph2.markdown("**Last refresh attempt**\n\n#### " + m.fmt_ts(state.get("last_attempt")))
show_times()
with c3:
    if st.button("Refresh data", help="Checks every source now, validates it and updates the charts. Shared 5-minute cooldown protects the data providers."):
        with st.spinner("Checking sources..."):
            entry, wait = run_refresh("button")
        if entry is None:
            st.warning(f"A refresh ran recently. Please wait {wait} s before checking again (shared cooldown protects the data providers).")
        else:
            state = S["state"]; show_times()
            msg = {"SUCCESS_UPDATED": ("success", "All sources checked and validated. New or revised observations were loaded."),
                   "SUCCESS_NO_NEW_DATA": ("success", "All sources checked and validated. The sources have released no new observations."),
                   "FAILED_PARTIAL": ("error", "Some sources failed validation or could not be reached. Their last verified data are kept and flagged below; the success timestamp did not advance."),
                   "ERROR": ("error", "Refresh error: " + entry.get("detail", ""))}[entry["outcome"]]
            getattr(st, msg[0])(f"{entry['outcome']} at {m.fmt_ts(entry['time'])}. {msg[1]}")
    last = S["last_entry"]
    if last:
        st.caption(f"Latest check: {last['outcome']} ({last['trigger']}) at {m.fmt_ts(last['time'])}")

failed = [sid for sid, s in state["series"].items() if s.get("status") == "failed"]
if failed:
    st.error("Source problem: " + ", ".join(m.SERIES[s]["title"] for s in failed) + ". Charts show the last verified data.")

# ------------------------------------------------------------------ helpers
def todate(p):
    if "-Q" in p:
        return dt.date(int(p[:4]), 3 * (int(p[-1]) - 1) + 1, 1)
    if len(p) == 7:
        return dt.date(int(p[:4]), int(p[5:]), 1)
    return dt.date(int(p), 1, 1)

def frame(sid):
    pts = state["series"].get(sid, {}).get("points", [])
    if not pts:
        return pd.DataFrame(columns=["date", "value", "period"])
    df = pd.DataFrame(pts); df["date"] = pd.to_datetime(df["period"].map(todate))
    step = {"Quarterly": "QS", "Monthly": "MS", "Annual": "YS"}[m.SERIES[sid]["freq"]]
    full = pd.date_range(df["date"].min(), df["date"].max(), freq=step)
    df = df.set_index("date").reindex(full)       # missing periods become gaps (NaN), never interpolated
    df.index.name = "date"; df = df.reset_index()
    df["period"] = df["period"].fillna("no data")
    return df

def chart(sids, key, height=330, zero=True):
    fig = go.Figure()
    for sid in sids:
        d = frame(sid); meta = m.SERIES[sid]
        dash = "dot" if (len(sids) > 1 and sid == sids[-1]) else "solid"
        if meta["freq"] == "Annual" and meta["kind"] == "growth":
            fig.add_bar(x=d["date"], y=d["value"], name=meta["title"], marker_color=COL[sid], customdata=d["period"],
                        hovertemplate="%{customdata}: %{y:.2f}<extra>" + meta["title"] + "</extra>")
        else:
            fig.add_scatter(x=d["date"], y=d["value"], name=meta["title"], mode="lines+markers", connectgaps=False, line=dict(color=COL[sid], dash=dash, width=2),
                            marker=dict(size=4), customdata=d["period"], hovertemplate="%{customdata}: %{y:.2f}<extra>" + meta["title"] + "</extra>")
    if zero and all(m.SERIES[s]["kind"] == "growth" for s in sids):
        fig.add_hline(y=0, line_width=1, line_color="#888")
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.25), yaxis_title=m.SERIES[sids[0]]["unit"],
                      xaxis=dict(rangeselector=dict(buttons=[dict(count=2, label="2 yrs", step="year", stepmode="backward"), dict(count=5, label="5 yrs", step="year", stepmode="backward"), dict(step="all", label="All")]),
                                 range=None))
    st.plotly_chart(fig, width="stretch", key=key)

def facts(sid):
    meta, s = m.SERIES[sid], state["series"].get(sid, {})
    pts = s.get("points", [])
    first, lastp = (min(p["period"] for p in pts), max(p["period"] for p in pts)) if pts else ("-", "-")
    age = m.staleness(sid, s)
    flag = ""
    if s.get("status") == "failed":
        flag = f" | **SOURCE FAILED, showing last verified data:** {s.get('error')}"
    elif age:
        flag = f" | **Stale at source:** latest observation is about {age // 30} months old although the refresh succeeded"
    pub = s.get("published")
    st.caption(f"**{meta['title']}**: unit {meta['unit']} | frequency {meta['frequency'] if 'frequency' in meta else meta['freq']} | coverage {first} to {lastp} | **latest observation period {lastp}** | "
               f"source last updated {str(pub)[:10] if pub else 'not exposed by source'} | checked {m.fmt_ts(s.get('last_checked'))}{flag}")
    st.caption(f"Source: [{meta['source']}]({meta['url']}) ({meta['table']}). Transformation: {meta['transform']}. Scope: {meta['scope']}.")

def val(sid, period=None):
    pts = state["series"].get(sid, {}).get("points", [])
    if not pts: return None, None
    p = max(pts, key=lambda x: x["period"]) if period is None else next((x for x in pts if x["period"] == period), None)
    return (p["period"], p["value"]) if p else (None, None)

# ------------------------------------------------------------------ reading
st.header("Reading of the latest data")
bits = []
pg, vg = val("gdp"); pn, vn = val("nonhydro"); pc, vc = val("construction"); pi, vi = val("cpi"); pl, vl = val("lng"); pe, ve = val("gov_exp")
if pg: bits.append(f"**Growth.** Real GDP changed {vg:+.1f}% y/y in {pg}; the non-hydrocarbon economy changed {vn:+.1f}% (derived as GDP minus Mining and Quarrying). "
                    f"The gap between the two reflects mining and quarrying (oil and gas extraction), the part excluded from the non-hydrocarbon measure.")
if pc: bits.append(f"**Business demand proxy.** Real construction value added moved {vc:+.1f}% y/y in {pc}. This is output already produced, so it shows current activity rather than future orders. "
                   f"The official monthly building-permit series that would signal future demand stops in December 2023 and cannot be refreshed, so it is not used. For sellers of construction equipment, power tools and HVAC products, a falling construction line would be a caution flag for near-term demand, not a forecast of orders. Note that the National Planning Council reports construction growing 6.2% in Q1 2026, so this portal-based proxy is not decisive (see the reconciliation below).")
if pe: bits.append(f"**Government spending.** Total expenditure changed {ve:+.1f}% in {pe} (annual outturn). Spending and construction rising together is consistent with public projects supporting building activity, but these series alone cannot show that one caused the other.")
if pl: bits.append(f"**LNG.** Export volume was {state['series']['lng']['points'][-1]['level']:.1f} million tonnes in {pl}, roughly flat since 2020. Annual data end before the latest GDP quarter, so they cannot explain the latest GDP swing.")
if pi: bits.append(f"**Riyal at home.** Headline CPI inflation was {vi:+.2f}% y/y in {pi}. Positive inflation means a fixed amount of riyals buys less at home.")
bits.append("**Riyal abroad.** The riyal is pegged to the US dollar (3.64 QAR per 1 USD, [QCB](https://www.qcb.gov.qa/en/pages/exchangerates.aspx)), so its external purchasing power moves with the dollar and with partners' inflation. "
            "A higher effective-rate index means a stronger riyal in trade-weighted terms. The real exchange rate shown is derived against the US dollar from the two countries' CPIs, because no published real effective rate exists for Qatar; the effective-rate line is the nominal IMF index, which ignores inflation differences.")
bits.append("**Reconciliation with the official release (checked manually, not refreshed automatically).** The National Planning Council press release of 31 Aug 2026 ([NPC](https://www.npc.qa/en/media/Pages/news/31082026.aspx)) reports Q1 2026 real GDP -7.0% y/y, hydrocarbon GDP -25.8%, non-hydrocarbon GDP +3.5% and construction +6.2%. "
            "The Open Data Portal activity table used for the GDP, non-hydrocarbon and construction charts (last modified 29 Sep 2026) sums to different values for the same quarter, so the latest points on those three charts do not match the headline release. "
            "Treat the NPC figures as the authoritative headline for Q1 2026 and use the portal charts for direction and earlier history only; the discrepancy is unresolved.")
bits.append("**How to read this.** Series that move together here (spending, construction, GDP) are co-movements. They are consistent with demand links but do not prove causation, and the gaps in release timing mean the latest points describe different periods.")
st.markdown("\n\n".join(bits))

# ------------------------------------------------------------------ themes
st.header("1. Government spending")
chart(["gov_exp"], "gov"); facts("gov_exp")
st.header("2. Non-hydrocarbon growth and business demand")
chart(["nonhydro"], "nh"); facts("nonhydro")
chart(["construction"], "con"); facts("construction")
st.header("3. LNG and the broader economy")
chart(["lng"], "lng", zero=False); facts("lng")
st.markdown("**Real GDP versus non-hydrocarbon GDP (same quarters, same scale; dotted line = non-hydrocarbon)**")
chart(["gdp", "nonhydro"], "gdp"); facts("gdp")
st.header("4. The riyal's purchasing power")
chart(["cpi"], "cpi"); facts("cpi")
chart(["reer"], "reer", zero=False); facts("reer")
chart(["neer"], "neer", zero=False); facts("neer")
st.info("Peg note: the riyal is pegged to the US dollar at 3.64 QAR per 1 USD (quotation: QAR per USD). A bilateral QAR/USD line would be flat, so the charts show a real rate against the dollar (derived from CPIs) and the nominal effective rate. "
        "The real rate (RER) is the nominal rate adjusted for relative inflation; an increase means real appreciation (riyal stronger, exports less price-competitive).")

# ------------------------------------------------------------------ audit
with st.expander("Refresh log and source status"):
    rows = [{"series": s, "status": v.get("status"), "latest": m.latest(v.get("points", [])), "observations": len(v.get("points", [])),
             "last checked": m.fmt_ts(v.get("last_checked")), "last changed": m.fmt_ts(v.get("last_changed")), "error": v.get("error")} for s, v in state["series"].items()]
    st.dataframe(pd.DataFrame(rows), width="stretch")
    for e in reversed(state.get("log", [])[-10:]):
        st.write(f"{m.fmt_ts(e['time'])} | {e['trigger']} | {e['outcome']}")
st.caption("Data are refreshed automatically every day by a scheduled job and on demand with the button. Source code and setup: see README in the project repository.")
