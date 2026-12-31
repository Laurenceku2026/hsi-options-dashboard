"""Global Streamlit typography + Plotly font defaults."""

from __future__ import annotations

import textwrap

import streamlit as st

PLOTLY_FONT = dict(size=15, family="Arial, Microsoft YaHei, sans-serif")
PLOTLY_TITLE_FONT = dict(size=18)
PLOTLY_AXIS_TITLE = dict(size=15)
PLOTLY_TICK = dict(size=13)


def inject_dashboard_typography() -> None:
    st.markdown(
        """
<style>
/* 整體略放大（相對 Streamlit 預設 ~14px） */
.stApp, .main .block-container {
  font-size: 1.0625rem;
  line-height: 1.55;
}
/* 副標題 / caption 預設太小 */
p, .stMarkdown p { font-size: 1.02rem; }
div[data-testid="stCaptionContainer"] p,
div[data-testid="stCaptionContainer"] {
  font-size: 1.05rem !important;
  line-height: 1.55 !important;
  color: #31333F !important;
}
/* 重點說明行（共振、多空佔比、表注） */
.dashboard-note {
  font-size: 1.08rem;
  line-height: 1.6;
  margin: 0.35rem 0 0.75rem 0;
  color: #1f2937;
}
.dashboard-note strong { font-weight: 600; }
/* 分頁：近月 / 次月 / 季月 / 遠月 —— 每格一個可見外框，比照「下載 Excel」按鈕。
   Streamlit >=1.6x 已改用 react-aria tabs（[data-testid="stTab"]），
   不再輸出 BaseWeb 的 button[data-baseweb="tab"]；兩套選擇器都保留以相容。 */
div[data-testid="stTabs"] [role="tablist"] {
  gap: 0.5rem !important;
  border-bottom: none !important;
  padding-bottom: 0.2rem !important;
}
/* tab-list 自帶的貫穿底線（::after）與選中紅底線要讓位給外框 */
div[data-testid="stTabs"] [role="tablist"]::after { display: none !important; }
div[data-testid="stTabs"] .react-aria-SelectionIndicator { display: none !important; }
div[data-baseweb="tab-list"] {
  gap: 0.5rem !important;
  border-bottom: none !important;
}
button[data-baseweb="tab"], [data-testid="stTab"] {
  box-sizing: border-box !important;
  height: auto !important;
  min-height: 2.3rem !important;
  font-size: 1rem !important;
  font-weight: 600 !important;
  padding: 0.35rem 0.85rem !important;
  border: 1px solid rgba(49, 51, 63, 0.28) !important;
  border-radius: 0.5rem !important;
  background: #ffffff !important;
  color: #31333f !important;
  box-shadow: 0 1px 2px rgba(31, 41, 55, 0.05) !important;
}
button[data-baseweb="tab"]:hover, [data-testid="stTab"]:hover {
  border-color: #8a94a6 !important;
  background: #f7f9fc !important;
}
button[data-baseweb="tab"][aria-selected="true"], [data-testid="stTab"][aria-selected="true"] {
  border: 1px solid var(--primary-color, #ff4b4b) !important;
  background: rgba(255, 75, 75, 0.07) !important;
  color: var(--primary-color, #ff4b4b) !important;
  box-shadow: 0 1px 5px rgba(255, 75, 75, 0.14) !important;
}
/* 頂部四格指標 */
div[data-testid="stMetricLabel"] {
  font-size: 1.05rem !important;
  font-weight: 600 !important;
}
div[data-testid="stMetricValue"] {
  font-size: 1.85rem !important;
}
div[data-testid="stMetricDelta"] {
  font-size: 0.98rem !important;
  white-space: normal !important;
}
/* 折疊說明 */
div[data-testid="stExpander"] details summary {
  font-size: 1.08rem !important;
  font-weight: 600 !important;
}
div[data-testid="stExpander"] .streamlit-expanderContent,
div[data-testid="stExpander"] .streamlit-expanderContent p,
div[data-testid="stExpander"] .streamlit-expanderContent li {
  font-size: 1.05rem !important;
  line-height: 1.65 !important;
}
/* 表格 */
div[data-testid="stDataFrame"] div { font-size: 0.98rem !important; }
div[data-testid="stDataFrame"] th { font-size: 0.95rem !important; }
/* 側欄略小但仍可讀 */
section[data-testid="stSidebar"] .stMarkdown p,
section[data-testid="stSidebar"] .stCaption {
  font-size: 0.98rem !important;
}
</style>
""",
        unsafe_allow_html=True,
    )


def render_note(markdown_text: str) -> None:
    """Key lines as st.markdown (global CSS enlarges main text vs st.caption)."""
    body = textwrap.dedent(markdown_text or "").strip()
    if body:
        st.markdown(body)


def apply_plotly_layout_defaults(fig, **layout_kw):
    """Merge readable fonts into a Plotly figure."""
    base = dict(
        font=PLOTLY_FONT,
        title_font=PLOTLY_TITLE_FONT,
        margin=dict(l=48, r=24, t=56, b=48),
    )
    base.update(layout_kw)
    fig.update_layout(**base)
    fig.update_xaxes(title_font=PLOTLY_AXIS_TITLE, tickfont=PLOTLY_TICK)
    fig.update_yaxes(title_font=PLOTLY_AXIS_TITLE, tickfont=PLOTLY_TICK)
    return fig