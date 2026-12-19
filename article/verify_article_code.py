"""Check the article's code against the notebook's daily dataset.

Runs article_code on the cached data (no API calls) and prints the largest difference per column
against outputs/aapl_daily_metrics.csv. With --live it also makes two real requests to check the
pagination in get_options (a two-page full chain for 2023-10-02).
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import article_code as ac  # noqa: E402

processed = ROOT / "data" / "processed"
prices = pd.read_parquet(processed / "underlying.parquet").set_index("date")["close"]
frames = [pd.read_parquet(processed / "options_daily.parquet"), pd.read_parquet(processed / "chains_monthly.parquet")]

data = ac.by_observation_date(frames, prices)
ours = ac.daily_dataset(data, prices)
ref = pd.read_csv(ROOT / "outputs" / "aapl_daily_metrics.csv", index_col="date")

print(f"{'column':22} {'max abs diff':>14} {'values (article / notebook)':>30}")
for col in ["atm_iv_30d", "put_iv_25d", "call_iv_25d", "skew_30d", "call_oi", "put_oi", "put_call_oi_ratio",
            "call_oi_coverage", "put_oi_coverage"]:
    diff = (ours[col] - ref[col]).abs().max()
    print(f"{col:22} {diff:14.3g} {ours[col].notna().sum():>15} / {ref[col].notna().sum()}")
flag = ours["oi_complete"].fillna(False).astype(bool)
print("oi_complete differs on", int((flag != (ref["oi_complete"] & ref["records_complete"])).sum()), "dates",
      "(the notebook also requires records_complete)")

if "--live" in sys.argv:
    chain = ac.get_options({"filter[underlying_symbol]": "AAPL",
                            "filter[tradetime_from]": "2023-10-02", "filter[tradetime_to]": "2023-10-02"})
    print("live full chain 2023-10-02:", len(chain), "records (cached download: 1,904)")
