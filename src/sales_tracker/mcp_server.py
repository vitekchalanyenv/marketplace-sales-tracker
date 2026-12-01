"""Local MCP server over the sales (spec M8): read-only, stdio, same numbers as the dashboard.

Every number comes from overview.py, so an agent gets exactly what the dashboard and the morning
e-mail show. The database is opened read-only (SQLite mode=ro), CZK comes from the rate cache only
(no network during a call), and the `raw` column (buyer data) is never read.

stdio: stdout belongs to the protocol. Nothing here may print; the SDK logs to stderr.
"""

import io
import json
import logging
import sqlite3
import sys
import tempfile
import time
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from sales_tracker import catalog, daily, fx, overview, weekly

log = logging.getLogger("sales_tracker.mcp")


def configure_logging(stream=None) -> logging.Handler:
    """One line per tool call (name and duration, never amounts or names) to stderr. Our own handler:
    the SDK's log level stays at WARNING so its request chatter does not flood the client's log."""
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s"))
    log.handlers[:] = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False
    return handler

MARKETPLACES = ("gumroad", "fab", "cgtrader", "cosmos")
PeriodName = Literal["this_month", "last_month", "this_year", "last_12_months", "all", "custom"]
# The same period and marketplace parameters in every tool that takes them: one definition, so their
# descriptions (what the agent reads to fill them in) cannot drift apart.
PeriodParam = Annotated[PeriodName, Field(description="Which period; 'custom' needs date_from and date_to.")]
DateFromParam = Annotated[date | None, Field(description="First day (local time), only for 'custom'.")]
DateToParam = Annotated[date | None, Field(description="Last day (local time), only for 'custom'.")]
MarketplacesParam = Annotated[
    list[str] | None, Field(description=f"Only these marketplaces: {', '.join(MARKETPLACES)}.")
]
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
INSTRUCTIONS = (
    "Read-only access to Vítek's sales of 3D assets on Gumroad, Fab, CGTrader and Cosmos. "
    "Net income is after marketplace fees. Amounts in different currencies are never added up; "
    "czk is the sum converted at the Czech National Bank rate of each sale's day. "
    "Never compute totals yourself: call a tool for the period you need."
)


@dataclass(frozen=True)
class Config:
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


def connect_read_only(path: Path) -> sqlite3.Connection:
    if not Path(path).exists():
        raise ToolError(f"database not found: {path}")
    return sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)


# --- data --------------------------------------------------------------------------------------

def _now(config: Config) -> datetime:
    if config.demo:
        from sales_tracker import demo

        return demo.NOW
    return datetime.now(UTC)


def _load(config: Config) -> tuple[list[overview.Row], date]:
    now = _now(config)
    today = daily.local_time(now).date()
    conn = connect_read_only(config.db_path)
    try:
        if config.demo:
            from sales_tracker import demo

            rates = demo.DemoRates()
        else:
            rates = CachedRates(conn)
        rows = overview.load(conn, daily.CzkConverter(rates))
    finally:
        conn.close()
    return rows, today


def resolve_period(
    name: str, today: date, date_from: date | None = None, date_to: date | None = None
) -> overview.Period:
    this_month, last_month, this_year, last_12, everything = overview.filter_periods(today)
    named = {
        "this_month": this_month, "last_month": last_month, "this_year": this_year,
        "last_12_months": last_12, "all": everything,
    }
    if name != "custom":
        if date_from or date_to:
            raise ToolError("date_from/date_to are only used with period='custom'")
        return named[name]
    if date_from is None or date_to is None:
        raise ToolError("period='custom' needs both date_from and date_to (YYYY-MM-DD)")
    if date_from > date_to:
        raise ToolError(f"date_from {date_from} is after date_to {date_to}")
    return overview.Period(f"{date_from}–{date_to}", date_from, date_to)


def check_marketplaces(marketplaces: list[str] | None) -> list[str] | None:
    if marketplaces is None:
        return None
    unknown = [m for m in marketplaces if m not in MARKETPLACES]
    if unknown:
        raise ToolError(f"unknown marketplace {unknown[0]!r}, expected one of: {', '.join(MARKETPLACES)}")
    return list(dict.fromkeys(marketplaces))


# --- output (structured, with a schema the agent sees) --------------------------------------------

class Amount(BaseModel):
    currency: str
    cents: int = Field(description="Integer cents (haléře for CZK).")
    text: str = Field(description="Formatted for people, e.g. '45,90 USD'.")


class Money(BaseModel):
    units: int = Field(description="Units sold minus refunded units.")
    net: list[Amount] = Field(description="Net income per original currency; never add these up.")
    czk_haler: int | None = Field(description="Sum in CZK haléře at ČNB rates; null when a rate is missing.")
    czk_complete: bool
    czk_text: str
    text: str = Field(description="The whole amount formatted like the dashboard.")


class MarketplaceMoney(Money):
    marketplace: str


