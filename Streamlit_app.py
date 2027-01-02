import os
import io
import json
import gzip
import time
import gc
import tempfile
import requests
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import local, Lock

import pandas as pd
import streamlit as st

# ============================================================
# AUTO TRADE
# Existing Auto Trade UI and Upstox scanning flow retained.
# Result cards use the approved compact three-row mobile layout.
# Auto mode remains disabled until a tested streaming adapter is added.
# ============================================================

st.set_page_config(page_title="Auto Trade", page_icon="📈", layout="wide", initial_sidebar_state="collapsed")

st.markdown("""
<style>
* { box-sizing: border-box; }
.block-container { width:100% !important; max-width:100% !important; padding:0.55rem 0.45rem 1rem 0.45rem !important; }
.auto-title { text-align:center; font-size:1.55rem; font-weight:800; line-height:1.2; margin:0.2rem 0 0.8rem 0; }
div[data-testid="stHorizontalBlock"] { display:grid !important; grid-template-columns:repeat(3,minmax(0,1fr)) !important; gap:0.45rem !important; width:100% !important; align-items:start !important; }
div[data-testid="stHorizontalBlock"] > div[data-testid="column"] { width:auto !important; min-width:0 !important; max-width:100% !important; flex:initial !important; padding:0 !important; }
div[data-testid="stWidgetLabel"] { min-width:0 !important; }
div[data-testid="stWidgetLabel"] p { font-size:0.78rem !important; font-weight:650 !important; line-height:1.15 !important; margin-bottom:0.18rem !important; overflow-wrap:anywhere !important; }
div[data-testid="stNumberInput"], div[data-testid="stSelectbox"] { width:100% !important; min-width:0 !important; }
div[data-testid="stNumberInput"] input { min-width:0 !important; width:100% !important; padding-left:0.3rem !important; padding-right:0.1rem !important; font-size:0.78rem !important; }
div[data-testid="stSelectbox"] div[role="combobox"] { min-width:0 !important; width:100% !important; font-size:0.76rem !important; }
div[data-testid="stNumberInput"] button { min-width:1.15rem !important; width:1.15rem !important; padding:0 !important; }
div.stButton, div.stButton > button { width:100% !important; min-width:0 !important; }
div.stButton > button { min-height:2.5rem !important; padding:0.25rem 0.12rem !important; font-size:0.72rem !important; white-space:normal !important; line-height:1.1 !important; }
div[data-testid="stToggle"] { min-width:0 !important; padding-top:0.35rem !important; }
div[data-testid="stToggle"] label p { font-size:0.72rem !important; white-space:normal !important; }
.cell-title { font-size:0.82rem; font-weight:700; margin:0 0 0.25rem 0; line-height:1.2; }
hr { margin:0.5rem 0 0.65rem 0 !important; }
.result-list { width:100%; display:flex; flex-direction:column; gap:8px; overflow-x:hidden; }
.result-card { width:100%; border:1.5px solid #92959b; border-radius:12px; overflow:hidden; background:rgba(145,145,145,.035); color:inherit; }
.result-head { padding:5px 8px 4px; border-bottom:1px solid #b8b8b8; display:flex; justify-content:space-between; align-items:flex-start; gap:6px; font-size:13px; line-height:1.25; font-weight:800; }
.result-company { min-width:0; overflow-wrap:anywhere; display:flex; align-items:center; flex-wrap:wrap; gap:6px; }
.margin-value { display:inline-block; font-size:12px; font-weight:900; white-space:nowrap; color:#16803c; }
.result-date { display:block; font-size:11px; font-weight:600; opacity:.78; margin-top:1px; }
.result-meta { flex:0 0 auto; text-align:right; white-space:nowrap; font-size:12px; }
.spread-row { display:grid; grid-template-columns:minmax(0,1.05fr) minmax(0,.88fr) minmax(0,1fr); align-items:center; min-height:43px; border-bottom:1px solid #c8c8c8; }
.spread-row:last-child { border-bottom:0; }
.spread-cell { min-width:0; padding:4px 3px; text-align:center; font-size:12.7px; line-height:1.22; font-weight:750; overflow-wrap:anywhere; }
.spread-label { font-size:11.5px; font-weight:800; opacity:.78; display:block; margin-bottom:1px; }
.spread-value { display:block; }
.result-badge { display:inline-block; border:1px solid currentColor; border-radius:5px; padding:0 4px; margin-left:3px; font-size:10.5px; line-height:1.35; font-weight:900; vertical-align:1px; }
.result-card.ban-row { background:#ffe0e0; border-color:#c62828; color:#780000; }
.result-card.ban-row .spread-row { border-color:#e0aaaa; }
.small-note {font-size:0.78rem; opacity:.8;}
@media (max-width:380px) { .result-head {font-size:12px;padding:5px 6px 4px;} .result-meta {font-size:11px;} .spread-cell {font-size:11.8px;padding:4px 2px;} .spread-label {font-size:10.5px;} }
</style>
""", unsafe_allow_html=True)

st.markdown('<div class="auto-title">📈 Auto Trade</div>', unsafe_allow_html=True)

# ------------------------- UI (locked layout) -------------------------
row1 = st.columns(3, gap="small")
with row1[0]:
    st.markdown('<div class="cell-title">Delta</div>', unsafe_allow_html=True)
    delta_min = st.number_input("Min", min_value=0.05, max_value=0.90, value=0.15, step=0.01, format="%.2f", key="delta_min")
    delta_max = st.number_input("Max", min_value=0.05, max_value=0.90, value=0.20, step=0.01, format="%.2f", key="delta_max")
with row1[1]:
    ratio = st.selectbox("Ratio", ["1:3", "3:10", "1:4", "2:7"], key="ratio")
with row1[2]:
    option = st.selectbox("Option", ["CE", "PE", "Both"], key="option")

# Show only the premium-cap input for the selected option type.
# If Both is selected, show independent CE and PE caps.
st.markdown('<div class="cell-title">Maximum Premium (LTP × Lot Size)</div>', unsafe_allow_html=True)
ce_max_premium = int(st.session_state.get("ce_max_premium", 50000))
pe_max_premium = int(st.session_state.get("pe_max_premium", 50000))
if option == "CE":
    ce_max_premium = st.number_input("CE Max Premium (₹)", min_value=0, max_value=50000, value=ce_max_premium, step=500, key="ce_max_premium")
elif option == "PE":
    pe_max_premium = st.number_input("PE Max Premium (₹)", min_value=0, max_value=50000, value=pe_max_premium, step=500, key="pe_max_premium")
else:
    premium_cols = st.columns(2, gap="small")
    with premium_cols[0]:
        ce_max_premium = st.number_input("CE Max Premium (₹)", min_value=0, max_value=50000, value=ce_max_premium, step=500, key="ce_max_premium")
    with premium_cols[1]:
        pe_max_premium = st.number_input("PE Max Premium (₹)", min_value=0, max_value=50000, value=pe_max_premium, step=500, key="pe_max_premium")

st.divider()
row2 = st.columns(3, gap="small")
with row2[0]:
    expiry = st.selectbox("Expiry", ["Current Month", "Far Month", "Third Month"], key="expiry")
with row2[1]:
    result_value = st.number_input("Result", min_value=-50000, max_value=50000, value=0, step=100, key="result_value")
with row2[2]:
    spread_cost = st.number_input("Cost of Spread", min_value=-50000, max_value=50000, value=0, step=100, key="spread_cost")

st.divider()
row3 = st.columns(3, gap="small")
with row3[0]:
    vol_gap = st.number_input("VOL Gap (%)", min_value=1.0, max_value=30.0, value=2.0, step=0.5, format="%.1f", key="vol_gap")
with row3[1]:
    st.markdown('<div class="cell-title">Auto Scan</div>', unsafe_allow_html=True)
    auto_scan = st.toggle("Auto ON/OFF", value=False, key="auto_scan")

# Keep the two scan actions in their own dedicated row. Each button triggers
# exactly one scanner; neither button shares a click handler with the other.
st.markdown('<div class="cell-title">Choose Scanner</div>', unsafe_allow_html=True)
scan_buttons = st.columns(2, gap="small")
with scan_buttons[0]:
    manual_clicked = st.button("Ratio Scan", type="primary", use_container_width=True, key="ratio_scan_button")
with scan_buttons[1]:
    premium_clicked = st.button("Premium Scan", use_container_width=True, key="premium_scan_button")


# ------------------------- Separate Price Gap Scanner -------------------------
st.divider()
st.markdown("### 📏 Price Gap Scanner")
price_gap_cols = st.columns(2, gap="small")
with price_gap_cols[0]:
    price_gap_min_pct = st.number_input(
        "Minimum Price Gap (%)", min_value=1.0, max_value=15.0,
        value=5.0, step=0.5, format="%.1f", key="price_gap_min_pct"
    )
with price_gap_cols[1]:
    price_gap_clicked = st.button(
        "📏 Price Gap Scan", type="primary", use_container_width=True,
        key="price_gap_scan_button"
    )
st.caption("Ratio, Delta, Result અને Cost of Spread માટે ઉપરના હાલના settings જ લાગુ પડશે. આ Scanner અલગ છે; જૂના scannersની લોજિક બદલાતી નથી.")

# ------------------------- Separate Futures → Options Premium Spiker -------------------------
st.divider()
st.markdown("### ⚡ Futures → Options Premium Spiker")
st.caption("એક જ Manual Scanમાં Current Expiry Futures Value અને CE/PE Option Valueની સરખામણી થશે.")
spiker_cols = st.columns(3, gap="small")
with spiker_cols[0]:
    spiker_threshold = st.number_input("Minimum Option Value (%)", min_value=0.01, max_value=20.00, value=2.00, step=0.01, format="%.2f", key="spiker_threshold_pct")
with spiker_cols[1]:
    spiker_delta_min = st.number_input("Spiker Delta Min", min_value=0.01, max_value=0.55, value=0.01, step=0.01, format="%.2f", key="spiker_delta_min")
with spiker_cols[2]:
    spiker_delta_max = st.number_input("Spiker Delta Max", min_value=0.01, max_value=0.55, value=0.55, step=0.01, format="%.2f", key="spiker_delta_max")
spiker_buttons = st.columns(2, gap="small")
with spiker_buttons[0]:
    spiker_manual_clicked = st.button("⚡ Premium Spiker Scan", type="primary", use_container_width=True, key="spiker_manual_button")
with spiker_buttons[1]:
    spiker_auto_enabled = st.toggle("⚡ Auto Scan ON/OFF", value=False, key="spiker_auto_enabled")

