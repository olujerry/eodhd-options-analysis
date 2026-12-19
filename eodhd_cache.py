"""Cached GET requests to EODHD.

Every response is saved under data/raw/ keyed by endpoint and parameters, so a
repeated request is read from disk instead of spending another API call.
The API token is read from .env and never written to disk or printed.
"""

import hashlib
import json
import os
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_URL = "https://eodhd.com/api"
CACHE_DIR = Path(__file__).resolve().parent / "data" / "raw"
NETWORK_REQUESTS = 0  # calls that actually reached EODHD in this process (cache hits excluded)

load_dotenv(Path(__file__).resolve().parent / ".env")


def _cache_path(path: str, params: dict) -> Path:
    key = json.dumps({"path": path, "params": params}, sort_keys=True)
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    name = path.strip("/").replace("/", "_")
    return CACHE_DIR / f"{name}_{digest}.json"


def get(path: str, params: dict, refresh: bool = False) -> dict:
    """GET {BASE_URL}{path} with params; return the parsed JSON body.

    The saved file records the request (without the token), the HTTP status and the body.
    """
    cache_file = _cache_path(path, params)
    if cache_file.exists() and not refresh:
        return json.loads(cache_file.read_text(encoding="utf-8"))["body"]

    response = requests.get(
        BASE_URL + path,
        params={**params, "api_token": os.environ["EODHD_API_KEY"], "fmt": "json"},
        timeout=60,
    )
    try:
        body = response.json()
    except ValueError:
        body = {"non_json_body": response.text[:2000]}

    global NETWORK_REQUESTS
    NETWORK_REQUESTS += 1

    # Only successful responses are cached, so a rate-limit or server error is retried on the
    # next run instead of being served from disk as if it were data.
    if not response.ok:
        raise RuntimeError(f"EODHD returned {response.status_code} for {path} {params}")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    record = {"path": path, "params": params, "status": response.status_code, "body": body}
    cache_file.write_text(json.dumps(record), encoding="utf-8")
    return body


def get_all_pages(path: str, params: dict, limit: int = 1000, max_pages: int = 11) -> list:
    """Follow page[offset] until links.next is empty; return all records.

    The marketplace docs state a 10,000 maximum offset, so max_pages=11 covers the
    largest reachable result. Raises if a result is cut off at that ceiling.
    """
    records = []
    for page in range(max_pages):
        body = get(path, {**params, "page[limit]": limit, **({"page[offset]": page * limit} if page else {})})
        records.extend(body.get("data", []))
        if not (body.get("links") or {}).get("next"):
            return records
    raise RuntimeError(f"More than {max_pages * limit} records for {params}; split the request")
