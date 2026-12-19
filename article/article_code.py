"""The code shown in article/draft.md, in article order.

It is a compact version of metrics.py and download.py. verify_article_code.py runs the
calculation functions on the cached data and compares them with outputs/aapl_daily_metrics.csv.
"""

import os

import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv

# --- 1. Fetching one day of options data --------------------------------------------------

load_dotenv()
BASE = "https://eodhd.com/api"
TOKEN = os.environ.get("EODHD_API_KEY")


def get_options(params: dict) -> pd.DataFrame:
    """Every page of /options/eod for one query, one row per record."""
    url = f"{BASE}/mp/unicornbay/options/eod"
    params = {**params, "page[limit]": 1000}
    rows = []
    while url:
        r = requests.get(url, params={**params, "api_token": TOKEN}, timeout=60)
        r.raise_for_status()
        body = r.json()
        rows += [{"id": rec["id"], **rec["attributes"]} for rec in body["data"]]
        url = body["links"].get("next")   # carries the filters, but not the token
        params = {}
    return pd.DataFrame(rows)


def get_prices(start: str, end: str) -> pd.Series:
    r = requests.get(f"{BASE}/eod/AAPL.US",
                     params={"from": start, "to": end, "api_token": TOKEN, "fmt": "json"}, timeout=60)
    r.raise_for_status()
    return pd.DataFrame(r.json()).set_index("date")["close"]   # unadjusted close


def fetch_day(date: str, close: float) -> pd.DataFrame:
    """Contracts 7-75 days out with strikes within 25% of the close."""
    d = pd.Timestamp(date)
    return get_options({
        "filter[underlying_symbol]": "AAPL",
        "filter[tradetime_from]": date,
        "filter[tradetime_to]": date,
        "filter[exp_date_from]": (d + pd.Timedelta(days=7)).strftime("%Y-%m-%d"),
        "filter[exp_date_to]": (d + pd.Timedelta(days=75)).strftime("%Y-%m-%d"),
        "filter[strike_from]": round(close * 0.75, 2),
        "filter[strike_to]": round(close * 1.25, 2),
    })


# --- 2. Observation date comes from the record id -----------------------------------------

def by_observation_date(frames: list, prices: pd.Series) -> pd.DataFrame:
    raw = pd.concat(frames, ignore_index=True).drop_duplicates("id")
    raw["date"] = raw["id"].str[-10:]                  # AAPL250214C00215000-2025-01-08
    raw = raw[raw["date"].isin(prices.index)].copy()
    raw["close"] = raw["date"].map(prices)
    raw["dte"] = (pd.to_datetime(raw["exp_date"]) - pd.to_datetime(raw["date"])).dt.days
    raw["moneyness"] = raw["strike"] / raw["close"]
    raw["iv"] = raw["volatility"]
    raw["iv_valid"] = raw["iv"].between(0.01, 3.0, inclusive="right") & (raw["bid"].fillna(0) > 0)
    return raw


def daily_window(data: pd.DataFrame) -> pd.DataFrame:
    """Same window for every date, whichever request a record arrived in."""
    return data[data["dte"].between(7, 75) & data["moneyness"].between(0.75, 1.25)]


# --- 3. 30-day ATM implied volatility -----------------------------------------------------

def atm_iv_by_expiry(chain: pd.DataFrame, close: float) -> pd.Series:
    """IV at the close for each expiry: call/put average, linear in strike."""
    out = {}
    for dte, g in chain[chain["iv_valid"]].groupby("dte"):
        iv = g.pivot_table(index="strike", columns="type", values="iv")
        if not {"call", "put"} <= set(iv.columns):
            continue
        iv = iv[["call", "put"]].dropna().mean(axis=1)
        below, above = iv[iv.index <= close], iv[iv.index >= close]
        if below.empty or above.empty:
            continue
        k1, k2 = below.index[-1], above.index[0]
        out[dte] = iv[k1] if k1 == k2 else np.interp(close, [k1, k2], [iv[k1], iv[k2]])
    return pd.Series(out, dtype=float)


def to_30_days(iv_by_dte: pd.Series, target: int = 30, min_dte: int = 7) -> float:
    """Interpolate total variance between the expiries either side of the target."""
    iv = iv_by_dte.dropna().sort_index()
    if target in iv.index:
        return float(iv[target])
    near = iv[(iv.index >= min_dte) & (iv.index < target)]
    far = iv[iv.index > target]
    if near.empty or far.empty:
        return np.nan                                  # never extrapolate
    t1, t2, t = near.index[-1] / 365, far.index[0] / 365, target / 365
    w1, w2 = near.iloc[-1] ** 2 * t1, far.iloc[0] ** 2 * t2
    w = w1 + (w2 - w1) * (t - t1) / (t2 - t1)
    return float(np.sqrt(w / t)) if w > 0 else np.nan


