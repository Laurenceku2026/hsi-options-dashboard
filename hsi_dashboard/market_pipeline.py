"""Fetch Futu data once per refresh, compute OIC/walls, store in session."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd

from hsi_dashboard.config import opend_connect_timeout
from hsi_dashboard.algorithm import (
    ResonanceResult,
    attach_oi_delta,
    compute_oic_columns,
    detect_resonance,
    find_walls,
    label_flow_simple,
)
from hsi_dashboard.data_fetcher import BoardExpiry, fetch_market_data
from hsi_dashboard.i18n import t


@dataclass
class DashboardData:
    spot: float
    boards: List[BoardExpiry]
    chains: List[pd.DataFrame]
    processed: List[pd.DataFrame]
    walls_list: list
    resonance: ResonanceResult
    kline: pd.DataFrame
    err: Optional[str]
    fetched_at: str
    endpoint: str


def _process_chains(
    chains: List[pd.DataFrame],
    spot: float,
    prev_oi: Optional[Dict[str, float]],
) -> tuple[List[pd.DataFrame], list]:
    processed: List[pd.DataFrame] = []
    walls_list = []
    for raw in chains:
        work = attach_oi_delta(raw, prev_oi)
        work = compute_oic_columns(work)
        work["flow_tag"] = work.apply(label_flow_simple, axis=1)
        processed.append(work)
        walls_list.append(find_walls(work, spot))
    return processed, walls_list


def _fetch_market_timed(
    host: str,
    port: int,
    use_mock: bool,
) -> Tuple[float, List[BoardExpiry], List[pd.DataFrame], pd.DataFrame, Optional[str]]:
    if use_mock:
        return fetch_market_data(host, port, use_mock=True)
    timeout = opend_connect_timeout()
    # futu-api can be slow on full HSI chains; cap wait so UI can show timeout message.
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(fetch_market_data, host, port, use_mock=False)
        try:
            return future.result(timeout=max(timeout, 60))
        except FuturesTimeout:
            return (
                0.0,
                [],
                [],
                pd.DataFrame(),
                t("fetch_timeout", host=host, port=port, seconds=timeout),
            )


def load_dashboard_data(
    host: str,
    port: int,
    *,
    use_mock: bool,
    prev_oi: Optional[Dict[str, float]],
) -> DashboardData:
    """
    Single entry: OpenD fetch (one quote_ctx, closed in fetch_market_data) + OIC / walls.
    """
    endpoint = f"{host}:{port}"
    now = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M:%S")
    spot, boards, chains, kline, err = _fetch_market_timed(host, port, use_mock)
    if err:
        return DashboardData(
            spot=0.0,
            boards=boards or [],
            chains=chains or [],
            processed=[],
            walls_list=[],
            resonance=detect_resonance([]),
            kline=pd.DataFrame(),
            err=err,
            fetched_at=now,
            endpoint=endpoint,
        )
    processed, walls_list = _process_chains(chains, spot, prev_oi)
    resonance = detect_resonance(walls_list)
    return DashboardData(
        spot=spot,
        boards=boards,
        chains=chains,
        processed=processed,
        walls_list=walls_list,
        resonance=resonance,
        kline=kline,
        err=None,
        fetched_at=now,
        endpoint=endpoint,
    )