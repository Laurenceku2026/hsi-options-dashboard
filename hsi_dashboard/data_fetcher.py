from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import pandas as pd

from .chain_gate import get_option_chain
from .config import CHAIN_STRIKES_PER_SIDE, HSI_STRIKE_STEP, underlying_code
from .mock_data import mock_chain_for_expiry, mock_daily_kline, mock_expiry_meta, mock_spot


@dataclass
class BoardExpiry:
    strike_time: str
    label: str
    expiration_cycle: str
    days_to_expiry: int


# Monthly boards shown on the live dashboard: 2612 -> 2703 (four contracts).
# The replay engine and AI overviews are list-based (zip over boards), so the
# count can change without touching the analytics layers.
BOARD_COUNT = 4
_BOARD_LABELS = ("near", "next", "quarter", "fourth")


def pick_board_expiries(exp_df: pd.DataFrame, count: int = BOARD_COUNT) -> List[BoardExpiry]:
    future = exp_df[exp_df["option_expiry_date_distance"] > 0].copy()
    if future.empty:
        return []
    monthly = future[future["expiration_cycle"] == "MONTH"]
    source = monthly if len(monthly) >= count else future
    boards: List[BoardExpiry] = []
    for i in range(min(count, len(source))):
        row = source.iloc[i]
        label = _BOARD_LABELS[i] if i < len(_BOARD_LABELS) else f"board{i + 1}"
        boards.append(
            BoardExpiry(
                strike_time=str(row["strike_time"]),
                label=label,
                expiration_cycle=str(row.get("expiration_cycle", "")),
                days_to_expiry=int(row["option_expiry_date_distance"]),
            )
        )
    return boards


def pick_three_board_expiries(exp_df: pd.DataFrame) -> List[BoardExpiry]:
    """Backwards-compatible alias for callers that still use the old name."""
    return pick_board_expiries(exp_df, 3)


def _trim_option_chain(chain: pd.DataFrame, spot: float) -> pd.DataFrame:
    """Keep ATM window only — full HSI chains are huge and slow over OpenD."""
    if chain.empty or "strike_price" not in chain.columns:
        return chain
    band = CHAIN_STRIKES_PER_SIDE * HSI_STRIKE_STEP
    lo, hi = spot - band, spot + band
    trimmed = chain[(chain["strike_price"] >= lo) & (chain["strike_price"] <= hi)].copy()
    return trimmed if not trimmed.empty else chain


def _normalize_chain_snapshot(chain: pd.DataFrame, snap: pd.DataFrame) -> pd.DataFrame:
    merged = chain.merge(snap, on="code", how="left", suffixes=("", "_snap"))
    oi_col = "option_open_interest" if "option_open_interest" in merged.columns else "open_interest"
    merged["open_interest"] = pd.to_numeric(merged.get(oi_col), errors="coerce").fillna(0)
    for col in ("last_price", "prev_close_price", "volume", "turnover"):
        if col in merged.columns:
            merged[col] = pd.to_numeric(merged[col], errors="coerce")
    return merged


def fetch_spot_and_boards(
    host: str,
    port: int,
    *,
    use_mock: bool = False,
) -> Tuple[float, List[BoardExpiry], List[pd.DataFrame], Optional[str]]:
    """
    Returns (spot, board meta, list of chain DataFrames per board, error message).
    """
    if use_mock:
        spot = mock_spot()
        meta_df = mock_expiry_meta()
        boards = [
            BoardExpiry(r.strike_time, r.board_label, "MONTH", int(r.option_expiry_date_distance))
            for r in meta_df.itertuples()
        ]
        chains = [mock_chain_for_expiry(b.strike_time, spot) for b in boards]
        return spot, boards, chains, None

    from futu import RET_OK, AuType, KLType, OpenQuoteContext

    code = underlying_code()
    ctx = OpenQuoteContext(host=host, port=port)
    try:
        ret, snap = ctx.get_market_snapshot([code])
        if ret != RET_OK:
            return 0.0, [], [], str(snap)
        spot = float(snap["last_price"].iloc[0])

        ret, exp = ctx.get_option_expiration_date(code)
        if ret != RET_OK:
            return spot, [], [], str(exp)

        boards = pick_board_expiries(exp)
        chains: List[pd.DataFrame] = []
        for board in boards:
            ret, chain = get_option_chain(ctx, code, start=board.strike_time, end=board.strike_time)
            if ret != RET_OK:
                return spot, boards, chains, f"{board.strike_time}: {chain}"
            chain = _trim_option_chain(chain, spot)
            codes = chain["code"].tolist()
            snap_parts = []
            for i in range(0, len(codes), 200):
                ret, part = ctx.get_market_snapshot(codes[i : i + 200])
                if ret != RET_OK:
                    return spot, boards, chains, str(part)
                snap_parts.append(part)
            snap_all = pd.concat(snap_parts, ignore_index=True)
            chains.append(_normalize_chain_snapshot(chain, snap_all))
        return spot, boards, chains, None
    finally:
        ctx.close()


