"""Shared paths, cache helpers, and MLB Stats API utilities."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CACHE = DATA / "cache"
API_ROOT = "https://statsapi.mlb.com/api/v1"


def api_session() -> requests.Session:
    retry = Retry(
        total=5,
        connect=5,
        read=5,
        status=5,
        backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers.update({"User-Agent": "MLB-Scoring-Model/1.0 (research)"})
    return session


class StatsApi:
    def __init__(self, min_interval: float = 0.25, session: requests.Session | None = None):
        self.session = session or api_session()
        self.min_interval = min_interval
        self.last_request = 0.0

    def get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        wait = self.min_interval - (time.monotonic() - self.last_request)
        if wait > 0:
            time.sleep(wait)
        response = self.session.get(url, params=params, timeout=30)
        self.last_request = time.monotonic()
        response.raise_for_status()
        return response.json()

    def endpoint(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.get(f"{API_ROOT}/{path.lstrip('/')}", params=params)


def read_frame(stem: Path) -> pd.DataFrame:
    """Read a cached parquet file, falling back to its CSV companion."""
    parquet = stem.with_suffix(".parquet")
    csv = stem.with_suffix(".csv")
    if parquet.exists():
        try:
            return pd.read_parquet(parquet)
        except (ImportError, ValueError, OSError):
            pass
    if csv.exists():
        return pd.read_csv(csv)
    return pd.DataFrame()


def write_frame(frame: pd.DataFrame, stem: Path) -> None:
    stem.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(stem.with_suffix(".csv"), index=False)
    try:
        frame.to_parquet(stem.with_suffix(".parquet"), index=False)
    except (ImportError, ValueError):
        pass


def read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
