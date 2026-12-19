"""Daily options metrics from one date's contract-level chain.

Input: a DataFrame of EODHD options-eod attributes for one observation date, plus that
date's unadjusted underlying close. Conventions:
- maturity T = calendar days from observation date to expiration / 365
- IV is a decimal; valid IV is 0.01 < iv <= 3.0 with bid > 0
- constant-maturity values interpolate total variance between the two expirations that
  bracket the target; no extrapolation
"""

import numpy as np
import pandas as pd

TARGET_DAYS = 30
MIN_DTE = 7            # nearest expiry used for interpolation must have at least this many days
IV_MIN, IV_MAX = 0.01, 3.0
DELTA_TARGET, DELTA_BAND = 0.25, (0.10, 0.40)  # wide enough for $5 strikes near 30 days;
                                               # interpolation still uses only the two nearest contracts
OI_DTE, OI_MONEYNESS = (7, 60), (0.8, 1.2)
OI_COMPLETE_MIN = 95.0  # coverage (%) each side needs for oi_complete


def prepare(chain: pd.DataFrame, obs_date: str, close: float) -> pd.DataFrame:
    df = chain.copy()
    df["date"] = pd.Timestamp(obs_date)
    df["dte"] = (pd.to_datetime(df["exp_date"]) - df["date"]).dt.days
    df["moneyness"] = df["strike"] / close
    df["iv"] = df["volatility"]
    df["iv_valid"] = df["iv"].between(IV_MIN, IV_MAX, inclusive="right") & (df["bid"].fillna(0) > 0)
    return df


def _interp_variance(points: pd.DataFrame, value_col: str) -> dict:
    """points: one row per expiration with columns dte and value_col (annualised IV).

    Returns the constant-maturity IV at TARGET_DAYS and the expirations used.
    """
    if points.empty:
        return {"iv": np.nan, "dte_1": np.nan, "dte_2": np.nan}
    points = points.dropna(subset=[value_col]).sort_values("dte")
    exact = points[points["dte"] == TARGET_DAYS]
    if len(exact):
        return {"iv": float(exact[value_col].iloc[0]), "dte_1": TARGET_DAYS, "dte_2": TARGET_DAYS}
    below = points[(points["dte"] < TARGET_DAYS) & (points["dte"] >= MIN_DTE)]
    above = points[points["dte"] > TARGET_DAYS]
    if below.empty or above.empty:
        return {"iv": np.nan, "dte_1": np.nan, "dte_2": np.nan}   # no extrapolation
    p1, p2 = below.iloc[-1], above.iloc[0]
    t1, t2, t = p1["dte"] / 365, p2["dte"] / 365, TARGET_DAYS / 365
    w1, w2 = p1[value_col] ** 2 * t1, p2[value_col] ** 2 * t2
    w = w1 + (w2 - w1) * (t - t1) / (t2 - t1)
    return {"iv": float(np.sqrt(w / t)) if w > 0 else np.nan, "dte_1": int(p1["dte"]), "dte_2": int(p2["dte"])}


def atm_iv_by_expiry(df: pd.DataFrame, close: float) -> pd.DataFrame:
    """Per expiration: IV at the close, interpolated linearly in strike between the two
    strikes that bracket the close. Each strike's IV is the mean of its call and put IV,
    so both must be valid."""
    rows = []
    valid = df[df["iv_valid"]]
    for exp, g in valid.groupby("exp_date"):
        pivot = g.pivot_table(index="strike", columns="type", values="iv", aggfunc="first")
        if not {"call", "put"} <= set(pivot.columns):
            continue
        both = pivot.dropna().assign(iv=lambda p: (p["call"] + p["put"]) / 2)
        lo, hi = both[both.index <= close], both[both.index >= close]
        if lo.empty or hi.empty:
            continue
        k1, k2 = lo.index[-1], hi.index[0]
        iv = both.loc[k1, "iv"] if k1 == k2 else np.interp(close, [k1, k2], [both.loc[k1, "iv"], both.loc[k2, "iv"]])
        rows.append({"exp_date": exp, "dte": int(g["dte"].iloc[0]), "atm_iv": iv, "k_low": k1, "k_high": k2})
    return pd.DataFrame(rows)


