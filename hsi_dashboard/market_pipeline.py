"""Fetch Futu data once per refresh, compute OIC/walls, store in session.

``load_dashboard_data`` is the *single-writer* path used by the systemd capture
unit.  The Streamlit front end uses ``load_display_data`` instead, which reads
the finished shared snapshot published by that unit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd

from hsi_dashboard.algorithm import (
    ResonanceResult,
    attach_oi_delta,
    compute_oic_columns,
    detect_resonance,
    find_walls,
    label_flow_simple,
)
from hsi_dashboard.data_fetcher import BoardExpiry, fetch_market_data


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
    return fetch_market_data(host, port, use_mock=False)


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


def _unavailable(endpoint: str, message: str) -> DashboardData:
    now = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M:%S")
    return DashboardData(
        spot=0.0,
        boards=[],
        chains=[],
        processed=[],
        walls_list=[],
        resonance=detect_resonance([]),
        kline=pd.DataFrame(),
        err=message,
        fetched_at=now,
        endpoint=endpoint,
    )


def load_display_data(
    host: str,
    port: int,
    *,
    use_mock: bool,
    prev_oi: Optional[Dict[str, float]],
    shared_ttl: Optional[float] = None,
    allow_direct: bool = True,
) -> DashboardData:
    """
    Front-end entry: read the shared finished snapshot instead of opening OpenD.

    The systemd capture unit is the single writer.  A direct fetch is only a
    fallback for the window before that unit has produced its first snapshot
    (or while it is down); a cross-process single-flight lock plus a global
    minimum interval keep N concurrent users down to at most one such fetch.
    Mock mode keeps the old in-process behaviour for local dev / AppTest.
    """
    if use_mock:
        return load_dashboard_data(host, port, use_mock=True, prev_oi=prev_oi)
    from . import live_board

    endpoint = f"{host}:{port}"
    snap = live_board.read_snapshot(max_age=shared_ttl)
    if snap is not None:
        return snap
    if not allow_direct:
        return _unavailable(endpoint, "共享即時盤快照尚未產生，請稍後再試")

    with live_board.single_flight() as acquired:
        # The lock winner (capture unit or another session) may have just
        # published a snapshot while we were waiting.
        snap = live_board.read_snapshot(max_age=shared_ttl)
        if snap is not None:
            return snap
        if not acquired:
            return _unavailable(endpoint, "即時盤正在更新，請稍後再試")
        if not live_board.can_direct_fetch():
            stale = live_board.read_snapshot(max_age=live_board.SNAPSHOT_TTL * 4)
            if stale is not None:
                return stale
            return _unavailable(endpoint, "即時盤正在更新，請稍後再試")

        live_board.mark_direct_fetch()
        data = load_dashboard_data(host, port, use_mock=False, prev_oi=prev_oi)
        if data.err:
            live_board.log_run("direct_error", str(data.err)[:250])
        else:
            live_board.write_snapshot(data)
            live_board.log_run("direct_ok", f"fetched_at={data.fetched_at}")
        return data
