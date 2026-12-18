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
.result-company { min-width:0; overflow-wrap:anywhere; }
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
with row3[2]:
    strike_gap_count = st.number_input(
        "Strike Gap (1–12)", min_value=1, max_value=12, value=3, step=1,
        key="strike_gap_count"
    )

# Keep the two scan actions in their own dedicated row. Each button triggers
# exactly one scanner; neither button shares a click handler with the other.
st.markdown('<div class="cell-title">Choose Scanner</div>', unsafe_allow_html=True)
scan_buttons = st.columns(3, gap="small")
with scan_buttons[0]:
    manual_clicked = st.button("Ratio Scan", type="primary", use_container_width=True, key="ratio_scan_button")
with scan_buttons[1]:
    premium_clicked = st.button("Premium Scan", use_container_width=True, key="premium_scan_button")
with scan_buttons[2]:
    strike_gap_clicked = st.button("Strike Gap Scan", use_container_width=True, key="strike_gap_scan_button")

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
                "Premium Value": round(premium_value, 2), "F&O Ban": bool(base["ban"])
            })

    # Return every qualifying Delta + premium match, not only one winner per stock.
    return option_rows


def build_company_strike_gap_results(g: pd.DataFrame, cfg: dict) -> List[dict]:
    """Independent scanner: test every available strike offset 1..12 in both directions."""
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
        chain = (g[(g["option"] == opt) & (g["expiry"].astype(str) == str(expiry))]
                 .sort_values("strike").reset_index(drop=True))
        if chain.empty:
            continue
        records = chain.to_dict("records")
        by_strike = {}
        for rec in records:
            by_strike.setdefault(float(rec["strike"]), rec)
        strikes = sorted(by_strike)
        if len(strikes) < 2:
            continue
        step = float(pd.Series(strikes).diff().dropna().median() or 1.0)
        step = max(step, 0.000001)
        ratio_pair = RATIOS[cfg["ratio"]]

        for base in records:
            base_delta = abs(float(base["delta"]))
            if not (float(cfg["delta_min"]) <= base_delta <= float(cfg["delta_max"])):
                continue
            base_strike = float(base["strike"])
            base_iv = float(base["iv"])
            premium_value = float(base["premium"]) * int(base["lot_size"])
            lot = int(base["lot_size"])

            # Gap is counted by actual available strikes in this company's option chain,
            # not by a fixed rupee distance. Test forward and reverse offsets 1..12.
            base_pos = strikes.index(base_strike)
            for direction in (1, -1):
                selected_gap = int(cfg.get("strike_gap_count", 3))
                for gap_count in (selected_gap,):
                    target_pos = base_pos + direction * gap_count
                    if target_pos < 0 or target_pos >= len(strikes):
                        continue
                    target_strike = strikes[target_pos]
                    target = by_strike[target_strike]
                    if float(target["iv"]) < base_iv + float(cfg["vol_gap"]):
                        continue

                    # Keep the existing scanner's signed spread arithmetic and limits.
                    target_amt, target_kind = spread_value(
                        float(base["premium"]), float(target["premium"]), ratio_pair, lot
                    )
                    # Build BASE as the mirror of the selected TARGET gap around
                    # the base strike. This uses the actual target strike distance,
                    # so a 3-step target at 13000 -> 13750 requires 12250 -> 13000.
                    target_distance = target_strike - base_strike
                    mirrored_base_strike = base_strike - target_distance
                    mirror_matches = [x for x in strikes if abs(x - mirrored_base_strike) < 1e-7]
                    base_pair = None
                    if mirror_matches:
                        mirror_rec = by_strike[mirror_matches[0]]
                        if direction > 0:
                            base_pair = (mirror_rec, base)
                        else:
                            base_pair = (base, mirror_rec)
                    if base_pair is None:
                        continue
                    base_amt, base_kind = spread_value(
                        float(base_pair[0]["premium"]), float(base_pair[1]["premium"]), ratio_pair, lot
                    )

                    # Review pair shifts both legs one listed strike toward the base.
                    review_pos_a = opposite_pos + direction
                    review_pos_b = base_pos - direction
                    review_pair = None
                    if 0 <= review_pos_a < len(strikes) and 0 <= review_pos_b < len(strikes):
                        review_pair = (by_strike[strikes[review_pos_a]], by_strike[strikes[review_pos_b]])
                    review_amt = None
                    review_kind = "—"
                    if review_pair:
                        review_amt, review_kind = spread_value(
                            float(review_pair[0]["premium"]), float(review_pair[1]["premium"]), ratio_pair, lot
                        )

                    # Result rule: BASE OR REVIEW must pass Result limit;
                    # TARGETED must independently pass Cost of Spread.
                    base_pass = base_amt is not None and within_limit(base_amt, cfg["result_limit"])
                    review_pass = review_amt is not None and within_limit(review_amt, cfg["result_limit"])
                    target_pass = within_limit(target_amt, cfg["cost_limit"])
                    if not (base_pass or review_pass) or not target_pass:
                        continue
                    eligible = []
                    if base_pass:
                        eligible.append({"name": "BASE", "amount": base_amt, "kind": base_kind})
                    if review_pass:
                        eligible.append({"name": "REVIEW", "amount": review_amt, "kind": review_kind})
                    chosen = (max(eligible, key=lambda x: x["amount"]) if cfg["result_limit"] >= 0
                              else min(eligible, key=lambda x: x["amount"]))

                    review_strike = f"{review_pair[0]['strike']:g}/{review_pair[1]['strike']:g}" if review_pair else "—"
                    review_price = f"{review_pair[0]['premium']:g}/{review_pair[1]['premium']:g}" if review_pair else "—"
                    option_rows.append({
                        "Company": str(base["symbol"]), "Option": opt,
                        "Delta": round(float(base["delta"]), 3),
                        "Result Date": str(base.get("result_date", "—")),
                        "Targeted Strike": f"{base_strike:g}/{target_strike:g}",
                        "Targeted Price": f"{base['premium']:g}/{target['premium']:g}",
                        "Targeted D/C": f"{target_kind} ₹{abs(target_amt):,.0f}",
                        "Base Strike": f"{base_pair[0]['strike']:g}/{base_pair[1]['strike']:g}",
                        "Base Price": f"{base_pair[0]['premium']:g}/{base_pair[1]['premium']:g}",
                        "Base D/C": f"{base_kind} ₹{abs(base_amt):,.0f}",
                        "Review Strike": review_strike, "Review Price": review_price,
                        "Review D/C": f"{review_kind} ₹{abs(review_amt):,.0f}" if review_amt is not None else "—",
                        "Lot Size": lot, "Review Name": "REVIEW" if review_pair else "",
                        "Matched Spread": chosen["name"], "Matched Amount": chosen["amount"],
                        "Premium Value": round(premium_value, 2), "F&O Ban": bool(base.get("ban", False)),
                        "Strike Gap": gap_count, "Gap Direction": "FORWARD" if direction > 0 else "REVERSE"
                    })
    return option_rows