# ------------------------- Quarterly result dates (NSE) -------------------------
@st.cache_data(ttl=21600, show_spinner=False)
def fetch_nse_result_dates(symbol: str) -> dict:
    """Return last filed result date and one upcoming date (confirmed or historical estimate).

    Confirmed dates come from NSE board-meeting records whose purpose mentions
    financial results. Historical actual dates come from NSE corporate announcements.
    When no upcoming meeting is announced, the same calendar-period date from the
    previous year is used as an estimate. This is a best-effort NSE lookup.
    """
    from datetime import date as _date, timedelta as _td
    sym = str(symbol or '').strip().upper()
    empty = {"Last Result Date": "—", "Next Result Date": "—", "Next Result Type": ""}
    if not sym:
        return empty
    try:
        sess = requests.Session()
        sess.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.nseindia.com/",
        })
        sess.get("https://www.nseindia.com/", timeout=3)
        today = _date.today()
        start = today - _td(days=400)
        params = {
            "index": "equities", "symbol": sym,
            "from_date": start.strftime("%d-%m-%Y"),
            "to_date": today.strftime("%d-%m-%Y"),
        }
        ann = sess.get("https://www.nseindia.com/api/corporate-announcements", params=params, timeout=4)
        ann.raise_for_status()
        ann_json = ann.json()
        announcements = ann_json if isinstance(ann_json, list) else ann_json.get("data", []) if isinstance(ann_json, dict) else []
        actual_dates = []
        for item in announcements:
            if not isinstance(item, dict):
                continue
            subject = " ".join(str(item.get(k, "")) for k in ("subject", "desc", "attchmntFile", "sm_name", "attchmntText", "attachment" )).lower()
            if not any(term in subject for term in ("result", "financial", "quarterly", "audited", "unaudited")):
                continue
            raw = (item.get("an_dt") or item.get("date") or item.get("broadcastDate") or item.get("disseminationDateTime") or item.get("sort_date") or item.get("announcementDate") or item.get("exchdisstime"))
            if not raw:
                continue
            dt = pd.to_datetime(raw, errors="coerce", dayfirst=True)
            if pd.notna(dt):
                actual_dates.append(dt.date())
        last_actual = max(actual_dates) if actual_dates else None
        if last_actual:
            empty["Last Result Date"] = last_actual.strftime("%d %b %Y")

        # NSE board-meeting calendar: a scheduled board date is confirmed only
        # when its stated purpose explicitly covers financial results.
        board = sess.get("https://www.nseindia.com/api/corporate-board-meetings",
                         params={"index": "equities", "symbol": sym}, timeout=4)
        board.raise_for_status()
        board_json = board.json()
        meetings = board_json if isinstance(board_json, list) else board_json.get("data", []) if isinstance(board_json, dict) else []
        confirmed = []
        for item in meetings:
            if not isinstance(item, dict):
                continue
            purpose = " ".join(str(item.get(k, "")) for k in ("purpose", "bm_purpose", "desc", "subject")).lower()
            if "result" not in purpose and "financial" not in purpose:
                continue
            raw = (item.get("meetingDate") or item.get("bm_date") or item.get("date") or item.get("meeting_date") or item.get("bm_date_time"))
            dt = pd.to_datetime(raw, errors="coerce", dayfirst=True)
            if pd.notna(dt) and dt.date() >= today:
                confirmed.append(dt.date())
        if confirmed:
            upcoming = min(confirmed)
            empty["Next Result Date"] = upcoming.strftime("%d %b %Y")
            empty["Next Result Type"] = "Confirmed"
        else:
            # User-approved estimate: same calendar date as the corresponding
            # result period last year. If that filing cannot be identified, leave blank.
            target = today - _td(days=365)
            candidates = [d for d in actual_dates if abs((d - target).days) <= 60]
            if candidates:
                estimate = min(candidates, key=lambda d: abs((d - target).days))
                empty["Next Result Date"] = estimate.replace(year=today.year + 1).strftime("%d %b %Y") if estimate.month == target.month and estimate.day == target.day else (estimate + _td(days=365)).strftime("%d %b %Y")
                empty["Next Result Type"] = "Expected"
        return empty
    except Exception:
        return empty


def add_result_dates(frame: pd.DataFrame) -> pd.DataFrame:
    """Enrich result rows once per unique company; never block or alter scan logic."""
    if not isinstance(frame, pd.DataFrame) or frame.empty or "Company" not in frame.columns:
        return frame
    x = frame.copy()
    symbols = list(dict.fromkeys(x["Company"].astype(str).tolist()))
    # Fetch different companies concurrently so result-card enrichment does not
    # add one full sequential NSE network round-trip per company. Per-symbol
    # results remain cached by fetch_nse_result_dates (6 hours).
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=24) as pool:
        fetched = list(pool.map(fetch_nse_result_dates, symbols))
    date_map = dict(zip(symbols, fetched))
    for col in ("Last Result Date", "Next Result Date", "Next Result Type"):
        x[col] = x["Company"].astype(str).map(lambda sym: date_map.get(sym, {}).get(col, "—" if col != "Next Result Type" else ""))
    return x


# ------------------------- Scanner engine -------------------------
RATIOS = {"1:3": (1, 3), "3:10": (3, 10), "1:4": (1, 4), "2:7": (2, 7)}


def spread_value(short_leg: float, long_leg: float, ratio_pair: Tuple[int, int], lot_size: int) -> Tuple[float, str]:
    """Net amount for ratio legs. Positive = Debit; negative = Credit."""
    a, b = ratio_pair
    net_per_unit = (short_leg * a) - (long_leg * b)
    total = round(net_per_unit * int(lot_size), 2)
    return total, ("DEBIT" if total > 0 else "CREDIT" if total < 0 else "ZERO")


def within_limit(amount: float, configured: float) -> bool:
    """Signed input: +amount is max Debit; -amount is max Credit; zero accepts zero only."""
    if configured > 0:
        return 0 <= amount <= configured
    if configured < 0:
        return configured <= amount <= 0
    return amount == 0


def month_expiry_rank(expiries: List[str], selected: str) -> Optional[str]:
    vals = sorted({str(x) for x in expiries if str(x) and str(x).lower() != "nan"})
    if not vals:
        return None
    today = date.today()
    future = []
    for x in vals:
        try:
            d = pd.to_datetime(x).date()
            if d >= today:
                future.append((d, x))
        except Exception:
            pass
    future.sort()
    if not future:
        return None
    idx = {"Current Month": 0, "Far Month": 1, "Third Month": 2}.get(selected, 0)
    # Current/Far/Third are treated as first, second, third listed future expiries in v1.
    return future[min(idx, len(future)-1)][1]