# --- 4. 25-delta skew ----------------------------------------------------------------------

def delta_iv_by_expiry(chain: pd.DataFrame, side: str, target=0.25, band=(0.10, 0.40)) -> pd.Series:
    """IV at |delta| = 0.25 for each expiry, linear between the two nearest contracts."""
    g = chain[chain["iv_valid"] & (chain["type"] == side)].assign(d=lambda x: x["delta"].abs())
    g = g[g["d"].between(*band)]
    out = {}
    for dte, e in g.groupby("dte"):
        e = e.sort_values("d")
        lo, hi = e[e["d"] <= target], e[e["d"] >= target]
        if lo.empty or hi.empty:
            continue
        a, b = lo.iloc[-1], hi.iloc[0]
        out[dte] = a["iv"] if a["d"] == b["d"] else np.interp(target, [a["d"], b["d"]], [a["iv"], b["iv"]])
    return pd.Series(out, dtype=float)


def skew_30d(chain: pd.DataFrame) -> dict:
    put, call = delta_iv_by_expiry(chain, "put"), delta_iv_by_expiry(chain, "call")
    common = put.index.intersection(call.index)        # same expiries on both sides
    put_iv, call_iv = to_30_days(put[common]), to_30_days(call[common])
    return {"put_iv_25d": put_iv, "call_iv_25d": call_iv, "skew_30d": put_iv - call_iv}


# --- 5. Open interest and coverage ---------------------------------------------------------

def in_oi_universe(df: pd.DataFrame) -> pd.Series:
    return df["dte"].between(7, 60) & df["moneyness"].between(0.8, 1.2)


def missing_records(data: pd.DataFrame, prices: pd.Series) -> pd.DataFrame:
    """Contracts seen before and after a date but not on it, where they'd be in the OI universe."""
    dates = prices.index
    pos = pd.Series(range(len(dates)), index=dates)
    s = data[["contract", "date", "type", "strike", "exp_date"]].assign(p=data["date"].map(pos))
    s = s.sort_values(["contract", "p"])
    s["next_p"] = s.groupby("contract")["p"].shift(-1)
    gaps = s[s["next_p"] - s["p"] > 1].copy()
    gaps["p"] = [list(range(int(a) + 1, int(b))) for a, b in zip(gaps["p"], gaps["next_p"])]
    gaps = gaps.explode("p")
    gaps["date"] = dates[gaps["p"].astype(int)]
    gaps["dte"] = (pd.to_datetime(gaps["exp_date"]) - pd.to_datetime(gaps["date"])).dt.days
    gaps["moneyness"] = gaps["strike"] / gaps["date"].map(prices)
    gaps = gaps[in_oi_universe(gaps)]
    return gaps.groupby(["date", "type"]).size().unstack(fill_value=0)


def open_interest(chain: pd.DataFrame, missing_calls: int = 0, missing_puts: int = 0) -> dict:
    u = chain[in_oi_universe(chain)]
    out = {}
    for side, missing in (("call", missing_calls), ("put", missing_puts)):
        oi = u.loc[u["type"] == side, "open_interest"]
        out[f"{side}_oi"] = oi.sum() if oi.notna().any() else np.nan    # reported values only
        eligible = len(oi) + missing
        out[f"{side}_oi_coverage"] = 100 * oi.notna().sum() / eligible if eligible else np.nan
    out["total_oi"] = out["call_oi"] + out["put_oi"]
    out["put_call_oi_ratio"] = out["put_oi"] / out["call_oi"] if out["call_oi"] > 0 else np.nan
    out["oi_complete"] = out["call_oi_coverage"] >= 95 and out["put_oi_coverage"] >= 95
    return out


# --- 6. The daily dataset ------------------------------------------------------------------

def daily_dataset(data: pd.DataFrame, prices: pd.Series) -> pd.DataFrame:
    gaps = missing_records(data, prices)               # all records, before the window
    window = daily_window(data)
    rows = []
    for date, close in prices.items():
        chain = window[window["date"] == date]
        row = {"date": date, "underlying_price": close}
        if len(chain):
            row["atm_iv_30d"] = to_30_days(atm_iv_by_expiry(chain, close))
            row.update(skew_30d(chain))
            row.update(open_interest(chain, gaps.get("call", {}).get(date, 0), gaps.get("put", {}).get(date, 0)))
        rows.append(row)
    return pd.DataFrame(rows).set_index("date")