def fetch_index_kline(host: str, port: int, *, use_mock: bool = False, count: int = 150) -> pd.DataFrame:
    if use_mock:
        return mock_daily_kline()

    from futu import RET_OK, AuType, KLType, OpenQuoteContext

    code = underlying_code()
    ctx = OpenQuoteContext(host=host, port=port)
    try:
        ret, data, _ = ctx.request_history_kline(
            code,
            ktype=KLType.K_DAY,
            max_count=count,
            autype=AuType.QFQ,
        )
        if ret != RET_OK or data is None or data.empty:
            return pd.DataFrame()
        return data
    finally:
        ctx.close()


def fetch_market_data(
    host: str,
    port: int,
    *,
    use_mock: bool = False,
    kline_count: int = 150,
) -> Tuple[float, List[BoardExpiry], List[pd.DataFrame], pd.DataFrame, Optional[str]]:
    """
    One OpenQuoteContext session: spot, option chains, daily kline; always closed in ``finally``.
    """
    if use_mock:
        spot = mock_spot()
        meta_df = mock_expiry_meta()
        boards = [
            BoardExpiry(r.strike_time, r.board_label, "MONTH", int(r.option_expiry_date_distance))
            for r in meta_df.itertuples()
        ]
        chains = [mock_chain_for_expiry(b.strike_time, spot) for b in boards]
        return spot, boards, chains, mock_daily_kline(), None

    from futu import RET_OK, AuType, KLType, OpenQuoteContext

    code = underlying_code()
    ctx = OpenQuoteContext(host=host, port=port)
    try:
        ret, snap = ctx.get_market_snapshot([code])
        if ret != RET_OK:
            return 0.0, [], [], pd.DataFrame(), str(snap)
        spot = float(snap["last_price"].iloc[0])

        ret, exp = ctx.get_option_expiration_date(code)
        if ret != RET_OK:
            return spot, [], [], pd.DataFrame(), str(exp)

        boards = pick_board_expiries(exp)
        loaded_boards: List[BoardExpiry] = []
        chains: List[pd.DataFrame] = []
        fail_notes: List[str] = []
        for board in boards:
            # One board failing (e.g. a shared rate-limit window) must not wipe
            # out the whole dashboard; skip it and keep the other boards aligned.
            ret, chain = get_option_chain(ctx, code, start=board.strike_time, end=board.strike_time)
            if ret != RET_OK or chain is None or chain.empty:
                fail_notes.append(f"{board.strike_time}: {chain}")
                continue
            chain = _trim_option_chain(chain, spot)
            codes = chain["code"].tolist()
            if not codes:
                continue
            snap_parts = []
            snapshot_ok = True
            for i in range(0, len(codes), 200):
                ret, part = ctx.get_market_snapshot(codes[i : i + 200])
                if ret != RET_OK:
                    fail_notes.append(str(part))
                    snapshot_ok = False
                    break
                snap_parts.append(part)
            if not snapshot_ok or not snap_parts:
                continue
            snap_all = pd.concat(snap_parts, ignore_index=True)
            loaded_boards.append(board)
            chains.append(_normalize_chain_snapshot(chain, snap_all))
        if not chains:
            return spot, [], [], pd.DataFrame(), "; ".join(fail_notes) or "no option chain returned"

        # Real A/B/X from tick-by-tick data (HK option LV2). Failures are
        # isolated per contract; chains without ticks fall back to price+r proxy.
        try:
            from .tick_flow import attach_tick_abx

            attach_tick_abx(ctx, chains)
        except Exception:
            pass

        kline = pd.DataFrame()
        ret, kdata, _ = ctx.request_history_kline(
            code,
            ktype=KLType.K_DAY,
            max_count=min(kline_count, 90),
            autype=AuType.QFQ,
        )
        if ret == RET_OK and kdata is not None and not kdata.empty:
            kline = kdata
        return spot, loaded_boards, chains, kline, None
    finally:
        ctx.close()