def run_strike_gap_scanner_for_company(g: pd.DataFrame, cfg: dict) -> List[dict]:
    return build_company_strike_gap_results(g, cfg)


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

        # Fresh-trade validation is deliberately Ratio-Scanner-only.
        # During NSE market hours, accept only trades from the last 60 seconds.
        # After the regular market close, accept today's last trade so users can
        # run the Ratio Scanner in the evening using the same trading day's LTP.
        # Premium Scan continues using its existing Option Chain LTP path unchanged.
        if scan_mode != "premium" and stock_records:
            quote_started = time.perf_counter()
            quote_by_instrument = fetch_full_market_quotes(
                [record.get("instrument_key", "") for record in stock_records]
            )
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
            else:
                # Ratio and Strike Gap scanners share the validated fresh-LTP records,
                # but have independent pair-selection engines.
                stock_df = pd.DataFrame.from_records(stock_records).drop(columns=["instrument_key"], errors="ignore")
                if scan_mode == "strike_gap":
                    result_records = build_company_strike_gap_results(stock_df, cfg)
                else:
                    result_records = build_company_result(stock_df, cfg)
                del stock_df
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
                label = {"premium": "Premium Scan", "ratio": "Ratio Scan", "strike_gap": "Strike Gap Scan"}[scan_mode]
                progress.progress(number / max(total, 1), text=f"{label}: {number}/{total} stocks")

    del tasks, future_to_symbol, master
    if not scanned and errors:
        raise RuntimeError("કોઈ શેર સ્કેન થઈ શક્યો નથી. " + " | ".join(errors[:5]))

    results = pd.DataFrame.from_records(matched_rows)
    if not results.empty:
        # Premium Scan order: lowest LTP × Lot Size first. Ratio results retain stable amount order.
        if scan_mode == "premium":
            results = results.sort_values("Premium Value", ascending=True, kind="stable").reset_index(drop=True)

    elapsed = time.perf_counter() - scan_started
    stats = {
        "stocks": total, "scanned": scanned, "rows": fetched_rows, "errors": errors,
        "elapsed_seconds": round(elapsed, 2), "api_seconds_sum": round(api_seconds_total, 2),
        "processing_seconds_sum": round(process_seconds_total, 2), "workers": 5
    }
    return results, stats

