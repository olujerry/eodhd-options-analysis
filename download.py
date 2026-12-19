"""Full AAPL options download.

- Daily narrow request for every trading date: expirations D+7 to D+75 days, strikes
  0.75-1.25 x that day's unadjusted close.
- Full chain on the first trading date of each month, plus 2024-01-31, for the OI coverage study.

Every response is cached under data/raw/ by eodhd_cache, so a rerun only requests what is missing.
Outputs:
- data/processed/options_daily.parquet   (narrow rows, all dates; licensed data, gitignored)
- data/processed/chains_monthly.parquet  (full chains; licensed data, gitignored)
- data/processed/underlying.parquet      (AAPL daily prices)
- outputs/download_log.csv               (one row per request group: counts only, no market data)

Usage:  python download.py [--limit N] [--skip-monthly]
"""

import argparse
import time
from datetime import timedelta

import pandas as pd

import eodhd_cache

OPTIONS_PATH = "/mp/unicornbay/options/eod"
START, END = "2023-10-02", "2026-12-14"
PRICE_PARAMS = {"from": "2023-09-25", "to": END, "period": "d"}  # matches the cached exploration call
EXP_DAYS = (7, 75)
STRIKE_BAND = (0.75, 1.25)
EXTRA_FULL_CHAINS = ["2024-01-31"]  # the client's missing-OI example date
RETRIES = 4


def fetch(params: dict) -> list:
    """get_all_pages with a short backoff on transient failures (network errors, 429, 5xx)."""
    for attempt in range(RETRIES):
        try:
            return eodhd_cache.get_all_pages(OPTIONS_PATH, params)
        except Exception as exc:  # noqa: BLE001 - reported and retried, then re-raised
            if attempt == RETRIES - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"  retry {attempt + 1} in {wait}s: {exc}")
            time.sleep(wait)


def to_frame(records: list) -> pd.DataFrame:
    return pd.DataFrame([{"id": r["id"], **r["attributes"]} for r in records])


def log_row(kind: str, date: str, df: pd.DataFrame, requests_made: int) -> dict:
    row = {"kind": kind, "date": date, "rows": len(df), "network_requests": requests_made}
    if len(df):
        dte = (pd.to_datetime(df["exp_date"]) - pd.Timestamp(date)).dt.days
        row.update(
            duplicate_ids=int(df["id"].duplicated().sum()),
            other_tradetime=int((df["tradetime"] != date).sum()),
            expirations=int(df["exp_date"].nunique()),
            dte_min=int(dte.min()),
            dte_max=int(dte.max()),
            calls=int((df["type"] == "call").sum()),
            puts=int((df["type"] == "put").sum()),
            oi_null=int(df["open_interest"].isna().sum()),
            iv_zero=int((df["volatility"].fillna(0) == 0).sum()),
        )
    return row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only the first N trading dates (for testing)")
    parser.add_argument("--skip-monthly", action="store_true")
    args = parser.parse_args()

    prices = pd.DataFrame(eodhd_cache.get("/eod/AAPL.US", PRICE_PARAMS))
    prices = prices[(prices["date"] >= START) & (prices["date"] <= END)].reset_index(drop=True)
    dates = prices["date"].tolist()[: args.limit] if args.limit else prices["date"].tolist()
    close = dict(zip(prices["date"], prices["close"]))
    print(f"{len(dates)} trading dates, {dates[0]} to {dates[-1]}")

    log, daily = [], []
    for i, d in enumerate(dates, 1):
        day = pd.Timestamp(d)
        params = {
            "filter[underlying_symbol]": "AAPL",
            "filter[tradetime_from]": d,
            "filter[tradetime_to]": d,
            "filter[exp_date_from]": (day + timedelta(days=EXP_DAYS[0])).strftime("%Y-%m-%d"),
            "filter[exp_date_to]": (day + timedelta(days=EXP_DAYS[1])).strftime("%Y-%m-%d"),
            "filter[strike_from]": round(close[d] * STRIKE_BAND[0], 2),
            "filter[strike_to]": round(close[d] * STRIKE_BAND[1], 2),
        }
        before = eodhd_cache.NETWORK_REQUESTS
        df = to_frame(fetch(params))
        log.append(log_row("daily", d, df, eodhd_cache.NETWORK_REQUESTS - before))
        daily.append(df.assign(obs_date=d))
        if i % 50 == 0 or i == len(dates):
            print(f"daily {i}/{len(dates)} ({d}): network requests so far {eodhd_cache.NETWORK_REQUESTS}")

    monthly = []
    if not args.skip_monthly:
        firsts = prices.groupby(prices["date"].str[:7])["date"].min().tolist()
        chain_dates = sorted(set(firsts) | set(EXTRA_FULL_CHAINS))
        if args.limit:
            chain_dates = [c for c in chain_dates if c <= dates[-1]]
        for d in chain_dates:
            before = eodhd_cache.NETWORK_REQUESTS
            df = to_frame(fetch({"filter[underlying_symbol]": "AAPL", "filter[tradetime_from]": d, "filter[tradetime_to]": d}))
            log.append(log_row("full_chain", d, df, eodhd_cache.NETWORK_REQUESTS - before))
            monthly.append(df.assign(obs_date=d))
        print(f"full chains: {len(chain_dates)} dates; network requests so far {eodhd_cache.NETWORK_REQUESTS}")

    out = eodhd_cache.CACHE_DIR.parent / "processed"
    out.mkdir(parents=True, exist_ok=True)
    pd.concat(daily, ignore_index=True).to_parquet(out / "options_daily.parquet", index=False)
    if monthly:
        pd.concat(monthly, ignore_index=True).to_parquet(out / "chains_monthly.parquet", index=False)
    prices.to_parquet(out / "underlying.parquet", index=False)

    log_df = pd.DataFrame(log)
    log_path = eodhd_cache.CACHE_DIR.parent.parent / "outputs" / "download_log.csv"
    log_df.to_csv(log_path, index=False)
    empty = log_df[log_df["rows"] == 0]["date"].tolist()
    print(f"done: {eodhd_cache.NETWORK_REQUESTS} network requests this run; empty dates: {empty or 'none'}")


if __name__ == "__main__":
    main()