def prepare_chain(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    required = {"symbol", "strike", "option", "expiry", "delta", "iv", "premium", "lot_size"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError("CSVમાં જરૂરી columns નથી: " + ", ".join(sorted(missing)))
    x = df.copy()
    x["option"] = x["option"].astype(str).str.upper()
    x["strike"] = pd.to_numeric(x["strike"], errors="coerce")
    for c in ["delta", "iv", "premium", "lot_size"]:
        x[c] = pd.to_numeric(x[c], errors="coerce")
    x = x.dropna(subset=["strike", "delta", "iv", "premium", "lot_size"])
    # Keep the full option chain: only Base-Strike candidates are Delta-filtered later.
    if cfg["option"] != "Both":
        x = x[x["option"] == cfg["option"]]
    if "ban" not in x.columns:
        x["ban"] = False
    x["ban"] = x["ban"].astype(str).str.lower().isin(["1", "true", "yes", "y", "ban"])
    if "result_date" not in x.columns:
        x["result_date"] = "—"
    return x


def build_company_result(g: pd.DataFrame, cfg: dict) -> List[dict]:
    """Build the same qualifying result using indexed Python records instead of nested pandas iterrows/filtering."""
    ratio_pair = RATIOS[cfg["ratio"]]
    option_rows = []

    selected_options = ("CE", "PE") if cfg["option"] == "Both" else (cfg["option"],)
    for opt in selected_options:
        go = g[g["option"] == opt]
        if go.empty:
            continue
        expiry = month_expiry_rank(go["expiry"].tolist(), cfg["expiry"])
        if not expiry:
            continue

        # Preserve the original strike ordering and first-row behavior for duplicate strikes.
        all_rows = (
            g[(g["option"] == opt) & (g["expiry"].astype(str) == str(expiry))]
            .sort_values("strike")
            .reset_index(drop=True)
        )
        if all_rows.empty:
            continue

        records = all_rows.to_dict("records")
        first_by_strike = {}
        for record in records:
            first_by_strike.setdefault(float(record["strike"]), record)

        # Same median strike step and same candidate delta bounds as the original implementation.
        median_step = all_rows["strike"].diff().dropna().median()
        step_size = float(median_step or 1)
        steps_for_gap = max(step_size, 1)
        abs_min = float(cfg["delta_min"])
        abs_max = float(cfg["delta_max"])

        for base_index, base in enumerate(records):
            base_delta = abs(float(base["delta"]))
            if base_delta < abs_min or base_delta > abs_max:
                continue

            # Ratio Scan is independent of the separate Maximum Premium Scan.
            premium_value = float(base["premium"]) * int(base["lot_size"])

            base_strike_value = float(base["strike"])
            base_iv = float(base["iv"])
            target = None
            # Records are already strike-sorted; stop at the first qualifying higher strike.
            for cand_index in range(base_index + 1, len(records)):
                cand = records[cand_index]
                if float(cand["strike"]) > base_strike_value and float(cand["iv"]) >= base_iv + float(cfg["vol_gap"]):
                    target = cand
                    break
            if target is None:
                continue

            target_strike_value = float(target["strike"])
            gap = float(target_strike_value - base_strike_value)
            base_strike = float(base_strike_value - gap)
            base_leg = first_by_strike.get(base_strike)
            if base_leg is None:
                continue

            def get_pair(first_strike: float, second_strike: float):
                p1 = first_by_strike.get(float(first_strike))
                p2 = first_by_strike.get(float(second_strike))
                if p1 is None or p2 is None:
                    return None
                return p1, p2

            base_pair = get_pair(base_strike, base_strike_value)
            target_pair = get_pair(base_strike_value, target_strike_value)
            if not base_pair or not target_pair:
                continue

            lot_size = int(base["lot_size"])
            base_amt, base_kind = spread_value(float(base_pair[0]["premium"]), float(base_pair[1]["premium"]), ratio_pair, lot_size)
            target_amt, target_kind = spread_value(float(target_pair[0]["premium"]), float(target_pair[1]["premium"]), ratio_pair, lot_size)

            review_matches = []
            steps = int(round(gap / max(steps_for_gap, 1)))
            for n in range(1, max(steps, 1)):
                pair = get_pair(base_strike + n * step_size, base_strike_value + n * step_size)
                if not pair:
                    continue
                amount, kind = spread_value(float(pair[0]["premium"]), float(pair[1]["premium"]), ratio_pair, lot_size)
                review_matches.append({"name": f"R{n}", "amount": amount, "kind": kind})

            eligible_result = []
            for item in [{"name": "BASE", "amount": base_amt, "kind": base_kind}] + review_matches:
                if within_limit(item["amount"], cfg["result_limit"]):
                    eligible_result.append(item)
            if not eligible_result or not within_limit(target_amt, cfg["cost_limit"]):
                continue

            if cfg["result_limit"] >= 0:
                chosen = max(eligible_result, key=lambda z: z["amount"])
            else:
                chosen = min(eligible_result, key=lambda z: z["amount"])

            review_display = None
            if steps >= 1:
                review_display = get_pair(base_strike_value - step_size, target_strike_value - step_size)
            if review_display:
                r_amt, r_kind = spread_value(float(review_display[0]["premium"]), float(review_display[1]["premium"]), ratio_pair, lot_size)
                review_text = f"{review_display[0]['strike']:g}/{review_display[1]['strike']:g}"
                review_price = f"{review_display[0]['premium']:g}/{review_display[1]['premium']:g}"
            else:
                r_amt, r_kind, review_text, review_price = None, "—", "—", "—"

            option_rows.append({
                "Company": str(base["symbol"]), "Option": opt, "Delta": round(float(base["delta"]), 3),
                "Result Date": str(base.get("result_date", "—")), "Targeted Strike": f"{base['strike']:g}/{target['strike']:g}",
                "Targeted Price": f"{base['premium']:g}/{target['premium']:g}", "Targeted D/C": f"{target_kind} ₹{abs(target_amt):,.0f}",
                "Base Strike": f"{base_pair[0]['strike']:g}/{base_pair[1]['strike']:g}", "Base Price": f"{base_pair[0]['premium']:g}/{base_pair[1]['premium']:g}",
                "Base D/C": f"{base_kind} ₹{abs(base_amt):,.0f}", "Review Strike": review_text, "Review Price": review_price,
                "Review D/C": f"{r_kind} ₹{abs(r_amt):,.0f}" if r_amt is not None else "—",
                "Lot Size": lot_size, "Review Name": f"R{max(steps - 1, 0)}" if steps > 1 else "",
                "Matched Spread": chosen["name"], "Matched Amount": chosen["amount"],
                # Targeted spread legs: first strike BUY (a lots), second strike SELL (b lots).
                # Keep these internal fields for the Upstox Margin API calculation.
                "Target Buy Instrument Key": str(target_pair[0].get("instrument_key", "")),
                "Target Sell Instrument Key": str(target_pair[1].get("instrument_key", "")),
                "Target Buy Quantity": int(ratio_pair[0]) * lot_size,
                "Target Sell Quantity": int(ratio_pair[1]) * lot_size,
                "Final Margin": None,
                "Premium Value": round(premium_value, 2), "F&O Ban": bool(base["ban"])
            })

    # Return every qualifying Delta + premium match, not only one winner per stock.
    return option_rows


def run_scanner(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    clean = prepare_chain(df, cfg)
    rows = []
    for _, group in clean.groupby("symbol", sort=False):
        result_rows = build_company_result(group, cfg)
        if result_rows:
            rows.extend(result_rows)
    out = pd.DataFrame(rows)
    if not out.empty:
        # New requested ordering: lowest LTP × Lot Size first, highest last.
        out = out.sort_values("Premium Value", ascending=True, kind="stable").reset_index(drop=True)
    return out


# ------------------------- Upstox market-data adapter -------------------------
UPSTOX_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
INSTRUMENT_MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
UPSTOX_BASE = "https://api.upstox.com/v2"


def upstox_headers():
    if not UPSTOX_TOKEN:
        raise RuntimeError("Render Environmentમાં UPSTOX_ACCESS_TOKEN મળ્યો નથી. Render → Environment તપાસો.")
    return {"Accept": "application/json", "Authorization": f"Bearer {UPSTOX_TOKEN}"}


def iter_json_array_from_gzip(path: str):
    """Yield objects from a top-level JSON array without loading the whole master."""
    decoder = json.JSONDecoder()
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        buffer = ""
        pos = 0
        started = False
        eof = False
        while True:
            if pos > 65536:
                buffer = buffer[pos:]
                pos = 0
            if not eof and len(buffer) - pos < 65536:
                chunk = stream.read(65536)
                if chunk:
                    buffer += chunk
                else:
                    eof = True
            while pos < len(buffer) and buffer[pos].isspace():
                pos += 1
            if not started:
                if pos >= len(buffer):
                    if eof:
                        raise RuntimeError("Instrument master ખાલી છે.")
                    continue
                if buffer[pos] != "[":
                    raise RuntimeError("Upstox instrument masterનું JSON format અપેક્ષા મુજબ નથી.")
                pos += 1
                started = True
                continue
            while pos < len(buffer) and (buffer[pos].isspace() or buffer[pos] == ","):
                pos += 1
            if pos < len(buffer) and buffer[pos] == "]":
                return
            if pos >= len(buffer):
                if eof:
                    return
                continue
            try:
                item, next_pos = decoder.raw_decode(buffer, pos)
            except json.JSONDecodeError:
                if eof:
                    raise RuntimeError("Upstox instrument masterનું JSON અધૂરું છે.")
                chunk = stream.read(65536)
                if chunk:
                    buffer += chunk
                else:
                    eof = True
                continue
            pos = next_pos
            if isinstance(item, dict):
                yield item


@st.cache_data(ttl=None, show_spinner=False)
def load_nse_fo_equity_master() -> pd.DataFrame:
    """Stream the compressed master and retain only NSE equity option contracts."""
    records = []
    with tempfile.NamedTemporaryFile(prefix="upstox_master_", suffix=".json.gz", delete=False) as tmp:
        temp_path = tmp.name
    try:
        with requests.get(INSTRUMENT_MASTER_URL, timeout=(15, 90), stream=True) as response:
            response.raise_for_status()
            with open(temp_path, "wb") as destination:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        destination.write(chunk)
        for item in iter_json_array_from_gzip(temp_path):
            if (item.get("segment") == "NSE_FO"
                    and item.get("underlying_type") == "EQUITY"
                    and item.get("instrument_type") in ("CE", "PE")):
                try:
                    expiry_value = pd.to_datetime(item.get("expiry"), unit="ms", errors="coerce")
                    if pd.isna(expiry_value):
                        continue
                    strike = float(item.get("strike_price"))
                    lot = int(item.get("lot_size"))
                    if not item.get("underlying_key") or not item.get("instrument_key"):
                        continue
                    records.append({
                        "instrument_type": item.get("instrument_type"),
                        "underlying_key": item.get("underlying_key"),
                        "underlying_symbol": item.get("underlying_symbol"),
                        "expiry_date": expiry_value.date().isoformat(),
                        "strike_price": strike,
                        "lot_size": lot,
                        "instrument_key": item.get("instrument_key"),
                    })
                except (TypeError, ValueError, OverflowError):
                    continue
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass
    if not records:
        return pd.DataFrame(columns=["instrument_type", "underlying_key", "underlying_symbol", "expiry_date", "strike_price", "lot_size", "instrument_key"])
    master = pd.DataFrame.from_records(records)
    del records
    gc.collect()
    return master


@st.cache_data(ttl=None, show_spinner=False)
def load_nse_fo_equity_futures_master() -> pd.DataFrame:
    """Separate FUT-only master for Premium Spiker; leaves legacy option master untouched."""
    records = []
    with tempfile.NamedTemporaryFile(prefix="upstox_futures_master_", suffix=".json.gz", delete=False) as tmp:
        temp_path = tmp.name
    try:
        with requests.get(INSTRUMENT_MASTER_URL, timeout=(15, 90), stream=True) as response:
            response.raise_for_status()
            with open(temp_path, "wb") as destination:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        destination.write(chunk)
        for item in iter_json_array_from_gzip(temp_path):
            if (item.get("segment") == "NSE_FO"
                    and item.get("underlying_type") == "EQUITY"
                    and item.get("instrument_type") == "FUT"):
                try:
                    expiry_value = pd.to_datetime(item.get("expiry"), unit="ms", errors="coerce")
                    lot = int(item.get("lot_size"))
                    if pd.isna(expiry_value) or lot <= 0 or not item.get("underlying_key") or not item.get("instrument_key"):
                        continue
                    records.append({
                        "underlying_symbol": item.get("underlying_symbol"),
                        "underlying_key": item.get("underlying_key"),
                        "expiry_date": expiry_value.date().isoformat(),
                        "lot_size": lot,
                        "instrument_key": item.get("instrument_key"),
                    })
                except (TypeError, ValueError, OverflowError):
                    continue
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass
    return pd.DataFrame.from_records(records, columns=["underlying_symbol", "underlying_key", "expiry_date", "lot_size", "instrument_key"])


def get_selected_expiry(group: pd.DataFrame, selected: str) -> Optional[str]:
    dates = sorted({str(v) for v in group["expiry_date"].dropna().tolist() if str(v) >= str(date.today())})
    if not dates:
        return None
    index = {"Current Month": 0, "Far Month": 1, "Third Month": 2}.get(selected, 0)
    # UI choices map to first, second and third available monthly expiries.
    return dates[min(index, len(dates) - 1)]


_HTTP_LOCAL = local()

# A shared request gate prevents all worker threads from hitting the API at once.
# Five workers match the known-fast legacy scanner; a light 50 ms launch spacing
# smooths bursts without adding a long fixed delay to every stock.
_REQUEST_GATE_LOCK = Lock()
_NEXT_REQUEST_AT = 0.0
_GLOBAL_COOLDOWN_UNTIL = 0.0
_MIN_REQUEST_INTERVAL = 0.05


def _wait_for_request_slot() -> None:
    global _NEXT_REQUEST_AT
    while True:
        with _REQUEST_GATE_LOCK:
            now = time.monotonic()
            ready_at = max(_NEXT_REQUEST_AT, _GLOBAL_COOLDOWN_UNTIL)
            if now >= ready_at:
                _NEXT_REQUEST_AT = now + _MIN_REQUEST_INTERVAL
                return
            wait_for = ready_at - now
        time.sleep(min(wait_for, 0.5))


def _apply_global_cooldown(seconds: float) -> None:
    global _GLOBAL_COOLDOWN_UNTIL
    with _REQUEST_GATE_LOCK:
        _GLOBAL_COOLDOWN_UNTIL = max(
            _GLOBAL_COOLDOWN_UNTIL,
            time.monotonic() + max(0.5, float(seconds)),
        )


def _worker_session() -> requests.Session:
    """Reuse one HTTP connection pool per scan worker."""
    session = getattr(_HTTP_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        _HTTP_LOCAL.session = session
    return session


@st.cache_data(ttl=3600, show_spinner=False)
def _get_nfo_trading_holidays(year: int) -> set:
    """Return NSE F&O dates that are not regular trading days, from Upstox calendar."""
    response = requests.get(
        f"{UPSTOX_BASE}/market/holidays",
        headers=upstox_headers(),
        timeout=(4, 12),
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") != "success":
        raise RuntimeError("Upstox market holiday calendar મળ્યું નથી.")
    closed_dates = set()
    for item in payload.get("data") or []:
        try:
            holiday_date = date.fromisoformat(str(item.get("date", "")))
        except ValueError:
            continue
        if holiday_date.year != int(year):
            continue
        opened = {str(x.get("exchange", "")).upper() for x in (item.get("open_exchanges") or []) if isinstance(x, dict)}
        closed = {str(x).upper() for x in (item.get("closed_exchanges") or [])}
        # NFO open on a special session means it is a valid trading day.
        if "NFO" not in opened and ("NFO" in closed or str(item.get("holiday_type", "")).upper() == "TRADING_HOLIDAY"):
            closed_dates.add(holiday_date)
    return closed_dates

def _latest_completed_nfo_trading_day(now_local: datetime) -> date:
    """Find the latest completed NFO trading day, accounting for weekends/holidays."""
    holidays = _get_nfo_trading_holidays(now_local.year)
    candidate = now_local.date()
    # Before today's session opens, today has not completed; use the prior session.
    if now_local.time() < datetime_time(9, 15):
        candidate -= timedelta(days=1)
    for _ in range(15):
        if candidate.weekday() < 5 and candidate not in holidays:
            return candidate
        candidate -= timedelta(days=1)
    raise RuntimeError("છેલ્લો NFO Trading Day શોધી શકાયો નથી.")


def fetch_full_market_quotes(instrument_keys: List[str]) -> dict:
    """Fetch fresh full quotes for up to 500 option instruments in one request."""
    keys = list(dict.fromkeys(str(key) for key in instrument_keys if key))
    if not keys:
        return {}
    if len(keys) > 500:
        raise ValueError("એક Full Market Quotes requestમાં વધુમાં વધુ 500 instruments જ મોકલી શકાય.")

    url = f"{UPSTOX_BASE}/market-quote/quotes"
    params = {"instrument_key": ",".join(keys)}
    headers = upstox_headers()
    session = _worker_session()

    for attempt in range(4):
        _wait_for_request_slot()
        response = session.get(url, params=params, headers=headers, timeout=(4, 15))
        if response.status_code == 401:
            raise RuntimeError("Upstox Access Token અમાન્ય અથવા expire થયો છે. Render Environmentમાં નવો token મૂકો.")
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            try:
                wait_seconds = float(retry_after) if retry_after else (2.0 ** (attempt + 1))
            except (TypeError, ValueError):
                wait_seconds = 2.0 ** (attempt + 1)
            wait_seconds = min(max(wait_seconds, 1.0), 60.0)
            _apply_global_cooldown(wait_seconds)
            if attempt < 3:
                continue
            raise RuntimeError(f"Upstox Full Market Quotes rate limit (429); {wait_seconds:.0f}s cooldown applied.")
        if response.status_code in (500, 502, 503, 504) and attempt < 3:
            time.sleep(0.35 * (2 ** attempt))
            continue
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "success":
            raise RuntimeError(str(payload.get("errors") or payload))
        # API response keys are display symbols; normalize by instrument_token
        # so they match the exact option instrument keys from Option Chain.
        by_instrument = {}
        for quote in (payload.get("data") or {}).values():
            if isinstance(quote, dict) and quote.get("instrument_token"):
                by_instrument[str(quote["instrument_token"])] = quote
        return by_instrument
    return {}


def fetch_one_option_chain(instrument_key: str, expiry_date: str) -> list:
    """Fetch one chain with coordinated 429 cooldown and bounded retries."""
    url = f"{UPSTOX_BASE}/option/chain"
    params = {"instrument_key": instrument_key, "expiry_date": expiry_date}
    headers = upstox_headers()
    session = _worker_session()

    for attempt in range(4):
        _wait_for_request_slot()
        response = session.get(url, params=params, headers=headers, timeout=(4, 12))
        if response.status_code == 401:
            raise RuntimeError("Upstox Access Token અમાન્ય અથવા expire થયો છે. Render Environmentમાં નવો token મૂકો.")
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            try:
                wait_seconds = float(retry_after) if retry_after else (2.0 ** (attempt + 1))
            except (TypeError, ValueError):
                wait_seconds = 2.0 ** (attempt + 1)
            # Respect the server's requested wait and pause every worker together.
            wait_seconds = min(max(wait_seconds, 1.0), 60.0)
            _apply_global_cooldown(wait_seconds)
            if attempt < 3:
                continue
            raise RuntimeError(f"Upstox API rate limit (429); {wait_seconds:.0f}s cooldown applied, retry limit reached.")
        if response.status_code in (500, 502, 503, 504) and attempt < 3:
            time.sleep(0.35 * (2 ** attempt))
            continue
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "success":
            raise RuntimeError(str(payload.get("errors") or payload))
        return payload.get("data", [])
    return []


def fetch_targeted_final_margin(buy_key: str, buy_quantity: int, sell_key: str, sell_quantity: int) -> Optional[float]:
    """Get Upstox basket final_margin for the two Targeted Spread legs (Delivery)."""
    if not buy_key or not sell_key or int(buy_quantity) <= 0 or int(sell_quantity) <= 0:
        return None
    url = f"{UPSTOX_BASE}/charges/margin"
    payload = {
        "instruments": [
            {"instrument_key": str(buy_key), "quantity": int(buy_quantity), "transaction_type": "BUY", "product": "D"},
            {"instrument_key": str(sell_key), "quantity": int(sell_quantity), "transaction_type": "SELL", "product": "D"},
        ]
    }
    session = _worker_session()
    for attempt in range(4):
        _wait_for_request_slot()
        response = session.post(url, json=payload, headers=upstox_headers(), timeout=(4, 15))
        if response.status_code == 401:
            raise RuntimeError("Upstox Access Token અમાન્ય અથવા expire થયો છે. Render Environmentમાં નવો token મૂકો.")
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            try:
                wait_seconds = float(retry_after) if retry_after else (2.0 ** (attempt + 1))
            except (TypeError, ValueError):
                wait_seconds = 2.0 ** (attempt + 1)
            wait_seconds = min(max(wait_seconds, 1.0), 60.0)
            _apply_global_cooldown(wait_seconds)
            if attempt < 3:
                continue
            raise RuntimeError(f"Upstox Margin API rate limit (429); {wait_seconds:.0f}s cooldown applied.")
        if response.status_code in (500, 502, 503, 504) and attempt < 3:
            time.sleep(0.35 * (2 ** attempt))
            continue
        response.raise_for_status()
        result = response.json()
        if result.get("status") != "success":
            raise RuntimeError(str(result.get("errors") or result))
        value = (result.get("data") or {}).get("final_margin")
        return float(value) if value is not None else None
    return None



def build_price_gap_company_result(stock_records: list, cfg: dict, spot_ltp: float) -> List[dict]:
    """Scan each candidate from 15% down to the user's minimum and keep its
    highest qualifying gap. All percentage levels use the validated spot LTP.
    """
    if not stock_records or spot_ltp <= 0:
        return []
    ratio_pair = RATIOS[cfg["ratio"]]
    output = []
    selected_options = ("CE", "PE") if cfg["option"] == "Both" else (cfg["option"],)
    min_pct = float(cfg["price_gap_min_pct"])
    # UI permits half-percent values; include the exact selected minimum.
    pct_levels = []
    pct = 15.0
    while pct >= min_pct - 1e-9:
        pct_levels.append(round(pct, 2))
        pct -= 1.0
    if not pct_levels or abs(pct_levels[-1] - min_pct) > 1e-9:
        pct_levels.append(min_pct)

    for opt in selected_options:
        records = sorted((r for r in stock_records if r["option"] == opt), key=lambda r: float(r["strike"]))
        if len(records) < 2:
            continue
        by_strike = {}
        for r in records:
            by_strike.setdefault(float(r["strike"]), r)
        strikes = sorted(by_strike)
        delta_min, delta_max = float(cfg["delta_min"]), float(cfg["delta_max"])

        def target_for(lower_strike, gap_amount):
            required = float(lower_strike) + gap_amount
            candidates = [k for k in strikes if k >= required - 1e-8]
            return min(candidates) if candidates else None

        for base_strike in strikes:
            base = by_strike[base_strike]
            delta = abs(float(base["delta"]))
            if not (delta_min <= delta <= delta_max):
                continue

            # Highest-to-lowest: the first percentage satisfying every existing
            # Result and Cost of Spread condition is the one retained.
            chosen_level = None
            chosen_target_strike = None
            chosen_qualifying = []
            chosen_display = []
            chosen_gap_amount = None

            for gap_pct in pct_levels:
                gap_amount = float(spot_ltp) * gap_pct / 100.0
                target_strike = target_for(base_strike, gap_amount)
                if target_strike is None or target_strike <= base_strike:
                    continue
                target = by_strike[target_strike]
                target_amount, target_kind = spread_value(
                    float(base["premium"]), float(target["premium"]), ratio_pair, int(base["lot_size"])
                )
                if not within_limit(target_amount, float(cfg["cost_limit"])):
                    continue

                qualifying = []
                display_bases = []
                for lower in strikes:
                    if lower >= base_strike:
                        break
                    upper = target_for(lower, gap_amount)
                    if upper is None:
                        continue
                    lower_row, upper_row = by_strike[lower], by_strike[upper]
                    amount, kind = spread_value(
                        float(lower_row["premium"]), float(upper_row["premium"]),
                        ratio_pair, int(lower_row["lot_size"])
                    )
                    item = (lower, upper, amount, kind, lower_row, upper_row)
                    display_bases.append(item)
                    if within_limit(amount, float(cfg["result_limit"])):
                        qualifying.append(item)
                if not qualifying:
                    continue

                chosen_level = gap_pct
                chosen_target_strike = target_strike
                chosen_qualifying = qualifying
                chosen_display = display_bases[-3:]
                chosen_gap_amount = gap_amount
                break

            if chosen_level is None:
                continue

            target = by_strike[chosen_target_strike]
            target_amount, target_kind = spread_value(
                float(base["premium"]), float(target["premium"]), ratio_pair, int(base["lot_size"])
            )
            chosen = max(chosen_qualifying, key=lambda item: item[2]) if float(cfg["result_limit"]) >= 0 else min(chosen_qualifying, key=lambda item: item[2])
            result = {
                "Company": str(base["symbol"]), "Option": opt,
                "Delta": round(float(base["delta"]), 3), "Result Date": str(base.get("result_date", "—")),
                "Targeted Strike": f"{base_strike:g}/{chosen_target_strike:g}",
                "Targeted Price": f"{float(base['premium']):g}/{float(target['premium']):g}",
                "Targeted D/C": f"{target_kind} ₹{abs(target_amount):,.0f}",
                "Price Gap %": chosen_level,
                "Base Spreads": [
                    {"Strike": f"{lo:g}/{hi:g}", "Price": f"{float(lr['premium']):g}/{float(ur['premium']):g}",
                     "DC": f"{kind} ₹{abs(amount):,.0f}"}
                    for lo,hi,amount,kind,lr,ur in chosen_display
                ],
                "Lot Size": int(base["lot_size"]), "Matched Amount": float(chosen[2]),
                "Target Buy Instrument Key": str(base.get("instrument_key", "")),
                "Target Sell Instrument Key": str(target.get("instrument_key", "")),
                "Target Buy Quantity": int(ratio_pair[0]) * int(base["lot_size"]),
                "Target Sell Quantity": int(ratio_pair[1]) * int(base["lot_size"]),
                "Final Margin": None, "F&O Ban": bool(base.get("ban", False)),
                "Spot LTP": float(spot_ltp), "Price Gap Amount": chosen_gap_amount,
            }
            output.append(result)
    return output

def _scan_one_stock(task):
    """Fetch and calculate one stock; skip redundant pandas cleaning/groupby work."""
    symbol, underlying_key, chosen_expiry, lot_by_key, option_choice, cfg, scan_mode = task
    started = time.perf_counter()
    api_seconds = 0.0
    try:
        if not chosen_expiry:
            return str(symbol), 0, [], "selected expiry not found", False, 0.0, 0.0

        api_started = time.perf_counter()
        chain = fetch_one_option_chain(str(underlying_key), chosen_expiry)
        api_seconds = time.perf_counter() - api_started

        process_started = time.perf_counter()
        stock_records = []
        selected_legs = (("CE", "call_options"), ("PE", "put_options"))
        for item in chain:
            strike = item.get("strike_price")
            if strike is None:
                continue
            for opt, field in selected_legs:
                if option_choice not in ("Both", opt):
                    continue
                leg = item.get(field) or {}
                market = leg.get("market_data") or {}
                greeks = leg.get("option_greeks") or {}
                instrument_key = str(leg.get("instrument_key", ""))
                premium = market.get("ltp")
                delta = greeks.get("delta")
                iv = greeks.get("iv")
                lot = lot_by_key.get(instrument_key)
                if premium is None or delta is None or iv is None or not lot:
                    continue
                stock_records.append({
                    "symbol": str(symbol), "strike": float(strike), "option": opt,
                    "expiry": chosen_expiry, "delta": float(delta), "iv": float(iv),
                    "premium": float(premium), "lot_size": int(lot),
                    "instrument_key": instrument_key,
                    "ban": False, "result_date": ""
                })

        # Fresh-trade validation applies to both Ratio and Premium Scans.
        # During NSE market hours, accept only trades from the last 60 seconds.
        # Outside the regular market session, accept only the latest completed
        # NFO trading day's last trade.
        if stock_records:
            quote_started = time.perf_counter()
            quote_keys = [record.get("instrument_key", "") for record in stock_records]
            if scan_mode == "price_gap":
                quote_keys.append(str(underlying_key))
            quote_by_instrument = fetch_full_market_quotes(quote_keys)
            api_seconds += time.perf_counter() - quote_started

            india_tz = timezone(timedelta(hours=5, minutes=30))
            now_local = datetime.now(india_tz)
            market_open = datetime_time(9, 15)
            # NSE stock derivatives regular session currently closes at 15:45.
            market_close = datetime_time(15, 45)
            holidays = _get_nfo_trading_holidays(now_local.year)
            is_trading_date = now_local.weekday() < 5 and now_local.date() not in holidays
            is_market_session = is_trading_date and market_open <= now_local.time() < market_close
            now_ms = int(now_local.timestamp() * 1000)
            latest_completed_trading_day = None
            if not is_market_session:
                latest_completed_trading_day = _latest_completed_nfo_trading_day(now_local)

            valid_records = []
            for record in stock_records:
                quote = quote_by_instrument.get(record.get("instrument_key", ""))
                if not quote:
                    continue
                try:
                    last_trade_time_ms = int(quote.get("last_trade_time"))
                    fresh_ltp = float(quote.get("last_price"))
                    last_trade_local = datetime.fromtimestamp(last_trade_time_ms / 1000.0, tz=india_tz)
                    age_seconds = (now_ms - last_trade_time_ms) / 1000.0
                except (TypeError, ValueError, OverflowError, OSError):
                    continue

                if fresh_ltp <= 0:
                    continue

                if is_market_session:
                    # During the live NFO session, only a trade from the last 60 seconds is valid.
                    if not (0.0 <= age_seconds <= 60.0):
                        continue
                else:
                    # Outside market hours (pre-open, after close, weekends, holidays),
                    # accept only the latest completed NFO trading day's last trade.
                    if last_trade_local.date() != latest_completed_trading_day or age_seconds < 0:
                        continue

                record["premium"] = fresh_ltp
                valid_records.append(record)
            stock_records = valid_records

        fetched_count = len(stock_records)
        result_records = []
        if stock_records:
            if scan_mode == "premium":
                # Independent Premium Scan: no ratio, spread, target or review calculation.
                for record in stock_records:
                    delta_abs = abs(float(record["delta"]))
                    if delta_abs < float(cfg["delta_min"]) or delta_abs > float(cfg["delta_max"]):
                        continue
                    premium_value = float(record["premium"]) * int(record["lot_size"])
                    cap = float(cfg["ce_max_premium"] if record["option"] == "CE" else cfg["pe_max_premium"])
                    if premium_value <= cap:
                        result_records.append({
                            "Company": record["symbol"], "Option": record["option"],
                            "Delta": round(float(record["delta"]), 3),
                            "Strike": float(record["strike"]), "LTP": float(record["premium"]),
                            "Lot Size": int(record["lot_size"]),
                            "Premium Value": round(premium_value, 2),
                            "Expiry": record["expiry"], "F&O Ban": bool(record["ban"])
                        })
            elif scan_mode == "price_gap":
                spot_quote = quote_by_instrument.get(str(underlying_key))
                if spot_quote:
                    try:
                        spot_ltp = float(spot_quote.get("last_price"))
                        spot_trade_ms = int(spot_quote.get("last_trade_time"))
                        india_tz = timezone(timedelta(hours=5, minutes=30))
                        now_local = datetime.now(india_tz)
                        spot_trade_local = datetime.fromtimestamp(spot_trade_ms / 1000.0, tz=india_tz)
                        spot_age = (now_local.timestamp() * 1000.0 - spot_trade_ms) / 1000.0
                        holidays = _get_nfo_trading_holidays(now_local.year)
                        in_session = (now_local.weekday() < 5 and now_local.date() not in holidays
                                      and datetime_time(9, 15) <= now_local.time() < datetime_time(15, 45))
                        if spot_ltp <= 0 or spot_age < 0:
                            spot_ltp = 0.0
                        elif in_session and spot_age > 60.0:
                            spot_ltp = 0.0
                        elif not in_session and spot_trade_local.date() != _latest_completed_nfo_trading_day(now_local):
                            spot_ltp = 0.0
                    except (TypeError, ValueError, OverflowError, OSError):
                        spot_ltp = 0.0
                    result_records = build_price_gap_company_result(stock_records, cfg, spot_ltp)
                # Calculate only the Targeted Spread basket margin; Base spreads are not sent.
                for result_row in result_records:
                    try:
                        result_row["Final Margin"] = fetch_targeted_final_margin(
                            result_row.get("Target Buy Instrument Key", ""),
                            result_row.get("Target Buy Quantity", 0),
                            result_row.get("Target Sell Instrument Key", ""),
                            result_row.get("Target Sell Quantity", 0),
                        )
                    except Exception:
                        result_row["Final Margin"] = None
            else:
                # Ratio Scan retains the existing spread calculation path.
                stock_df = pd.DataFrame.from_records(stock_records)
                result_records = build_company_result(stock_df, cfg)
                del stock_df
                # Calculate only the Targeted Spread basket margin; Base/Review are not sent.
                for result_row in result_records:
                    try:
                        result_row["Final Margin"] = fetch_targeted_final_margin(
                            result_row.get("Target Buy Instrument Key", ""),
                            result_row.get("Target Buy Quantity", 0),
                            result_row.get("Target Sell Instrument Key", ""),
                            result_row.get("Target Sell Quantity", 0),
                        )
                    except Exception:
                        # Margin lookup failure must not remove or alter a valid scanner result.
                        result_row["Final Margin"] = None
        process_seconds = time.perf_counter() - process_started
        del stock_records, chain, lot_by_key
        return str(symbol), fetched_count, result_records, None, True, api_seconds, process_seconds
    except Exception as exc:
        return str(symbol), 0, [], str(exc), False, api_seconds, max(0.0, time.perf_counter() - started - api_seconds)


def scan_all_stocks_streaming(expiry_choice: str, option_choice: str, cfg: dict, progress, scan_mode: str = "ratio") -> tuple[pd.DataFrame, dict]:
    """Manual scan using cached master, precomputed metadata and rate-aware five workers."""
    scan_started = time.perf_counter()
    master = load_nse_fo_equity_master()
    if master.empty:
        raise RuntimeError("Upstox masterમાં NSE F&O Equity options મળ્યા નથી.")

    tasks = []
    for (symbol, underlying_key), contracts in master.groupby(["underlying_symbol", "underlying_key"], sort=True):
        chosen_expiry = get_selected_expiry(contracts, expiry_choice)
        if not chosen_expiry:
            continue
        lot_by_key = dict(zip(contracts["instrument_key"].astype(str), contracts["lot_size"].astype(int)))
        tasks.append((symbol, underlying_key, chosen_expiry, lot_by_key, option_choice, cfg, scan_mode))

    total = len(tasks)
    matched_rows = []
    errors = []
    fetched_rows = 0
    scanned = 0
    api_seconds_total = 0.0
    process_seconds_total = 0.0
    completed_since_ui = 0

    # Match the legacy fast scanner's five workers. The shared request gate and
    # global 429 cooldown prevent request bursts and coordinated retry storms.
    with ThreadPoolExecutor(max_workers=5, thread_name_prefix="project-a-manual") as executor:
        future_to_symbol = {executor.submit(_scan_one_stock, task): task[0] for task in tasks}
        for number, future in enumerate(as_completed(future_to_symbol), start=1):
            symbol = future_to_symbol[future]
            try:
                returned_symbol, row_count, result_records, error, was_scanned, api_s, process_s = future.result()
                fetched_rows += row_count
                api_seconds_total += api_s
                process_seconds_total += process_s
                if result_records:
                    matched_rows.extend(result_records)
                if was_scanned:
                    scanned += 1
                if error and len(errors) < 8:
                    errors.append(f"{returned_symbol}: {error}")
            except Exception as exc:
                if len(errors) < 8:
                    errors.append(f"{symbol}: {exc}")

            # Updating Streamlit's progress widget for every single stock adds UI overhead.
            # Refresh it every five completions and always on the final stock.
            if number % 5 == 0 or number == total:
                label = "Premium Scan" if scan_mode == "premium" else "Ratio Scan"
                progress.progress(number / max(total, 1), text=f"{label}: {number}/{total} stocks")

    del tasks, future_to_symbol, master
    if not scanned and errors:
        raise RuntimeError("કોઈ શેર સ્કેન થઈ શક્યો નથી. " + " | ".join(errors[:5]))

    results = pd.DataFrame.from_records(matched_rows)
    if not results.empty:
        # Premium Scan order: lowest LTP × Lot Size first. Ratio results retain stable amount order.
        if scan_mode == "premium":
            results = results.sort_values("Premium Value", ascending=True, kind="stable").reset_index(drop=True)
        elif scan_mode == "price_gap":
            results = results.sort_values("Matched Amount", ascending=False, kind="stable").reset_index(drop=True)

    elapsed = time.perf_counter() - scan_started
    stats = {
        "stocks": total, "scanned": scanned, "rows": fetched_rows, "errors": errors,
        "elapsed_seconds": round(elapsed, 2), "api_seconds_sum": round(api_seconds_total, 2),
        "processing_seconds_sum": round(process_seconds_total, 2), "workers": 5
    }
    return results, stats


def _spiker_trade_is_valid(trade_time_ms: int, now_local=None) -> bool:
    """Premium Spiker LTP policy: live trades <=60s during session;
    after session use the latest completed NFO trading day's last trade.
    Works for futures and options, including weekends and exchange holidays.
    """
    india_tz = timezone(timedelta(hours=5, minutes=30))
    now_local = now_local or datetime.now(india_tz)
    try:
        trade_local = datetime.fromtimestamp(int(trade_time_ms) / 1000.0, tz=india_tz)
        age_seconds = (now_local.timestamp() * 1000.0 - int(trade_time_ms)) / 1000.0
    except (TypeError, ValueError, OverflowError, OSError):
        return False
    if age_seconds < 0:
        return False

    holidays = _get_nfo_trading_holidays(now_local.year)
    is_trading_date = now_local.weekday() < 5 and now_local.date() not in holidays
    is_market_session = (
        is_trading_date
        and datetime_time(9, 15) <= now_local.time() < datetime_time(15, 45)
    )
    if is_market_session:
        return age_seconds <= 60.0

    latest_completed_day = _latest_completed_nfo_trading_day(now_local)
    return trade_local.date() == latest_completed_day


def scan_futures_options_premium_spiker(threshold_pct: float, delta_min_value: float, delta_max_value: float, progress=None) -> tuple[pd.DataFrame, dict]:
    """One-pass current-expiry Futures value vs CE/PE option value scan.

    Future Value = Futures LTP * Futures lot size.
    Option Value = Option last-trade LTP * Option lot size.
    Option Value % = Option Value / Future Value * 100.
    Return options at or above the user threshold, sorted highest first.
    """
    if not (0.01 <= float(threshold_pct) <= 20.0):
        raise ValueError("Premium % 0.01 થી 20 વચ્ચે હોવું જોઈએ.")
    if not (0.01 <= float(delta_min_value) <= float(delta_max_value) <= 0.55):
        raise ValueError("Delta Range 0.01 થી 0.55 વચ્ચે સાચી રીતે પસંદ કરો.")

    scan_started = time.perf_counter()
    option_master = load_nse_fo_equity_master()
    future_master = load_nse_fo_equity_futures_master()
    if option_master.empty:
        raise RuntimeError("Upstox Instrument Masterમાં NSE F&O Options મળ્યા નથી.")
    if future_master.empty:
        raise RuntimeError("Instrument Masterમાં NSE stock FUT contracts મળ્યા નથી; futures value ગણતરી શક્ય નથી.")

    rows = []
    errors = []
    scanned = 0
    stock_groups = list(option_master.groupby(["underlying_symbol", "underlying_key"], sort=True))
    total = len(stock_groups)
    india_tz = timezone(timedelta(hours=5, minutes=30))
    now_local = datetime.now(india_tz)
    now_ms = int(now_local.timestamp() * 1000)

    for number, ((symbol, underlying_key), options_for_stock) in enumerate(stock_groups, start=1):
        try:
            future_for_stock = future_master[
                (future_master["underlying_symbol"].astype(str) == str(symbol)) &
                (future_master["underlying_key"].astype(str) == str(underlying_key))
            ]
            common_expiries = sorted(set(options_for_stock["expiry_date"].astype(str)) & set(future_for_stock["expiry_date"].astype(str)))
            common_expiries = [x for x in common_expiries if x >= str(date.today())]
            if not common_expiries:
                raise ValueError("Current expiry માટે matching stock future મળ્યું નથી.")
            chosen_expiry = common_expiries[0]
            future_contracts = future_for_stock[future_for_stock["expiry_date"].astype(str) == chosen_expiry]
            if future_contracts.empty:
                raise ValueError("Matching expiry future contract મળ્યો નથી.")
            future_contract = future_contracts.sort_values("instrument_key").iloc[0]
            future_key = str(future_contract["instrument_key"])
            future_lot = int(future_contract["lot_size"])

            chain = fetch_one_option_chain(str(underlying_key), chosen_expiry)
            option_records = []
            lot_by_key = dict(zip(options_for_stock["instrument_key"].astype(str), options_for_stock["lot_size"].astype(int)))
            for item in chain:
                strike = item.get("strike_price")
                if strike is None:
                    continue
                for opt, field in (("CE", "call_options"), ("PE", "put_options")):
                    leg = item.get(field) or {}
                    key = str(leg.get("instrument_key", ""))
                    greeks = leg.get("option_greeks") or {}
                    delta = greeks.get("delta")
                    lot = lot_by_key.get(key)
                    if not key or delta is None or not lot:
                        continue
                    delta_abs = abs(float(delta))
                    if delta_abs < float(delta_min_value) or delta_abs > float(delta_max_value):
                        continue
                    option_records.append({
                        "Company": str(symbol), "Option": opt, "Strike": float(strike),
                        "Instrument Key": key, "Delta": delta_abs, "Lot Size": int(lot),
                    })

            quote_keys = [future_key] + [r["Instrument Key"] for r in option_records]
            # Full Market Quotes accepts up to 500 keys per request; chunk large chains safely.
            quote_by_key = {}
            for start in range(0, len(quote_keys), 500):
                quote_by_key.update(fetch_full_market_quotes(quote_keys[start:start + 500]))

            future_quote = quote_by_key.get(future_key)
            if not future_quote:
                raise ValueError("Futures quote મળ્યો નથી.")
            try:
                future_ltp = float(future_quote.get("last_price"))
                future_trade_ms = int(future_quote.get("last_trade_time"))
                future_trade_dt = datetime.fromtimestamp(future_trade_ms / 1000.0, tz=india_tz)
                future_age = (now_ms - future_trade_ms) / 1000.0
            except (TypeError, ValueError, OverflowError, OSError):
                raise ValueError("Futures Last Trade LTP/Time અમાન્ય છે.")
            if future_ltp <= 0 or not _spiker_trade_is_valid(future_trade_ms):
                raise ValueError("Futures નો LTP હાલના trading session / latest completed trading day માટે માન્ય નથી.")

            future_value = future_ltp * future_lot
            if future_value <= 0:
                raise ValueError("Futures Value શૂન્ય અથવા અમાન્ય છે.")

            for record in option_records:
                quote = quote_by_key.get(record["Instrument Key"])
                if not quote:
                    continue
                try:
                    option_ltp = float(quote.get("last_price"))
                    trade_ms = int(quote.get("last_trade_time"))
                    trade_dt = datetime.fromtimestamp(trade_ms / 1000.0, tz=india_tz)
                    age_seconds = (now_ms - trade_ms) / 1000.0
                except (TypeError, ValueError, OverflowError, OSError):
                    continue
                if option_ltp <= 0 or not _spiker_trade_is_valid(trade_ms):
                    continue

                option_value = option_ltp * int(record["Lot Size"])
                option_value_pct = (option_value / future_value) * 100.0
                if option_value_pct + 1e-12 < float(threshold_pct):
                    continue
                rows.append({
                    "Company": record["Company"], "Option": record["Option"],
                    "Strike": record["Strike"], "Delta": round(float(record["Delta"]), 3),
                    "Expiry": chosen_expiry, "Futures LTP": round(future_ltp, 2),
                    "Futures Lot Size": future_lot, "Futures Value": round(future_value, 2),
                    "Option LTP": round(option_ltp, 2), "Option Lot Size": int(record["Lot Size"]),
                    "Option Value": round(option_value, 2), "Option Value %": round(option_value_pct, 4),
                    "Last Trade Age (sec)": round(age_seconds, 1),
                })
            scanned += 1
        except Exception as exc:
            if len(errors) < 12:
                errors.append(f"{symbol}: {exc}")
        if progress is not None and (number % 5 == 0 or number == total):
            progress.progress(number / max(total, 1), text=f"Premium Spiker: {number}/{total} stocks")

    result_df = pd.DataFrame.from_records(rows)
    if not result_df.empty:
        result_df = result_df.sort_values("Option Value %", ascending=False, kind="stable").reset_index(drop=True)
    stats = {
        "stocks": total, "scanned": scanned, "rows": len(result_df), "errors": errors,
        "elapsed_seconds": round(time.perf_counter() - scan_started, 2),
    }
    if not scanned and errors:
        raise RuntimeError("કોઈ શેરનો Futures/Options scan સફળ થયો નથી. " + " | ".join(errors[:5]))
    return result_df, stats



# ------------------------- Premium Spiker WebSocket Auto Mode -------------------------
# Upstox Market Data Feed V3 (LTPC). Stream callbacks only update a thread-safe
# in-memory quote cache; Streamlit reads it on its normal rerun cycle.
class _SpikerFeedRegistry:
    def __init__(self):
        self.lock = Lock()
        self.quotes = {}
        self.streamers = []
        self.clients = []  # Keep ApiClient instances alive for the full streamer lifetime.
        self.streamer = None
        self.keys = []
        self.records = []
        self.started = False
        self.error = None
        self.connected_ids = set()
        self.last_message_at = None
        self.last_start_at = 0.0

    @property
    def connected(self):
        return bool(self.connected_ids)

    def on_message(self, message):
        try:
            feeds = message.get("feeds", {}) if isinstance(message, dict) else {}
            received_at = time.time()
            updates = {}
            for key, feed in feeds.items():
                if not isinstance(feed, dict):
                    continue
                ltpc = feed.get("ltpc")
                if ltpc is None:
                    full = feed.get("fullFeed") or feed.get("full_feed") or {}
                    market = full.get("marketFF") or full.get("market_ff") or {}
                    ltpc = market.get("ltpc") or {}
                if not isinstance(ltpc, dict):
                    continue
                ltp, ltt = ltpc.get("ltp"), ltpc.get("ltt")
                if ltp is None or ltt is None:
                    continue
                updates[str(key)] = {"last_price": float(ltp), "last_trade_time": int(ltt), "received_at": received_at}
            if updates:
                with self.lock:
                    self.quotes.update(updates)
                    self.last_message_at = received_at
        except Exception as exc:
            with self.lock:
                self.error = f"WebSocket message parse error: {exc}"

    def mark_open(self, connection_id):
        with self.lock:
            self.connected_ids.add(connection_id)
            self.error = None

    def mark_close(self, connection_id):
        with self.lock:
            self.connected_ids.discard(connection_id)

    def mark_error(self, connection_id, error):
        with self.lock:
            self.connected_ids.discard(connection_id)
            self.error = f"Connection {connection_id + 1}: {error}"

    def snapshot(self):
        with self.lock:
            return dict(self.quotes), bool(self.connected_ids), self.error, self.last_message_at

    def stop(self, clear_quotes=False):
        with self.lock:
            streamers = list(self.streamers)
            self.streamers = []
            self.streamer = None
            self.clients = []
            self.started = False
            self.connected_ids.clear()
        # Disconnect each streamer once; do not separately close ApiClient objects,
        # because the SDK streamer owns the underlying websocket lifecycle.
        for streamer in streamers:
            try:
                streamer.disconnect()
            except Exception:
                pass
        if clear_quotes:
            with self.lock:
                self.quotes.clear()
                self.last_message_at = None


@st.cache_resource(show_spinner=False)
def _get_spiker_feed_registry():
    return _SpikerFeedRegistry()


# Cache the expensive option-chain based subscription universe for one hour.
# A transient WebSocket reconnect must not refetch every symbol and trigger HTTP 429.
@st.cache_data(ttl=3600, show_spinner=False)
def _prepare_spiker_websocket_universe(delta_min_value, delta_max_value):
    option_master = load_nse_fo_equity_master()
    future_master = load_nse_fo_equity_futures_master()
    if option_master.empty or future_master.empty:
        raise RuntimeError("F&O Futures/Options Instrument Master ખાલી છે.")
    records, keys = [], set()
    today = date.today().isoformat()
    for (symbol, underlying_key), group in option_master.groupby(["underlying_symbol", "underlying_key"], sort=True):
        futures = future_master[(future_master["underlying_symbol"].astype(str) == str(symbol)) &
                                (future_master["underlying_key"].astype(str) == str(underlying_key))]
        expiries = sorted(set(group["expiry_date"].astype(str)) & set(futures["expiry_date"].astype(str)))
        expiries = [x for x in expiries if x >= today]
        if not expiries:
            continue
        expiry = expiries[0]
        future_row = futures[futures["expiry_date"].astype(str) == expiry].iloc[0]
        future_key = str(future_row["instrument_key"])
        future_lot = int(future_row["lot_size"])
        keys.add(future_key)
        lot_map = dict(zip(group["instrument_key"].astype(str), group["lot_size"].astype(int)))
        chain = fetch_one_option_chain(str(underlying_key), expiry)
        for item in chain:
            strike = item.get("strike_price")
            if strike is None:
                continue
            for opt, field in (("CE", "call_options"), ("PE", "put_options")):
                leg = item.get(field) or {}
                key = str(leg.get("instrument_key", ""))
                greeks = leg.get("option_greeks") or {}
                delta = greeks.get("delta")
                lot = lot_map.get(key)
                if not key or delta is None or not lot:
                    continue
                delta_abs = abs(float(delta))
                if delta_abs < float(delta_min_value) or delta_abs > float(delta_max_value):
                    continue
                keys.add(key)
                records.append({"Company": str(symbol), "Option": opt, "Strike": float(strike),
                                "Instrument Key": key, "Delta": delta_abs, "Lot Size": int(lot),
                                "Expiry": expiry, "Futures Key": future_key,
                                "Futures Lot Size": future_lot})
    if not keys:
        raise RuntimeError("Current Expiry માટે WebSocket subscription instruments મળ્યા નથી.")
    return sorted(keys), records


def _start_spiker_websocket(registry, delta_min_value, delta_max_value, force_restart=False):
    with registry.lock:
        if registry.started and registry.streamers and not force_restart:
            # A streamer can remain allocated after a transient disconnect. The
            # SDK auto-reconnect handles it; don't create duplicate connections.
            return
    if not UPSTOX_TOKEN:
        raise RuntimeError("UPSTOX_ACCESS_TOKEN મળ્યો નથી.")
    try:
        import upstox_client
    except ImportError as exc:
        raise RuntimeError("Auto Mode માટે requirements.txtમાં upstox-python-sdk install કરો.") from exc

    keys, records = _prepare_spiker_websocket_universe(delta_min_value, delta_max_value)
    groups = [keys[i::2] for i in range(2)]
    groups = [group for group in groups if group]
    if len(groups) > 2:
        raise RuntimeError("Upstox Standard plan પર વધુમાં વધુ 2 WebSocket connections જ ઉપલબ્ધ છે.")

    configuration = upstox_client.Configuration()
    configuration.access_token = UPSTOX_TOKEN
    streamers, clients = [], []
    try:
        for connection_id, group in enumerate(groups):
            client = upstox_client.ApiClient(configuration)
            streamer = upstox_client.MarketDataStreamerV3(client, group, "ltpc")
            streamer.on("open", lambda *args, cid=connection_id: registry.mark_open(cid))
            streamer.on("message", registry.on_message)
            streamer.on("error", lambda error, cid=connection_id: registry.mark_error(cid, error))
            streamer.on("close", lambda *args, cid=connection_id: registry.mark_close(cid))
            try:
                streamer.auto_reconnect(True, 5, 10)
            except Exception:
                pass
            clients.append(client)
            streamers.append(streamer)

        with registry.lock:
            registry.keys = keys
            registry.records = records
            registry.streamers = streamers
            registry.clients = clients
            registry.streamer = streamers[0] if streamers else None
            registry.started = True
            registry.last_start_at = time.time()
            registry.error = None
        for streamer in streamers:
            streamer.connect()
    except Exception as exc:
        for streamer in streamers:
            try:
                streamer.disconnect()
            except Exception:
                pass
        with registry.lock:
            registry.streamers = []
            registry.clients = []
            registry.streamer = None
            registry.started = False
            registry.connected_ids.clear()
            registry.error = str(exc)
        raise RuntimeError(
            "Upstox V3 WebSocket connection નિષ્ફળ. Authorization, Access Token અથવા feed limit તપાસો: " + str(exc)
        ) from exc


def _build_spiker_results_from_stream(registry, threshold_pct):
    quotes, connected, error, last_message_at = registry.snapshot()
    now_ms = int(time.time() * 1000)
    rows = []
    for record in registry.records:
        future_quote = quotes.get(record["Futures Key"])
        option_quote = quotes.get(record["Instrument Key"])
        if not future_quote or not option_quote:
            continue
        future_trade_ms = int(future_quote["last_trade_time"])
        option_trade_ms = int(option_quote["last_trade_time"])
        future_age = (now_ms - future_trade_ms) / 1000.0
        option_age = (now_ms - option_trade_ms) / 1000.0
        if not _spiker_trade_is_valid(future_trade_ms) or not _spiker_trade_is_valid(option_trade_ms):
            continue
        future_ltp = float(future_quote["last_price"])
        option_ltp = float(option_quote["last_price"])
        future_value = future_ltp * int(record["Futures Lot Size"])
        option_value = option_ltp * int(record["Lot Size"])
        if future_value <= 0 or option_value <= 0:
            continue
        pct = option_value / future_value * 100.0
        if pct + 1e-12 < float(threshold_pct):
            continue
        rows.append({"Company": record["Company"], "Option": record["Option"], "Strike": record["Strike"],
                     "Delta": round(float(record["Delta"]), 3), "Expiry": record["Expiry"],
                     "Futures LTP": round(future_ltp, 2), "Futures Lot Size": int(record["Futures Lot Size"]),
                     "Futures Value": round(future_value, 2), "Option LTP": round(option_ltp, 2),
                     "Option Lot Size": int(record["Lot Size"]), "Option Value": round(option_value, 2),
                     "Option Value %": round(pct, 4), "Last Trade Age (sec)": round(option_age, 1)})
    result = pd.DataFrame.from_records(rows)
    if not result.empty:
        result = result.sort_values("Option Value %", ascending=False, kind="stable").reset_index(drop=True)
    return result, connected, error, len(quotes), last_message_at


st.caption("Market Data: Upstox API • NSE F&O Equityના બધા ઉપલબ્ધ શેર • Manual Scan + WebSocket Auto Scan")
with st.expander("Upstox API / Market Data Status", expanded=False):
    if UPSTOX_TOKEN:
        st.success("UPSTOX_ACCESS_TOKEN Render Environment Variableમાં ઉપલબ્ધ છે. Token સુરક્ષા માટે અહીં બતાવવામાં આવતો નથી.")
    else:
        st.error("UPSTOX_ACCESS_TOKEN Environment Variable મળ્યો નથી.")
    st.write("Manual Scan સમયે Upstox Instrument Masterમાંથી NSE F&O Equityના બધા શેર શોધી, પસંદ કરેલી expiryની Option Chain મેળવવામાં આવશે.")

cfg = {"delta_min": delta_min, "delta_max": delta_max, "ratio": ratio, "option": option,
       "expiry": expiry, "vol_gap": vol_gap, "result_limit": result_value, "cost_limit": spread_cost,
       "ce_max_premium": ce_max_premium, "pe_max_premium": pe_max_premium,
       "price_gap_min_pct": price_gap_min_pct}

if delta_min > delta_max:
    st.error("Delta Min, Max Delta કરતાં મોટું ન હોઈ શકે.")
else:

    if manual_clicked:
        scan_mode = "ratio"
    elif premium_clicked:
        scan_mode = "premium"
    elif price_gap_clicked:
        scan_mode = "price_gap"
    else:
        scan_mode = None

    if scan_mode is not None:
        scan_label = {"premium": "Premium Scan", "price_gap": "Price Gap Scan"}.get(scan_mode, "Ratio Scan")
        try:
            with st.spinner(f"{scan_label}: Upstoxમાંથી NSE F&Oના બધા સ્ટોકની Option Chain મેળવી રહ્યા છીએ..."):
                progress = st.progress(0, text="Upstox Instrument Master લોડ થઈ રહ્યું છે...")
                scanned_results, api_stats = scan_all_stocks_streaming(expiry, option, cfg, progress, scan_mode=scan_mode)
                progress.empty()
                if scan_mode == "premium":
                    st.session_state["premium_scan_results"] = scanned_results
                    st.session_state["premium_api_stats"] = api_stats
                elif scan_mode == "price_gap":
                    st.session_state["price_gap_results"] = scanned_results
                    st.session_state["price_gap_api_stats"] = api_stats
                else:
                    st.session_state["scan_results"] = scanned_results
                    st.session_state["scan_timestamp"] = pd.Timestamp.now().strftime("%d-%m-%Y %H:%M:%S")
                    st.session_state["api_stats"] = api_stats
            st.success(f"{scan_label} પૂર્ણ: {api_stats['scanned']}/{api_stats['stocks']} F&O શેર તપાસ્યા • {api_stats['rows']} option rows તપાસ્યાં • {len(scanned_results)} Results • {api_stats['elapsed_seconds']} sec • {api_stats['workers']} workers.")
            if api_stats["errors"]:
                st.warning(f"{len(api_stats['errors'])} શેરની API વિનંતી નિષ્ફળ ગઈ. નીચેના પ્રથમ 5 જુઓ: " + " | ".join(api_stats["errors"][:5]))
        except Exception as exc:
            st.error(f"{scan_label} નિષ્ફળ: {exc}")

if spiker_manual_clicked:
    try:
        with st.spinner("Premium Spiker: Current Expiry Futures અને CE/PE Options તપાસી રહ્યા છીએ..."):
            spiker_progress = st.progress(0, text="NSE F&O Futures/Options Instrument Master તપાસી રહ્યા છીએ...")
            spiker_results, spiker_stats = scan_futures_options_premium_spiker(
                spiker_threshold, spiker_delta_min, spiker_delta_max, spiker_progress
            )
            spiker_progress.empty()
            st.session_state["spiker_results"] = spiker_results
            st.session_state["spiker_stats"] = spiker_stats
        st.success(
            f"Premium Spiker પૂર્ણ: {spiker_stats['scanned']}/{spiker_stats['stocks']} શેર તપાસ્યા • "
            f"{spiker_stats['rows']} Results • {spiker_stats['elapsed_seconds']} sec."
        )
        if spiker_stats["errors"]:
            st.warning("કેટલાક શેરના Futures/Options data મળ્યા નથી: " + " | ".join(spiker_stats["errors"][:8]))
    except Exception as exc:
        st.error(f"Premium Spiker નિષ્ફળ: {exc}")

# Premium Spiker Auto: use Streamlit's native fragment scheduler.
# This removes the third-party streamlit-autorefresh frontend component.
if spiker_auto_enabled:
    @st.fragment(run_every=180)
    def _premium_spiker_auto_panel():
        try:
            registry = _get_spiker_feed_registry()
            quotes_now, connected_now, error_now, _ = registry.snapshot()
            # Start once; retry only after a cooldown if every socket disconnected.
            if not registry.started or (not connected_now and time.time() - registry.last_start_at > 180):
                with st.spinner("Premium Spiker Auto: WebSocket connection તપાસી રહ્યા છીએ..."):
                    if registry.started and not connected_now:
                        registry.stop(clear_quotes=False)
                    _start_spiker_websocket(registry, spiker_delta_min, spiker_delta_max)
            auto_results, is_connected, feed_error, quote_count, last_feed_at = _build_spiker_results_from_stream(
                registry, spiker_threshold
            )
            # Preserve the last good result set if a reconnect briefly has no quotes.
            if not auto_results.empty:
                st.session_state["spiker_results"] = auto_results
            st.session_state["spiker_auto_stats"] = {"quotes": quote_count, "connected": is_connected}
            if is_connected:
                st.success(
                    f"Premium Spiker Auto ON • WebSocket connected • {quote_count} instrumentsમાં quote updates ઉપલબ્ધ • "
                    "દર 3 મિનિટે પરિણામ refresh થશે."
                )
            else:
                st.warning("Premium Spiker Auto ચાલુ છે, પરંતુ WebSocket connection હજી તૈયાર નથી. થોડીવાર રાહ જુઓ.")
            if feed_error:
                st.error(f"WebSocket: {feed_error}")
        except Exception as exc:
            st.error(f"Premium Spiker Auto શરૂ થઈ શક્યું નથી: {exc}")
            if "429" in str(exc):
                st.info("Upstox rate limit લાગુ છે. Auto Mode ચાલુ રાખો; ફરીથી instrument universe/API requests ઓછામાં ઓછા 3 મિનિટ પછી જ પ્રયાસ થશે. વારંવાર Manual Scan ન દબાવો.")

    _premium_spiker_auto_panel()
else:
    registry = _get_spiker_feed_registry()
    if registry.started:
        registry.stop()

# Fetch quarterly dates once for the union of visible companies. This avoids
# doing two sequential enrichment passes when both scanners have results.
_result_frames = {}
_result_symbols = []
for _result_key in ("scan_results", "price_gap_results"):
    _rf = st.session_state.get(_result_key, pd.DataFrame())
    if isinstance(_rf, pd.DataFrame) and not _rf.empty and "Company" in _rf.columns:
        _result_frames[_result_key] = _rf.copy()
        _result_symbols.extend(_rf["Company"].astype(str).tolist())
if _result_symbols:
    _date_map = {}
    from concurrent.futures import ThreadPoolExecutor as _DatePool
    _unique_symbols = list(dict.fromkeys(_result_symbols))
    with _DatePool(max_workers=24) as _pool:
        _date_values = list(_pool.map(fetch_nse_result_dates, _unique_symbols))
    _date_map = dict(zip(_unique_symbols, _date_values))
    for _key, _rf in _result_frames.items():
        for _col in ("Last Result Date", "Next Result Date", "Next Result Type"):
            _rf[_col] = _rf["Company"].astype(str).map(
                lambda _sym, _c=_col: _date_map.get(_sym, {}).get(_c, "—" if _c != "Next Result Type" else "")
            )
        st.session_state[_key] = _rf

# ------------------------- Result Card -------------------------
st.divider()
results = st.session_state.get("scan_results", pd.DataFrame())


def safe_text(value) -> str:
    import html
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return html.escape(str(value))


def card_amount(value) -> str:
    return safe_text(value) if value not in (None, "", "—") else "—"


def render_spread_row(label: str, strike: str, price: str, dc: str, matched: bool) -> str:
    badge = '<span class="result-badge">RESULT</span>' if matched else ""
    return (
        '<div class="spread-row">'
        f'<div class="spread-cell"><span class="spread-label">{label}</span><span class="spread-value">{safe_text(strike)}</span></div>'
        f'<div class="spread-cell"><span class="spread-value">{safe_text(price)}</span></div>'
        f'<div class="spread-cell"><span class="spread-value">{card_amount(dc)}{badge}</span></div>'
        '</div>'
    )


if isinstance(results, pd.DataFrame) and not results.empty:
    cards = ['<div class="result-list">']
    # Keep every qualifying company; the page scrolls vertically with no horizontal table.
    for _, row in results.iterrows():
        is_ban = bool(row.get("F&O Ban", False))
        card_class = "result-card ban-row" if is_ban else "result-card"
        company = safe_text(row.get("Company", ""))
        opt = safe_text(row.get("Option", ""))
        delta = safe_text(row.get("Delta", ""))
        lot = safe_text(row.get("Lot Size", row.get("lot_size", "")))
        last_result_date = safe_text(row.get("Last Result Date", "—"))
        next_result_date = safe_text(row.get("Next Result Date", "—"))
        next_result_type = safe_text(row.get("Next Result Type", ""))
        _date_parts = []
        if last_result_date and last_result_date not in ("—", "-"):
            _date_parts.append(f"Last: {last_result_date}")
        if next_result_type and next_result_date and next_result_date not in ("—", "-"):
            _date_parts.append(f"{next_result_type}: {next_result_date}")
        date_text = " · ".join(_date_parts)
        premium_value_text = f"PREM ₹{float(row.get('Premium Value', 0)):,.0f}" if pd.notna(row.get("Premium Value", None)) else ""
        meta = " · ".join(x for x in [opt, f"Δ {delta}" if delta else "", f"LOT {lot}" if lot else "", premium_value_text] if x)
        cards.append(f'<div class="{card_class}">')
        cards.append('<div class="result-head">')
        margin_value = row.get("Final Margin", None)
        margin_html = ""
        if margin_value is not None and pd.notna(margin_value):
            margin_number = float(margin_value)
            if margin_number >= 100000:
                margin_text = f"₹{margin_number / 100000:.2f} Lakh"
            else:
                margin_text = f"₹{margin_number:,.0f}"
            margin_html = f'<span class="margin-value">{safe_text(margin_text)}</span>'
        cards.append(f'<div class="result-company">{company}{margin_html}<span class="result-date">{date_text}</span></div>')
        cards.append(f'<div class="result-meta">{meta}</div>')
        cards.append('</div>')
        matched = str(row.get("Matched Spread", "")).upper()
        displayed_review = str(row.get("Review Name", "")).upper()
        cards.append(render_spread_row("TARGETED", row.get("Targeted Strike", ""), row.get("Targeted Price", ""), row.get("Targeted D/C", ""), matched == "TARGETED"))
        cards.append(render_spread_row("BASE", row.get("Base Strike", ""), row.get("Base Price", ""), row.get("Base D/C", ""), matched == "BASE"))
        cards.append(render_spread_row("REVIEW", row.get("Review Strike", ""), row.get("Review Price", ""), row.get("Review D/C", ""), matched.startswith("R") and matched == displayed_review))
        cards.append('</div>')
    cards.append('</div>')
    st.markdown("".join(cards), unsafe_allow_html=True)
else:
    st.info("હજુ કોઈ Ratio Result નથી. Ratio Scan દબાવો.")

# ------------------------- Separate Price Gap Results -------------------------
st.divider()
st.markdown("### 📏 Price Gap Scanner Results")
price_gap_results = st.session_state.get("price_gap_results", pd.DataFrame())
if isinstance(price_gap_results, pd.DataFrame) and not price_gap_results.empty:
    price_cards = ['<div class="result-list">']
    for _, row in price_gap_results.iterrows():
        card_class = "result-card ban-row" if bool(row.get("F&O Ban", False)) else "result-card"
        margin_value = row.get("Final Margin")
        margin_html = ""
        if margin_value is not None and pd.notna(margin_value):
            m = float(margin_value)
            margin_html = f'<span class="margin-value">₹{m/100000:.2f} Lakh</span>' if m >= 100000 else f'<span class="margin-value">₹{m:,.0f}</span>'
        _last = safe_text(row.get("Last Result Date", "—"))
        _next = safe_text(row.get("Next Result Date", "—"))
        _kind = safe_text(row.get("Next Result Type", ""))
        _parts = ([f"Last: {_last}"] if _last and _last not in ("—", "-") else [])
        if _kind and _next and _next not in ("—", "-"):
            _parts.append(f"{_kind}: {_next}")
        _date_html = f'<span class="result-date">{" · ".join(_parts)}</span>' if _parts else ""
        price_cards.append(f'<div class="{card_class}"><div class="result-head"><div class="result-company">{safe_text(row.get("Company", ""))}{margin_html}{_date_html}</div><div class="result-meta">{safe_text(row.get("Option", ""))} · Δ {safe_text(row.get("Delta", ""))} · LOT {safe_text(row.get("Lot Size", ""))}</div></div>')
        price_cards.append(render_spread_row("TARGETED", row.get("Targeted Strike", ""), row.get("Targeted Price", ""), row.get("Targeted D/C", ""), True))
        for index, spread in enumerate(row.get("Base Spreads", []) or [], start=1):
            price_cards.append(render_spread_row(f"BASE {index}", spread.get("Strike", ""), spread.get("Price", ""), spread.get("DC", ""), False))
        price_cards.append('</div>')
    price_cards.append('</div>')
    st.markdown("".join(price_cards), unsafe_allow_html=True)
else:
    st.info("હજુ કોઈ Price Gap Result નથી. Price Gap Scan દબાવો.")

# ------------------------- Separate Premium Results -------------------------
st.divider()
st.markdown("### 💎 Premium Scan Results")
premium_results = st.session_state.get("premium_scan_results", pd.DataFrame())
if isinstance(premium_results, pd.DataFrame) and not premium_results.empty:
    premium_cards = ['<div class="result-list">']
    for _, row in premium_results.iterrows():
        is_ban = bool(row.get("F&O Ban", False))
        card_class = "result-card ban-row" if is_ban else "result-card"
        company = safe_text(row.get("Company", ""))
        opt = safe_text(row.get("Option", ""))
        delta_text = safe_text(row.get("Delta", ""))
        lot_text = safe_text(row.get("Lot Size", ""))
        premium_value = float(row.get("Premium Value", 0) or 0)
        premium_cards.append(f'<div class="{card_class}">')
        premium_cards.append('<div class="result-head">')
        premium_cards.append(f'<div class="result-company">{company}</div>')
        premium_cards.append(f'<div class="result-meta">{opt} · Δ {delta_text} · LOT {lot_text}</div>')
        premium_cards.append('</div>')
        premium_cards.append('<div class="spread-row">')
        premium_cards.append(f'<div class="spread-cell"><span class="spread-label">STRIKE</span><span class="spread-value">{safe_text(row.get("Strike", ""))}</span></div>')
        premium_cards.append(f'<div class="spread-cell"><span class="spread-label">LTP</span><span class="spread-value">₹{float(row.get("LTP", 0)):,.2f}</span></div>')
        premium_cards.append(f'<div class="spread-cell"><span class="spread-label">LTP × LOT</span><span class="spread-value">₹{premium_value:,.0f}</span></div>')
        premium_cards.append('</div></div>')
    premium_cards.append('</div>')
    st.markdown("".join(premium_cards), unsafe_allow_html=True)
else:
    st.info("હજુ કોઈ Premium Result નથી. અલગથી Premium Scan દબાવો.")

# ------------------------- Premium Spiker Results -------------------------
st.divider()
st.markdown("### ⚡ Premium Spiker Results")
spiker_results_display = st.session_state.get("spiker_results", pd.DataFrame())
if isinstance(spiker_results_display, pd.DataFrame) and not spiker_results_display.empty:
    spiker_cards = ['<div class="result-list">']
    for _, row in spiker_results_display.iterrows():
        spiker_cards.append('<div class="result-card">')
        spiker_cards.append('<div class="result-head">')
        spiker_cards.append(
            f'<div class="result-company">{safe_text(row.get("Company", ""))} '
            f'<span class="result-badge">{safe_text(row.get("Option", ""))}</span>'
            f'<span class="result-date">Expiry {safe_text(row.get("Expiry", ""))}</span></div>'
            f'<div class="result-meta">{safe_text(row.get("Option Value %", 0))}%</div>'
        )
        spiker_cards.append('</div>')
        spiker_cards.append('<div class="spread-row">')
        spiker_cards.append(
            f'<div class="spread-cell"><span class="spread-label">STRIKE / PREMIUM AMOUNT</span>'
            f'<span class="spread-value">{safe_text(row.get("Strike", ""))} / ₹{float(row.get("Option Value", 0)):,.0f}</span></div>'
            f'<div class="spread-cell"><span class="spread-label">OPTION LTP</span>'
            f'<span class="spread-value">₹{float(row.get("Option LTP", 0)):,.2f}</span></div>'
            f'<div class="spread-cell"><span class="spread-label">FUTURES VALUE</span>'
            f'<span class="spread-value">₹{float(row.get("Futures Value", 0)):,.0f}</span></div>'
        )
        spiker_cards.append('</div>')
        spiker_cards.append(
            f'<div class="small-note" style="padding:5px 8px">Futures LTP ₹{float(row.get("Futures LTP", 0)):,.2f} '
            f'· Option LTP ₹{float(row.get("Option LTP", 0)):,.2f} '
            f'· Option Lot Size {int(row.get("Option Lot Size", 0))} '
            f'· Last Trade Age {float(row.get("Last Trade Age (sec)", 0)):.1f}s</div>'
        )
        spiker_cards.append('</div>')
    spiker_cards.append('</div>')
    st.markdown("".join(spiker_cards), unsafe_allow_html=True)
elif "spiker_results" in st.session_state:
    st.info("આ Scanમાં તમારી % અને Delta Condition મુજબ કોઈ Option મળ્યો નથી.")
else:
    st.info("Premium Spiker માટે ઉપરનું Premium Spiker Scan બટન દબાવો.")

st.caption("સાવચેતી: Manual Scan REST API અને Auto Scan Upstox Market Data Feed V3 WebSocket LTPC પર ચાલે છે. Auto Scan બે WebSocket connections માં વહેંચાય છે; Upstox ની લાગુ subscription/connection limits લાગુ રહેશે. પરિણામો ટ્રેડિંગ નિર્ણય પહેલાં ચકાસો.")