st.caption("Market Data: Upstox API • NSE F&O Equityના બધા ઉપલબ્ધ શેર • Manual Scan default • Auto Scan OFF")
with st.expander("Upstox API / Market Data Status", expanded=False):
    if UPSTOX_TOKEN:
        st.success("UPSTOX_ACCESS_TOKEN Render Environment Variableમાં ઉપલબ્ધ છે. Token સુરક્ષા માટે અહીં બતાવવામાં આવતો નથી.")
    else:
        st.error("UPSTOX_ACCESS_TOKEN Environment Variable મળ્યો નથી.")
    st.write("Manual Scan સમયે Upstox Instrument Masterમાંથી NSE F&O Equityના બધા શેર શોધી, પસંદ કરેલી expiryની Option Chain મેળવવામાં આવશે.")

cfg = {"delta_min": delta_min, "delta_max": delta_max, "ratio": ratio, "option": option,
       "expiry": expiry, "vol_gap": vol_gap, "result_limit": result_value, "cost_limit": spread_cost,
       "ce_max_premium": ce_max_premium, "pe_max_premium": pe_max_premium,
       "strike_gap_count": int(strike_gap_count)}

if delta_min > delta_max:
    st.error("Delta Min, Max Delta કરતાં મોટું ન હોઈ શકે.")
else:
    if auto_scan:
        st.warning("Auto Scan ON દેખાય છે, પરંતુ આ buildમાં REST Manual Scan જ સક્રિય છે. Live WebSocket adapter અલગથી integrate અને test કર્યા પછી જ continuous Auto Scan સક્રિય થશે.")

    if manual_clicked:
        scan_mode = "ratio"
    elif premium_clicked:
        scan_mode = "premium"
    elif strike_gap_clicked:
        scan_mode = "strike_gap"
    else:
        scan_mode = None

    if scan_mode is not None:
        scan_label = {"premium": "Premium Scan", "ratio": "Ratio Scan", "strike_gap": "Strike Gap Scan"}[scan_mode]
        try:
            with st.spinner(f"{scan_label}: Upstoxમાંથી NSE F&Oના બધા સ્ટોકની Option Chain મેળવી રહ્યા છીએ..."):
                progress = st.progress(0, text="Upstox Instrument Master લોડ થઈ રહ્યું છે...")
                scanned_results, api_stats = scan_all_stocks_streaming(expiry, option, cfg, progress, scan_mode=scan_mode)
                progress.empty()
                if scan_mode == "premium":
                    st.session_state["premium_scan_results"] = scanned_results
                    st.session_state["premium_api_stats"] = api_stats
                elif scan_mode == "strike_gap":
                    st.session_state["strike_gap_scan_results"] = scanned_results
                    st.session_state["strike_gap_scan_timestamp"] = pd.Timestamp.now().strftime("%d-%m-%Y %H:%M:%S")
                    st.session_state["strike_gap_api_stats"] = api_stats
                else:
                    st.session_state["scan_results"] = scanned_results
                    st.session_state["scan_timestamp"] = pd.Timestamp.now().strftime("%d-%m-%Y %H:%M:%S")
                    st.session_state["api_stats"] = api_stats
            st.success(f"{scan_label} પૂર્ણ: {api_stats['scanned']}/{api_stats['stocks']} F&O શેર તપાસ્યા • {api_stats['rows']} option rows તપાસ્યાં • {len(scanned_results)} Results • {api_stats['elapsed_seconds']} sec • {api_stats['workers']} workers.")
            if api_stats["errors"]:
                st.warning(f"{len(api_stats['errors'])} શેરની API વિનંતી નિષ્ફળ ગઈ. નીચેના પ્રથમ 5 જુઓ: " + " | ".join(api_stats["errors"][:5]))
        except Exception as exc:
            st.error(f"{scan_label} નિષ્ફળ: {exc}")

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
        date_text = safe_text(row.get("Result Date", ""))
        premium_value_text = f"PREM ₹{float(row.get('Premium Value', 0)):,.0f}" if pd.notna(row.get("Premium Value", None)) else ""
        meta = " · ".join(x for x in [opt, f"Δ {delta}" if delta else "", f"LOT {lot}" if lot else "", premium_value_text] if x)
        cards.append(f'<div class="{card_class}">')
        cards.append('<div class="result-head">')
        cards.append(f'<div class="result-company">{company}<span class="result-date">{date_text}</span></div>')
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