def delta_iv_by_expiry(df: pd.DataFrame, side: str) -> pd.DataFrame:
    """Per expiration: IV at |delta| = 0.25 for one side, interpolated linearly in delta
    between the nearest valid contracts on either side of the target, both inside DELTA_BAND."""
    rows = []
    g_all = df[df["iv_valid"] & (df["type"] == side)].assign(abs_delta=lambda x: x["delta"].abs())
    g_all = g_all[g_all["abs_delta"].between(*DELTA_BAND)]
    for exp, g in g_all.groupby("exp_date"):
        g = g.sort_values("abs_delta")
        lo, hi = g[g["abs_delta"] <= DELTA_TARGET], g[g["abs_delta"] >= DELTA_TARGET]
        if lo.empty or hi.empty:
            continue
        a, b = lo.iloc[-1], hi.iloc[0]
        iv = a["iv"] if a["abs_delta"] == b["abs_delta"] else np.interp(DELTA_TARGET, [a["abs_delta"], b["abs_delta"]], [a["iv"], b["iv"]])
        rows.append({"exp_date": exp, "dte": int(g["dte"].iloc[0]), f"{side}_iv": iv,
                     f"{side}_delta_low": a["abs_delta"], f"{side}_delta_high": b["abs_delta"]})
    return pd.DataFrame(rows)


def open_interest(df: pd.DataFrame) -> dict:
    u = df[df["dte"].between(*OI_DTE) & df["moneyness"].between(*OI_MONEYNESS)]
    out = {}
    for side in ("call", "put"):
        s = u.loc[u["type"] == side, "open_interest"]
        out[f"{side}_n"] = int(len(s))
        out[f"{side}_oi_valid"] = int(s.notna().sum())
        out[f"{side}_oi"] = float(s.sum()) if s.notna().any() else np.nan   # sum of reported values only
        out[f"{side}_oi_coverage"] = 100 * s.notna().mean() if len(s) else np.nan
    out["total_oi"] = out["call_oi"] + out["put_oi"]
    out["put_call_oi_ratio"] = out["put_oi"] / out["call_oi"] if out["call_oi"] and out["call_oi"] > 0 else np.nan
    out["oi_coverage"] = 100 * (out["call_oi_valid"] + out["put_oi_valid"]) / max(out["call_n"] + out["put_n"], 1)
    out["oi_complete"] = bool(out["call_oi_coverage"] >= OI_COMPLETE_MIN and out["put_oi_coverage"] >= OI_COMPLETE_MIN)
    return out


def _used(table: pd.DataFrame, picked: dict, cols: list, prefix: str) -> dict:
    """Diagnostics: the values of `cols` for the expirations the interpolation used."""
    out = {}
    for i in (1, 2):
        row = table[table["dte"] == picked[f"dte_{i}"]] if len(table) else table
        for c in cols:
            out[f"{prefix}_{c}_{i}"] = row[c].iloc[0] if len(row) else np.nan
    return out


def daily_metrics(chain: pd.DataFrame, obs_date: str, close: float) -> dict:
    """One row of the daily dataset: metrics first, then the diagnostics behind them."""
    df = prepare(chain, obs_date, close)
    atm_tab = atm_iv_by_expiry(df, close)
    put_tab, call_tab = delta_iv_by_expiry(df, "put"), delta_iv_by_expiry(df, "call")
    if len(put_tab) and len(call_tab):
        # Skew compares like with like: both sides use the same expirations.
        common = set(put_tab["dte"]) & set(call_tab["dte"])
        put_tab, call_tab = put_tab[put_tab["dte"].isin(common)], call_tab[call_tab["dte"].isin(common)]
    atm = _interp_variance(atm_tab, "atm_iv")
    put = _interp_variance(put_tab, "put_iv")
    call = _interp_variance(call_tab, "call_iv")
    return {
        "date": obs_date, "underlying_price": close,
        "atm_iv_30d": atm["iv"], "put_iv_25d": put["iv"], "call_iv_25d": call["iv"],
        "skew_30d": put["iv"] - call["iv"],
        **open_interest(df),
        "atm_dte_1": atm["dte_1"], "atm_dte_2": atm["dte_2"],
        **_used(atm_tab, atm, ["k_low", "k_high", "atm_iv"], "atm"),
        "put_dte_1": put["dte_1"], "put_dte_2": put["dte_2"],
        **_used(put_tab, put, ["put_delta_low", "put_delta_high"], "p"),
        "call_dte_1": call["dte_1"], "call_dte_2": call["dte_2"],
        **_used(call_tab, call, ["call_delta_low", "call_delta_high"], "c"),
    }
