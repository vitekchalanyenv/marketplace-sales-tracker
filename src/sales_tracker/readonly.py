"""Read-only access to the sales for the interfaces other programs use: the MCP server (M8) and the
REST API (M9). Both give exactly the dashboard's numbers, because both go through overview.py here.

The database is opened read-only (SQLite mode=ro), CZK comes from the rate cache only (no network
during a request) and the `raw` column, which holds buyer data, is never read.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from sales_tracker import daily, fx, overview

MARKETPLACES = ("gumroad", "fab", "cgtrader", "cosmos")
PERIODS = ("this_month", "last_month", "this_year", "last_12_months", "all", "custom")


class InvalidInput(ValueError):
    """A request the caller can fix; the message says how."""


class DatabaseMissing(RuntimeError):
    pass


@dataclass(frozen=True)
class DataConfig:
    db_path: Path
    state_path: Path
    catalog_path: Path
    demo: bool = False
    fab_dir: Path | None = None  # hand-uploaded reports, for "data until …" (spec M5c)
    cgtrader_dir: Path | None = None


class CachedRates:
    """ČNB rates from the fx_rates cache only (filled by the daily run and the dashboard). Never goes to
    the network and never writes: a missing rate stays missing and the CZK sum says it is incomplete."""

    error = None

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def rate(self, day: date, currency: str) -> Decimal | None:
        if currency == fx.HOME:
            return Decimal(1)
        try:
            row = self.conn.execute(
                "SELECT czk_per_unit FROM fx_rates WHERE day = ? AND currency = ?", (day.isoformat(), currency)
            ).fetchone()
        except sqlite3.OperationalError:  # no cache table yet
            return None
        return None if row is None else Decimal(row[0])


def connect(path: Path) -> sqlite3.Connection:
    if not Path(path).exists():
        raise DatabaseMissing(f"database not found: {path}")
    return sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)


def now(config: DataConfig) -> datetime:
    if config.demo:
        from sales_tracker import demo

        return demo.NOW
    return datetime.now(UTC)


def today(config: DataConfig) -> date:
    return daily.local_time(now(config)).date()


def rates(config: DataConfig, conn: sqlite3.Connection):
    if config.demo:
        from sales_tracker import demo

        return demo.DemoRates()
    return CachedRates(conn)


def load(config: DataConfig) -> tuple[list[overview.Row], date]:
    """Every counted sale (no excluded ones), oldest first, with CZK; and today's local date."""
    conn = connect(config.db_path)
    try:
        rows = overview.load(conn, daily.CzkConverter(rates(config, conn)))
    finally:
        conn.close()
    return rows, today(config)


def resolve_period(
    name: str | None, today: date, first: date | None = None, last: date | None = None,
    names: tuple[str, str] = ("date_from", "date_to"),
) -> overview.Period:
    """A named period (this_month …) or a custom range. `names` are the caller's parameter names, so
    the message points at what the caller actually sent."""
    this_month, last_month, this_year, last_12, everything = overview.filter_periods(today)
    named = {
        "this_month": this_month, "last_month": last_month, "this_year": this_year,
        "last_12_months": last_12, "all": everything,
    }
    if name not in PERIODS:
        raise InvalidInput(f"unknown period {name!r}, expected one of: {', '.join(PERIODS)}")
    if name != "custom":
        if first or last:
            raise InvalidInput(f"{names[0]}/{names[1]} are only used with period='custom'")
        return named[name]
    if first is None or last is None:
        raise InvalidInput(f"period='custom' needs both {names[0]} and {names[1]} (YYYY-MM-DD)")
    if first > last:
        raise InvalidInput(f"{names[0]} {first} is after {names[1]} {last}")
    return overview.Period(f"{first}–{last}", first, last)


def check_marketplaces(marketplaces: list[str] | None) -> list[str] | None:
    if not marketplaces:
        return None
    unknown = [m for m in marketplaces if m not in MARKETPLACES]
    if unknown:
        raise InvalidInput(f"unknown marketplace {unknown[0]!r}, expected one of: {', '.join(MARKETPLACES)}")
    return list(dict.fromkeys(marketplaces))


@dataclass(frozen=True)
class Source:
    marketplace: str
    automatic: bool
    last_sale: date | None  # local date
    last_update: datetime | None
    stale: bool
    note: str | None  # the morning e-mail's line for hand-uploaded reports


def sources(config: DataConfig) -> tuple[list[Source], date]:
    """Per marketplace, by the same rules as the morning e-mail (overview.sources + manual reports)."""
    moment = now(config)
    day = daily.local_time(moment).date()
    try:
        state = json.loads(config.state_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        state = {}
    conn = connect(config.db_path)
    try:
        statuses = overview.sources(conn, state, moment)
        notes = {}
        if config.fab_dir is not None and config.cgtrader_dir is not None:
            from sales_tracker import manual

            notes = {m.key: m for m in manual.statuses(conn, day, config.fab_dir, config.cgtrader_dir)}
    finally:
        conn.close()
    return [
        Source(
            marketplace=s.marketplace, automatic=s.automatic,
            last_sale=daily.local_time(s.last_sale).date() if s.last_sale else None,
            last_update=s.last_update,
            stale=s.stale or (s.marketplace in notes and notes[s.marketplace].warning),
            note=notes[s.marketplace].text if s.marketplace in notes else None,
        )
        for s in statuses
    ], day