class PeriodOut(BaseModel):
    first_day: date | None = Field(description="Inclusive, local time; null = from the first sale.")
    last_day: date | None = Field(description="Inclusive, local time; null = until today.")


class SalesSummary(BaseModel):
    period: PeriodOut
    today: date
    total: Money
    by_marketplace: list[MarketplaceMoney] = Field(description="Highest CZK income first.")


def _money(total: overview.Total) -> dict:
    return {
        "units": total.units,
        "net": [
            Amount(currency=currency, cents=cents, text=daily.format_money(cents, currency))
            for currency, cents in sorted(total.by_currency.items())
        ],
        "czk_haler": total.czk_complete,
        "czk_complete": not total.czk_missing,
        "czk_text": overview.czk_text(total) if total.by_currency else "0,00 Kč",
        "text": overview.money(total),
    }


def _period(period: overview.Period) -> PeriodOut:
    return PeriodOut(first_day=period.start, last_day=period.end)


class ProductOut(BaseModel):
    product: str = Field(description="Catalog name; unmatched sales start with 'nespárováno:'.")
    matched: bool = Field(description="Matched to a catalog product (the same product across marketplaces).")
    units_by_marketplace: dict[str, int]
    money: Money


class ProductBreakdown(BaseModel):
    period: PeriodOut
    today: date
    products: list[ProductOut] = Field(description="Matched products first, then by CZK income.")


class MonthOut(BaseModel):
    month: str = Field(description="YYYY-MM, local time.")
    marketplace: str
    czk_haler: int = Field(description="CZK haléře of the sales that have a rate.")
    czk_complete: bool


class MonthlyTrend(BaseModel):
    today: date
    months: list[MonthOut] = Field(description="Oldest first; months without sales are there with 0.")


class SaleOut(BaseModel):
    when: str = Field(description="Local date, with the time where the marketplace gives it.")
    marketplace: str
    product: str
    units: int = Field(description="Negative for a refund.")
    net: Amount
    czk_haler: int | None


class SalesList(BaseModel):
    period: PeriodOut
    today: date
    count_in_period: int = Field(description="How many sales match; the list is cut at 'limit'.")
    sales: list[SaleOut] = Field(description="Newest first.")


class SourceOut(BaseModel):
    marketplace: str
    automatic: bool = Field(description="Downloaded by the daily agent; otherwise reports are uploaded by hand.")
    last_sale: date | None = Field(description="Newest sale in the database, local date.")
    last_update: datetime | None = Field(description="Last successful download, or last new record for manual ones.")
    stale: bool = Field(description="Needs attention, by the same rules as the morning e-mail.")
    note: str | None = Field(description="The morning e-mail's status line for hand-uploaded reports.")


class SourceStatusOut(BaseModel):
    today: date
    sources: list[SourceOut]


# --- server ------------------------------------------------------------------------------------

