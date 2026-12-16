"""HKEX Hang Seng Index Options daily market report ingestion.

Source (final report, published after close):
    https://www.hkex.com.hk/eng/stat/dmstat/dayrpt/hsioYYMMDD.htm

The report is fixed-width plain text inside a <PRE> block.  Each contract row
carries 17 integers split across the after-hours session, the day session and
the combined totals.  Data is stored in a dedicated SQLite file so backtests
never contend with the billing database used by the live dashboard.
"""
from __future__ import annotations

import gzip
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = PROJECT_ROOT / "data" / "hsi_market.sqlite3"
DEFAULT_ARCHIVE = PROJECT_ROOT / "data" / "hkex_archive"
REPORT_URL = "https://www.hkex.com.hk/eng/stat/dmstat/dayrpt/hsio{day}.htm"

MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
_ROW_RE = re.compile(
    r"^([A-Z]{3}-\d{2})[ \t]+(\d+)[ \t]+([CP])[ \t]+([^\r\n]*)", re.M
)
_TOTAL_RE = re.compile(r"MARKET TOTAL\s+([+-]?\d+)\s+([+-]?\d+)\s+([+-]?\d+)")
_DATE_RE = re.compile(
    r"(\d{1,2})\s+([A-Z]{3})\s+(\d{4}),\s+[A-Z]+", re.M
)

# Column order follows the report header exactly.
NUMERIC_COLUMNS = (
    "ah_open", "ah_high", "ah_low", "ah_close", "ah_volume",
    "day_open", "day_high", "day_low", "oqp_close", "oqp_change",
    "iv", "day_volume", "c_high", "c_low", "volume", "oi", "oi_change",
)
CHAIN_COLUMNS = ("d", "expiry", "strike", "cp") + NUMERIC_COLUMNS

SCHEMA = """
CREATE TABLE IF NOT EXISTS option_chain_daily (
    d TEXT NOT NULL,
    expiry TEXT NOT NULL,
    strike INTEGER NOT NULL,
    cp TEXT NOT NULL,
    ah_open INTEGER, ah_high INTEGER, ah_low INTEGER, ah_close INTEGER,
    ah_volume INTEGER, day_open INTEGER, day_high INTEGER, day_low INTEGER,
    oqp_close INTEGER, oqp_change INTEGER, iv INTEGER, day_volume INTEGER,
    c_high INTEGER, c_low INTEGER, volume INTEGER, oi INTEGER, oi_change INTEGER,
    PRIMARY KEY (d, expiry, strike, cp)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_chain_series
    ON option_chain_daily (expiry, strike, cp, d);
CREATE TABLE IF NOT EXISTS trading_calendar (
    d TEXT PRIMARY KEY,
    is_trading INTEGER NOT NULL,
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ingest_log (
    d TEXT PRIMARY KEY,
    rows INTEGER NOT NULL,
    html_bytes INTEGER NOT NULL,
    market_volume INTEGER NOT NULL,
    market_oi INTEGER NOT NULL,
    parsed_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok'
);
"""


def db_path() -> Path:
    return Path(os.environ.get("HSI_MARKET_DB_PATH", str(DEFAULT_DB)))


def archive_dir() -> Path:
    return Path(os.environ.get("HSI_HKEX_ARCHIVE", str(DEFAULT_ARCHIVE)))


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    p = path or db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


@dataclass
class Report:
    day: str
    rows: List[tuple] = field(default_factory=list)
    trading_day: str = ""
    market_volume: int = 0
    market_oi: int = 0
    market_oi_change: int = 0
    html_bytes: int = 0
    warnings: List[str] = field(default_factory=list)

    @property
    def row_count(self) -> int:
        return len(self.rows)


class ReportParseError(ValueError):
    pass


def parse_report(html_text: str, day: str = "") -> Report:
    """Parse one report into ``(d, expiry, strike, cp, *17 ints)`` tuples.

    Raises ``ReportParseError`` on structural changes so a bad report is never
    silently written into the database.
    """
    if "HANG SENG INDEX OPTIONS DAILY MARKET REPORT" not in html_text.upper():
        raise ReportParseError("not a HSI options daily market report")

    rep = Report(day=day, html_bytes=len(html_text.encode("latin-1", "replace")))

    # The second date on the "Trading Day of the Exchange" header line is the
    # report date; the first is the previous trading day.
    header = html_text.split("\n")
    for idx, line in enumerate(header):
        if "Trading Day of the Exchange" in line and idx + 1 < len(header):
            dates = _DATE_RE.findall(header[idx + 1])
            if len(dates) >= 2:
                dd, mon, yy = dates[1]
                rep.trading_day = f"{int(yy):04d}{MONTHS[mon]:02d}{int(dd):02d}"
            break
    if day and rep.trading_day and rep.trading_day != day:
        raise ReportParseError(
            f"report date {rep.trading_day} does not match requested {day}"
        )

    for m in _ROW_RE.finditer(html_text):
        # Older reports use a bare "-" for "no quote / no change" (after-hours
        # prices, O.Q.P. change and OI change).  Treat those as 0; signed
        # numbers such as -1 or +93 must stay untouched.
        tail = re.sub(r"(?<!\S)-(?!\S)", "0", m.group(4).replace("|", " "))
        nums = [int(x) for x in re.findall(r"[+-]?\d+", tail)]
        if len(nums) != len(NUMERIC_COLUMNS):
            raise ReportParseError(
                f"expected {len(NUMERIC_COLUMNS)} fields, got {len(nums)}: {m.group(0)[:80]}"
            )
        rep.rows.append((day or rep.trading_day, m.group(1), int(m.group(2)), m.group(3)) + tuple(nums))

    if rep.row_count < 1000:
        raise ReportParseError(f"only {rep.row_count} contract rows (report truncated?)")

    total = _TOTAL_RE.search(html_text)
    if not total:
        raise ReportParseError("MARKET TOTAL line missing")
    rep.market_volume, rep.market_oi, rep.market_oi_change = (int(x) for x in total.groups())

    sum_volume = sum(r[4 + 14] for r in rep.rows)
    sum_oi = sum(r[4 + 15] for r in rep.rows)
    sum_oi_change = sum(r[4 + 16] for r in rep.rows)
    if (sum_volume, sum_oi, sum_oi_change) != (
        rep.market_volume, rep.market_oi, rep.market_oi_change
    ):
        raise ReportParseError(
            f"row sums {(sum_volume, sum_oi, sum_oi_change)} != MARKET TOTAL "
            f"{(rep.market_volume, rep.market_oi, rep.market_oi_change)}"
        )
    return rep


