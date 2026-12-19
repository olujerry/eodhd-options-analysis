# Historical AAPL options analysis with EODHD

Daily 30-day ATM implied volatility, 30-day 25-delta skew and open interest for AAPL from
2023-10-02 to 2026-12-14, built in Python from EODHD's US Stock Options Data API.

## Contents

| Path | What it is |
|---|---|
| `notebooks/aapl_options_analysis.ipynb` | The full workflow, executed, with charts and findings |
| `metrics.py` | Metric calculations for one date's chain |
| `download.py` | The download: one narrow request per trading date, plus monthly full chains |
| `eodhd_cache.py` | Cached GET requests; the API key comes from `.env` and is never written out |
| `article/article_code.py` | The article's code in one file |
| `article/verify_article_code.py` | Checks `article_code.py` against the notebook's daily dataset |
| `outputs/aapl_daily_metrics.csv` | Daily dataset, one row per trading date |

## Running it

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Create `.env` with `EODHD_API_KEY=<your key>`, then:

```
.venv\Scripts\python download.py
```

The first run makes about 900 requests (each counts as 10 EODHD API calls) and caches every
response in `data/raw/`; later runs read the cache. It writes the combined files to
`data/processed/`. The option data is licensed by EODHD and isn't included in this repository,
so you need your own API key.

Then run the notebook from a fresh kernel, for example:

```
.venv\Scripts\python -m ipykernel install --sys-prefix --name eodhd-options
.venv\Scripts\jupyter nbconvert --to notebook --execute --inplace --ExecutePreprocessor.kernel_name=eodhd-options notebooks/aapl_options_analysis.ipynb
```

The notebook reads only local files, so it needs no API key. A full run takes about five minutes.

To check the article's code against the daily dataset:

```
.venv\Scripts\python article\verify_article_code.py
```