def build(config: Config) -> MCPServer:
    server = MCPServer("sales-tracker", instructions=INSTRUCTIONS, log_level="WARNING")

    def timed(name: str):
        started = time.monotonic()
        return lambda: log.info("%s %.0f ms", name, (time.monotonic() - started) * 1000)

    @server.tool(annotations=READ_ONLY)
    def sales_summary(
        period: PeriodParam,
        date_from: DateFromParam = None,
        date_to: DateToParam = None,
        marketplaces: MarketplacesParam = None,
    ) -> SalesSummary:
        """Units sold and net income for a period: in total and per marketplace (highest income first).
        Net is per original currency (never added across currencies), plus the CZK sum at ČNB rates."""
        done = timed("sales_summary")
        chosen = check_marketplaces(marketplaces)
        rows, today = _load(config)
        resolved = resolve_period(period, today, date_from, date_to)
        selected = overview.select(rows, resolved, chosen)
        result = SalesSummary(
            period=_period(resolved),
            today=today,
            total=Money(**_money(overview.total(selected))),
            by_marketplace=[
                MarketplaceMoney(marketplace=name, **_money(value))
                for name, value in overview.by_marketplace(selected)
            ],
        )
        done()
        return result

    @server.tool(annotations=READ_ONLY)
    def product_breakdown(
        period: PeriodParam,
        date_from: DateFromParam = None,
        date_to: DateToParam = None,
        marketplaces: MarketplacesParam = None,
    ) -> ProductBreakdown:
        """Per catalog product across all marketplaces: units on each marketplace and net income.
        Use it for 'which product sells best' or 'which product sells on the most platforms'."""
        done = timed("product_breakdown")
        chosen = check_marketplaces(marketplaces)
        rows, today = _load(config)
        resolved = resolve_period(period, today, date_from, date_to)
        lines = overview.products(overview.select(rows, resolved, chosen), catalog.product_names(config.catalog_path))
        result = ProductBreakdown(
            period=_period(resolved), today=today,
            products=[
                ProductOut(
                    product=line.name, matched=line.matched,
                    units_by_marketplace=dict(sorted(line.units_by_marketplace.items())),
                    money=Money(**_money(line.total)),
                )
                for line in lines
            ],
        )
        done()
        return result

    @server.tool(annotations=READ_ONLY)
    def monthly_trend(
        months: Annotated[int, Field(ge=1, le=36, description="How many months back, this month included.")] = 12,
    ) -> MonthlyTrend:
        """Net income in CZK per month and marketplace (the dashboard's chart), oldest month first."""
        done = timed("monthly_trend")
        rows, today = _load(config)
        first = overview.month_start(today, months - 1)
        bars = overview.monthly(overview.select(rows, overview.Period("", first, today)))
        result = MonthlyTrend(
            today=today,
            months=[
                MonthOut(month=bar.month, marketplace=bar.marketplace, czk_haler=bar.czk,
                         czk_complete=not bar.incomplete)
                for bar in bars
            ],
        )
        done()
        return result

    @server.tool(annotations=READ_ONLY)
    def list_sales(
        period: PeriodParam,
        date_from: DateFromParam = None,
        date_to: DateToParam = None,
        marketplaces: MarketplacesParam = None,
        product: Annotated[
            str | None, Field(description="Only sales whose product name contains this text (case-insensitive).")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=100, description="At most this many, newest first.")] = 20,
    ) -> SalesList:
        """Individual sales, newest first: date, marketplace, product, units, net amount and CZK.
        No buyer data."""
        done = timed("list_sales")
        chosen = check_marketplaces(marketplaces)
        rows, today = _load(config)
        resolved = resolve_period(period, today, date_from, date_to)
        names = catalog.product_names(config.catalog_path)

        def name(row: overview.Row) -> str:
            return names(row.product_key) if row.product_key else (row.title or "(bez názvu)")

        selected = overview.select(rows, resolved, chosen)
        if product:
            needle = product.casefold()
            selected = [row for row in selected if needle in name(row).casefold()]
        result = SalesList(
            period=_period(resolved), today=today, count_in_period=len(selected),
            sales=[
                SaleOut(
                    when=overview.when(row), marketplace=row.marketplace, product=name(row),
                    units=row.quantity,
                    net=Amount(currency=row.currency, cents=row.net_cents,
                               text=daily.format_money(row.net_cents, row.currency)),
                    czk_haler=row.czk,
                )
                for row in overview.recent(selected, limit)
            ],
        )
        done()
        return result

    @server.tool(annotations=READ_ONLY)
    def source_status() -> SourceStatusOut:
        """Per marketplace: newest sale, last update and whether it is stale (same rules as the morning
        e-mail). Fab and CGTrader reports are uploaded by hand, so their data may end earlier."""
        done = timed("source_status")
        now = _now(config)
        today = daily.local_time(now).date()
        try:
            state = json.loads(config.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            state = {}
        conn = connect_read_only(config.db_path)
        try:
            statuses = overview.sources(conn, state, now)
            notes = {}
            if config.fab_dir is not None and config.cgtrader_dir is not None:
                from sales_tracker import manual

                notes = {m.key: m for m in manual.statuses(conn, today, config.fab_dir, config.cgtrader_dir)}
        finally:
            conn.close()
        result = SourceStatusOut(
            today=today,
            sources=[
                SourceOut(
                    marketplace=s.marketplace, automatic=s.automatic,
                    last_sale=daily.local_time(s.last_sale).date() if s.last_sale else None,
                    last_update=s.last_update,
                    stale=s.stale or (s.marketplace in notes and notes[s.marketplace].warning),
                    note=notes[s.marketplace].text if s.marketplace in notes else None,
                )
                for s in statuses
            ],
        )
        done()
        return result

    @server.prompt(title="Weekly review")
    def weekly_review() -> str:
        """Review last week's sales in three sentences, using the tools for every number."""
        first, last = weekly.last_week(daily.local_time(_now(config)).date())
        return (
            f"Call sales_summary with period='custom', date_from='{first}', date_to='{last}' (last week, "
            "Monday to Sunday), then source_status. Write three sentences in Czech about last week: income "
            "and units, which marketplace and product mattered, and whether any source needs attention. "
            "Use only numbers that the tools returned, formatted as they gave them (the 'text' fields); "
            "do not add currencies together and do not guess causes."
        )

    return server


# --- running -----------------------------------------------------------------------------------

def run(config: Config) -> None:
    configure_logging()
    build(config).run("stdio")


def run_demo() -> None:
    """The demo's made-up database in a temp folder; data/private/ is never touched."""
    from sales_tracker import demo

    with tempfile.TemporaryDirectory(prefix="sales-tracker-mcp-demo-") as folder:
        work = Path(folder)
        with redirect_stdout(io.StringIO()):  # stdout is the protocol
            demo.run(work=work)
        run(Config(work / "sales.db", work / "state.json", work / "katalog.yaml", demo=True))