def store_report(rep: Report, conn: Optional[sqlite3.Connection] = None) -> int:
    """Idempotently upsert one day; returns the number of rows written."""
    own = conn is None
    c = conn or connect()
    try:
        placeholders = ",".join("?" for _ in CHAIN_COLUMNS)
        c.executemany(
            f"INSERT OR REPLACE INTO option_chain_daily ({','.join(CHAIN_COLUMNS)}) "
            f"VALUES ({placeholders})",
            rep.rows,
        )
        c.execute(
            "INSERT OR REPLACE INTO trading_calendar (d, is_trading, note) VALUES (?, 1, '')",
            (rep.day,),
        )
        c.execute(
            "INSERT OR REPLACE INTO ingest_log "
            "(d, rows, html_bytes, market_volume, market_oi, parsed_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'ok')",
            (
                rep.day, rep.row_count, rep.html_bytes, rep.market_volume, rep.market_oi,
                datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds"),
            ),
        )
        c.commit()
        return rep.row_count
    finally:
        if own:
            c.close()


def mark_non_trading(day: str, note: str = "no report", conn: Optional[sqlite3.Connection] = None) -> None:
    own = conn is None
    c = conn or connect()
    try:
        c.execute(
            "INSERT OR REPLACE INTO trading_calendar (d, is_trading, note) VALUES (?, 0, ?)",
            (day, note),
        )
        c.commit()
    finally:
        if own:
            c.close()


def arch_path(day: str) -> Path:
    return archive_dir() / day[:6] / f"hsio{day}.htm.gz"


def save_archive(day: str, html_bytes: bytes) -> Path:
    p = arch_path(day)
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wb") as fh:
        fh.write(html_bytes)
    return p


def fetch_report(day: str, timeout: float = 20.0, retries: int = 3) -> Optional[bytes]:
    """Return raw HTML for ``day`` (YYYYMMDD), or None for a non-trading day."""
    import urllib.request

    url = REPORT_URL.format(day=day[2:])
    last: Optional[Exception] = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 (compatible; HSI dashboard research)"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
            if b"HANG SENG INDEX OPTIONS DAILY MARKET REPORT" not in body[:2000]:
                return None
            return body
        except Exception as exc:  # noqa: BLE001 - network / HTTP errors
            code = getattr(exc, "code", None)
            if code == 404:
                return None
            last = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"fetch {day} failed: {last}")


def ingest_day(day: str, raw: Optional[bytes] = None, do_archive: bool = True) -> str:
    """Fetch (if needed), parse, validate and store one day. Returns a status."""
    body = raw if raw is not None else fetch_report(day)
    if body is None:
        mark_non_trading(day)
        return "non-trading"
    if do_archive:
        save_archive(day, body)
    rep = parse_report(body.decode("latin-1"), day)
    store_report(rep)
    return f"ok {rep.row_count} rows"


def coverage(conn: Optional[sqlite3.Connection] = None) -> dict:
    """Summary used by the simulator tab and by ingestion checks."""
    own = conn is None
    c = conn or connect()
    try:
        row = c.execute(
            "SELECT MIN(d) first_day, MAX(d) last_day, COUNT(DISTINCT d) days, "
            "COUNT(*) rows FROM option_chain_daily"
        ).fetchone()
        ingested = c.execute("SELECT COUNT(*) n FROM ingest_log WHERE status='ok'").fetchone()["n"]
        return {
            "first_day": row["first_day"], "last_day": row["last_day"],
            "days": row["days"], "rows": row["rows"], "ingested": ingested,
        }
    finally:
        if own:
            c.close()


def coverage_readonly() -> dict:
    """UI-friendly coverage lookup that never creates or writes the database."""
    empty = {"first_day": None, "last_day": None, "days": 0, "rows": 0, "ingested": 0}
    p = db_path()
    if not p.exists():
        return empty
    try:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            return coverage(conn)
        finally:
            conn.close()
    except sqlite3.Error:
        return empty


def iter_chain(conn: sqlite3.Connection, start: str, end: str) -> Iterable[sqlite3.Row]:
    """Stream rows day by day so backtests never load the whole table."""
    cur = conn.execute(
        "SELECT * FROM option_chain_daily WHERE d >= ? AND d <= ? ORDER BY d, expiry, strike, cp",
        (start, end),
    )
    for row in cur:
        yield row
