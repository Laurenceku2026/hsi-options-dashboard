"""Top-20 financial news tab (public, no login required)."""
from __future__ import annotations

import html
from typing import Any, Dict, List

import streamlit as st

from . import news_feed
from .i18n import t
from .ui_typography import render_note

_MARKETS = ("hk", "cn", "us")
_CARD = ("border:1px solid rgba(128,128,128,.28);border-radius:8px;"
         "padding:9px 13px;margin:6px 0;line-height:1.5")
_TAG = ("display:inline-block;padding:1px 7px;border-radius:10px;font-size:.76rem;"
        "background:rgba(31,111,235,.12);color:#1f6feb;margin-right:6px")


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _headline(item: Dict[str, Any]) -> str:
    """Chinese translation as the main line; English original below it."""
    if item.get("lang") != "en":
        return _esc(item.get("title"))
    zh = item.get("title_zh")
    main = _esc(zh) if zh else _esc(item.get("title"))
    sub = (f'<div style="font-size:.83rem;opacity:.72;margin-top:2px">'
           f'EN&nbsp; {_esc(item.get("title"))}</div>') if zh else ""
    return main + sub


def _card(idx: int, item: Dict[str, Any]) -> str:
    market = item.get("market", "cn")
    tag = _esc(t(f"news_market_{market}"))
    when = _esc((item.get("time") or "")[:16])
    source = _esc(item.get("source") or "")
    meta = (f'<div style="font-size:.78rem;opacity:.7;margin-bottom:4px">'
            f'<span style="{_TAG}">{tag}</span>#{idx:02d} &nbsp; {when} &nbsp;·&nbsp; {source}</div>')
    link = item.get("url") or ""
    anchor = (f'<a href="{_esc(link)}" target="_blank" rel="noopener nofollow" '
              f'style="font-size:.8rem;text-decoration:none">{_esc(t("news_open"))} ↗</a>') if link else ""
    summary = item.get("summary") or ""
    summary_html = ""
    if summary and item.get("lang") != "en":
        summary_html = (f'<div style="font-size:.8rem;opacity:.66;margin-top:4px">'
                        f'{_esc(summary[:150])}</div>')
    return (f'<div style="{_CARD}">{meta}'
            f'<div style="font-weight:600">{_headline(item)}</div>'
            f'{summary_html}<div style="margin-top:5px">{anchor}</div></div>')


def render_news_tab() -> None:
    st.markdown(f"**{t('news_title')}**")
    render_note(t("news_caption"))

    labels = {t("news_filter_all"): "all"}
    labels.update({t(f"news_filter_{m}"): m for m in _MARKETS})
    left, right = st.columns([4, 1], gap="small")
    with left:
        choice = st.radio(t("news_filter_label"), list(labels), horizontal=True,
                          key="news_market_filter", label_visibility="collapsed")
        market = labels[choice]
    with right:
        refresh = st.button(t("news_refresh"), key="news_refresh_btn",
                            use_container_width=True)

    data = news_feed.load_news(force=refresh)
    items: List[Dict[str, Any]] = data.get("items", [])
    shown = [x for x in items if market == "all" or x.get("market") == market]

    st.caption(t("news_updated", at=data.get("fetched_at") or "—",
                 n=len(shown), total=len(items)))
    if data.get("stale"):
        st.warning(t("news_stale"))
    untranslated = sum(1 for x in shown if x.get("lang") == "en" and not x.get("title_zh"))
    if untranslated:
        st.caption(t("news_translate_unavailable", n=untranslated))

    if not shown:
        st.info(t("news_empty"))
    for i, item in enumerate(shown, 1):
        st.markdown(_card(i, item), unsafe_allow_html=True)

    st.caption(t("news_disclaimer"))
    if data.get("errors"):
        with st.expander(t("news_source_status"), expanded=False):
            st.caption(" · ".join(_esc(e) for e in data["errors"]))
