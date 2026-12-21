# Historical AAPL options analysis with EODHD

Daily 30-day ATM implied volatility, 30-day 25-delta skew and open interest for AAPL from
2023-10-02 to 2026-12-14, built in Python from EODHD's US Stock Options Data API.

## Contents

| Path | What it is |
|---|---|
| `notebooks/aapl_options_analysis.ipynb` | The whole analysis, top to bottom: download, daily dataset, checks and charts |
| `notebooks/data_checks.ipynb` | The checks behind the method: `tradetime` vs observation date, daily requests vs full chains, OI reporting, incomplete dates, records the narrow request misses, the wings check and three dates worked by hand |
| `outputs/aapl_daily_metrics.csv` | The processed daily dataset, one row per trading date |
| `outputs/oi_example_2024-01-31.csv` | Missing-OI shares by maturity and moneyness on 2024-01-31 |
| `outputs/figures/` | The charts, as 200 dpi PNGs |

## Running it

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

**From the processed CSV (no API key needed).** Open `notebooks/aapl_options_analysis.ipynb` and
run all cells with `DOWNLOAD = False` (the default). Steps 1 to 6 are skipped, and the checks
and charts are built from `outputs/aapl_daily_metrics.csv`.

**Full rebuild.** Create `.env` in the repository root with `EODHD_API_KEY=<your key>`, set
`DOWNLOAD = True` in the first code cell and run all cells. The first run makes about 805
requests (EODHD counts each as 10 API calls) and caches every response under `data/`; later
runs read the cache and make no calls. `data_checks.ipynb` needs this cache and adds the
full chain for 39 dates, one per month (97 requests for the 40 full chains, including
2024-01-31).

The option records are licensed by EODHD and aren't included in this repository.
