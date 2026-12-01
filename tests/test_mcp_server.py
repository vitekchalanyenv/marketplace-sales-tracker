"""M8: MCP server over the sales. Numbers must equal overview.py; read-only; clear errors.

Runs on the demo's made-up database; the server is reached through the SDK's in-process client,
so the input schemas and the protocol are tested too, not only the Python functions."""

import io
import sqlite3
from contextlib import redirect_stdout
from datetime import date

import anyio
import pytest
from mcp import Client

from sales_tracker import daily, demo, mcp_server, overview


@pytest.fixture(scope="module")
def config(tmp_path_factory):
    work = tmp_path_factory.mktemp("mcp-demo")
    with redirect_stdout(io.StringIO()):
        demo.run(work=work)
    return mcp_server.Config(work / "sales.db", work / "state.json", work / "katalog.yaml", demo=True)


def call(config, tool: str, arguments: dict | None = None):
    async def go():
        async with Client(mcp_server.build(config)) as client:
            return await client.call_tool(tool, arguments or {})

    return anyio.run(go)


def tools(config):
    async def go():
        async with Client(mcp_server.build(config)) as client:
            return (await client.list_tools()).tools

    return anyio.run(go)


def expected_rows(config):
    conn = sqlite3.connect(config.db_path)
    try:
        return overview.load(conn, daily.CzkConverter(demo.DemoRates()))
    finally:
        conn.close()


TODAY = daily._local(demo.NOW).date()


@pytest.mark.parametrize("period", ["this_month", "last_month", "this_year", "last_12_months", "all"])
def test_sales_summary_equals_overview(config, period):
    result = call(config, "sales_summary", {"period": period})
    assert not result.is_error
    data = result.structured_content
    resolved = mcp_server.resolve_period(period, TODAY)
    selected = overview.select(expected_rows(config), resolved)
    total = overview.total(selected)
    assert data["total"]["units"] == total.units
    assert {n["currency"]: n["cents"] for n in data["total"]["net"]} == total.by_currency
    assert data["total"]["czk_haler"] == total.czk_complete
    assert data["total"]["text"] == overview.money(total)
    assert [m["marketplace"] for m in data["by_marketplace"]] == [
        name for name, _ in overview.by_marketplace(selected)
    ]


def test_demo_has_sales_this_month_so_the_comparison_means_something(config):
    data = call(config, "sales_summary", {"period": "this_month"}).structured_content
    assert data["total"]["units"] > 0
    assert len(data["by_marketplace"]) > 1


def test_custom_period_and_marketplace_filter(config):
    args = {"period": "custom", "date_from": "2026-01-01", "date_to": "2026-01-31", "marketplaces": ["gumroad"]}
    data = call(config, "sales_summary", args).structured_content
    period = overview.Period("x", date(2026, 1, 1), date(2026, 1, 31))
    total = overview.total(overview.select(expected_rows(config), period, ["gumroad"]))
    assert data["total"]["units"] == total.units
    assert [m["marketplace"] for m in data["by_marketplace"]] in ([], ["gumroad"])


@pytest.mark.parametrize(("arguments", "message"), [
    ({"period": "all", "marketplaces": ["fabb"]}, "unknown marketplace 'fabb'"),
    ({"period": "custom", "date_from": "2026-02-01"}, "needs both date_from and date_to"),
    ({"period": "custom", "date_from": "2026-02-01", "date_to": "2026-01-01"}, "is after"),
    ({"period": "all", "date_from": "2026-01-01"}, "only used with period='custom'"),
    ({"period": "yesterday"}, "period"),
])
def test_invalid_input_is_a_clear_error(config, arguments, message):
    result = call(config, "sales_summary", arguments)
    assert result.is_error
    text = " ".join(block.text for block in result.content)
    assert message in text
    assert "Traceback" not in text


def test_tools_are_marked_read_only(config):
    listed = {tool.name: tool for tool in tools(config)}
    assert "sales_summary" in listed
    for tool in listed.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.description


def test_database_is_opened_read_only(config):
    conn = mcp_server.connect_read_only(config.db_path)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("UPDATE sales SET excluded = 1")
    finally:
        conn.close()


def test_cached_rates_never_fetch_and_report_missing(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    rates = mcp_server.CachedRates(conn)
    assert rates.rate(date(2026, 1, 5), "USD") is None  # no cache table at all
    conn.execute("CREATE TABLE fx_rates (day TEXT, currency TEXT, czk_per_unit TEXT)")
    conn.execute("INSERT INTO fx_rates VALUES ('2026-01-05', 'USD', '21.5')")
    assert str(rates.rate(date(2026, 1, 5), "USD")) == "21.5"
    assert rates.rate(date(2026, 1, 6), "USD") is None
    assert rates.rate(date(2026, 1, 6), "CZK") == 1


def test_stdio_demo_server_as_a_separate_process(tmp_path):
    """The real path a client uses: `mcp --demo` as a subprocess over stdio. Fails if anything
    prints to stdout (it would corrupt the protocol). Started from another folder on purpose."""
    import sys

    from mcp import StdioServerParameters

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "sales_tracker", "mcp", "--demo"], cwd=str(tmp_path)
    )

    async def go():
        async with Client(params, read_timeout_seconds=60) as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
            result = await client.call_tool("sales_summary", {"period": "this_month"})
            return names, result

    names, result = anyio.run(go)
    assert "sales_summary" in names
    assert not result.is_error
    assert result.structured_content["total"]["units"] > 0
    assert not any(tmp_path.iterdir())  # nothing written where it was started
