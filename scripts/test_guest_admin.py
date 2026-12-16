"""Admin guest-activity list and store aggregation.

Guests have no account row; their charges live in usage_events under
guest:<id>. The admin panel should list them with remaining quota and
per-action counts.

Run: .venv/Scripts/python.exe scripts/test_guest_admin.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_guest_admin_")
os.environ.pop("HSI_ADMIN_PASSWORD_SHA256", None)
os.environ.update(
    {
        "HSI_DB_PATH": os.path.join(_TMP, "test.sqlite3"),
        "HSI_AUTH_SECRET": "unit-test-only-signing-secret",
        "HSI_ADMIN_USER": "Laurence_ku",
        "HSI_ADMIN_PASSWORD": "UnitTestAdmin#2026",  # NOT the production password
        "USE_MOCK_DATA": "true",
        "ENABLE_LIVE_OPEND": "false",
    }
)

from streamlit.testing.v1 import AppTest  # noqa: E402
from hsi_dashboard import store  # noqa: E402

APP = os.path.join(ROOT, "app.py")


def _by_key(elements, key: str):
    for e in elements:
        if getattr(e, "key", None) == key:
            return e
    raise AssertionError(f"element with key={key!r} not found")


def test_store_aggregates_guest_usage() -> None:
    store.init_db()
    a = "guest:aaaa1111"
    b = "guest:bbbb2222"
    assert store.consume(a, "manual_refresh", "d1")[0]
    assert store.consume(a, "ai_insight", "d2")[0]
    assert store.consume(a, "excel_export", "d3")[0]
    assert store.consume(b, "manual_refresh", "d4")[0]
    rows = store.list_guest_activity()
    by_id = {r["guest_id"]: r for r in rows}
    assert set(by_id) == {"aaaa1111", "bbbb2222"}, by_id
    ra = by_id["aaaa1111"]
    assert ra["used"] == 3 and ra["remaining"] == store.FREE_QUOTA - 3
    assert (ra["manual_refresh"], ra["excel_export"], ra["ai_insight"]) == (1, 1, 1)
    assert ra["first_seen"] and ra["last_seen"]
    rb = by_id["bbbb2222"]
    assert rb["used"] == 1 and rb["manual_refresh"] == 1
    # Most recently active guest comes first.
    assert rows[0]["guest_id"] == "bbbb2222"
    print("  PASS store.list_guest_activity aggregates per guest id")


def test_admin_panel_lists_guests() -> None:
    at = AppTest.from_file(APP, default_timeout=90).run()
    _by_key(at.get("button"), "hsi_admin_gear").click().run()
    _by_key(at.get("text_input"), "hsi_adm_user").set_value("Laurence_ku").run()
    _by_key(at.get("text_input"), "hsi_adm_pw").set_value("UnitTestAdmin#2026").run()
    _by_key(at.get("button"), "hsi_adm_login_btn").click().run()
    errs = [e.value for e in at.exception]
    assert not errs, errs
    labels = [str(e.label) for e in at.get("expander")]
    assert any("訪客記錄" in s for s in labels), labels
    guest_tables = [
        df for df in at.dataframe
        if "訪客編號" in list(df.value.columns)
    ]
    assert guest_tables, "guest table missing from admin panel"
    df = guest_tables[0].value
    assert set(df["訪客編號"]) == {"aaaa1111", "bbbb2222"}, df
    row = df[df["訪客編號"] == "aaaa1111"].iloc[0]
    assert int(row["已用次數"]) == 3 and int(row["剩餘次數"]) == store.FREE_QUOTA - 3
    print("  PASS admin panel shows guest activity table")


def main() -> None:
    test_store_aggregates_guest_usage()
    test_admin_panel_lists_guests()
    print("GUEST ADMIN TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            for p in Path(_TMP).glob("*"):
                p.unlink()
            Path(_TMP).rmdir()
        except OSError:
            pass