# ------------------------- Separate Strike Gap Results -------------------------
st.divider()
st.markdown("### ↔️ Strike Gap Scan Results")
strike_gap_results = st.session_state.get("strike_gap_scan_results", pd.DataFrame())
if isinstance(strike_gap_results, pd.DataFrame) and not strike_gap_results.empty:
    gap_cards = ['<div class="result-list">']
    for _, row in strike_gap_results.iterrows():
        is_ban = bool(row.get("F&O Ban", False))
        card_class = "result-card ban-row" if is_ban else "result-card"
        company = safe_text(row.get("Company", ""))
        opt = safe_text(row.get("Option", ""))
        delta = safe_text(row.get("Delta", ""))
        lot = safe_text(row.get("Lot Size", ""))
        date_text = safe_text(row.get("Result Date", ""))
        premium_value_text = f"PREM ₹{float(row.get('Premium Value', 0)):,.0f}" if pd.notna(row.get("Premium Value", None)) else ""
        gap_meta = f"GAP {safe_text(row.get('Strike Gap', ''))} · {safe_text(row.get('Gap Direction', ''))}"
        meta = " · ".join(x for x in [opt, f"Δ {delta}" if delta else "", f"LOT {lot}" if lot else "", gap_meta, premium_value_text] if x)
        gap_cards.append(f'<div class="{card_class}"><div class="result-head"><div class="result-company">{company}<span class="result-date">{date_text}</span></div><div class="result-meta">{meta}</div></div>')
        matched = str(row.get("Matched Spread", "")).upper()
        gap_cards.append(render_spread_row("TARGETED", row.get("Targeted Strike", ""), row.get("Targeted Price", ""), row.get("Targeted D/C", ""), matched == "TARGETED"))
        gap_cards.append(render_spread_row("BASE", row.get("Base Strike", ""), row.get("Base Price", ""), row.get("Base D/C", ""), matched == "BASE"))
        gap_cards.append(render_spread_row("REVIEW", row.get("Review Strike", ""), row.get("Review Price", ""), row.get("Review D/C", ""), matched == "REVIEW"))
        gap_cards.append('</div>')
    gap_cards.append('</div>')
    st.markdown("".join(gap_cards), unsafe_allow_html=True)
else:
    st.info("હજુ કોઈ Strike Gap Result નથી. Strike Gap Scan દબાવો.")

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

st.caption("સાવચેતી: હાલ Upstox REST Option Chain પરથી Manual Scan થાય છે. Live WebSocket Auto Scan, NSEના સત્તાવાર Result Date અને F&O Ban feed હજી જોડવાના બાકી છે. પરિણામો ટ્રેડિંગ નિર્ણય પહેલાં ચકાસો.")
