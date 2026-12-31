"""Public section: month / quarter / year rolling calls + auditable track record."""
from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from . import horizon_forecast
from .i18n import t

_ORDER = {h: i for i, h in enumerate(horizon_forecast.HORIZONS)}
_TRACK_COLS = ("hz_track_h", "hz_track_v", "hz_track_targets", "hz_track_settled",
               "hz_track_hit", "hz_track_mae", "hz_track_improve")
_VINTAGE_COLS = ("as_of", "horizon", "target_d", "pred_low", "pred_high",
                 "pred_close", "days_left", "actual_close", "err_pct", "hit")


def _track_frame(records: List[Dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for r in records:
        rows.append({
            t("hz_track_h"): t("hz_" + r["horizon"]),
            t("hz_track_v"): r["vintages"],
            t("hz_track_targets"): r["targets"],
            t("hz_track_settled"): r["settled"],
            t("hz_track_hit"): ("—" if r["hit_rate"] is None else f"{r['hit_rate']:.0%}"),
            t("hz_track_mae"): ("—" if r["mae"] is None else f"{r['mae']:.2%}"),
            t("hz_track_improve"): ("—" if r["revision_improvement"] is None
                                    else f"{r['revision_improvement']:+.2%}"),
        })
    return pd.DataFrame(rows)


def _vintage_frame(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    for c in ("pred_low", "pred_high", "pred_close", "actual_close", "err_pct"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").round(4)
    keep = [c for c in _VINTAGE_COLS if c in df.columns]
    return df[keep].rename(columns={c: t("hz_col_" + c) for c in keep})


def render_horizon_section() -> None:
    st.markdown(f"**{t('hz_title')}**")
    try:
        conn = horizon_forecast.connect()
        latest = horizon_forecast.latest(conn)
        records = horizon_forecast.track_record(conn)
        vint = horizon_forecast.vintages(conn, limit=200)
        conn.close()
    except Exception as exc:  # noqa: BLE001
        st.caption(f"{t('hz_empty')} ({exc})")
        return
    if not latest:
        st.caption(t("hz_empty"))
        return

    cols = st.columns(3)
    for col, r in zip(cols, sorted(latest, key=lambda x: _ORDER.get(x["horizon"], 9))):
        col.metric(t("hz_" + r["horizon"]) + " · " + str(r["target_d"]),
                   f"{float(r['pred_low']):,.0f} – {float(r['pred_high']):,.0f}",
                   t("hz_dir_" + str(r["pred_dir"] or "flat")))
        col.caption(t("hz_meta", center=f"{float(r['pred_close']):,.0f}",
                      days=int(r["days_left"] or 0), vol=f"{float(r['vol'] or 0):.2%}"))

    st.markdown(f"**{t('hz_track_title')}**")
    st.dataframe(_track_frame(records), use_container_width=True, height=140)
    st.caption(t("hz_track_note"))

    df = _vintage_frame(vint)
    if not df.empty:
        st.markdown(f"**{t('hz_revision_title')}**")
        st.dataframe(df.head(30), use_container_width=True, height=280)
    st.caption(t("hz_caption"))
