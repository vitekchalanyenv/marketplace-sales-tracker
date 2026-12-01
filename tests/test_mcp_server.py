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

from sales_tracker import catalog, daily, demo, mcp_server, overview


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


TODAY = daily.local_time(demo.NOW).date()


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


def names(config):
    return catalog.product_names(config.catalog_path)


def test_product_breakdown_equals_overview(config):
    data = call(config, "product_breakdown", {"period": "this_year"}).structured_content
    resolved = mcp_server.resolve_period("this_year", TODAY)
    lines = overview.products(overview.select(expected_rows(config), resolved), names(config))
    assert [p["product"] for p in data["products"]] == [line.name for line in lines]
    for got, line in zip(data["products"], lines, strict=True):
        assert got["money"]["units"] == line.total.units
        assert got["money"]["czk_haler"] == line.total.czk_complete
        assert got["units_by_marketplace"] == line.units_by_marketplace
    assert any(len(p["units_by_marketplace"]) > 1 for p in data["products"])  # matching across platforms


def test_monthly_trend_equals_overview(config):
    data = call(config, "monthly_trend", {"months": 3}).structured_content
    first = overview.month_start(TODAY, 2)
    bars = overview.monthly(overview.select(expected_rows(config), overview.Period("", first, TODAY)))
    assert [(m["month"], m["marketplace"], m["czk_haler"]) for m in data["months"]] == [
        (b.month, b.marketplace, b.czk) for b in bars
    ]
    assert all(m["month"] >= f"{first:%Y-%m}" for m in data["months"])


def test_list_sales_newest_first_with_limit_and_product_filter(config):
    data = call(config, "list_sales", {"period": "all", "limit": 5}).structured_content
    rows = expected_rows(config)
    assert data["count_in_period"] == len(rows)
    assert len(data["sales"]) == 5
    assert [s["when"] for s in data["sales"]] == [overview.when(r) for r in overview.recent(rows, 5)]

    product = data["sales"][0]["product"]
    filtered = call(config, "list_sales", {"period": "all", "product": product.upper()[:6]}).structured_content
    assert filtered["count_in_period"] >= 1
    assert all(product.upper()[:6].casefold() in s["product"].casefold() for s in filtered["sales"])


@pytest.mark.parametrize("limit", [0, 101, 500])
def test_list_sales_limit_is_enforced(config, limit):
    result = call(config, "list_sales", {"period": "all", "limit": limit})
    assert result.is_error


@pytest.mark.parametrize("months", [0, 37])
def test_monthly_trend_months_are_enforced(config, months):
    assert call(config, "monthly_trend", {"months": months}).is_error


def test_source_status_has_every_marketplace(config):
    data = call(config, "source_status").structured_content
    assert [s["marketplace"] for s in data["sources"]] == list(daily.MARKETPLACE_NAMES)
    automatic = {s["marketplace"] for s in data["sources"] if s["automatic"]}
    assert automatic == set(daily.WATCHED)


def test_no_buyer_data_in_any_output(config):
    """The demo's Gumroad sales carry made-up buyer e-mails in `raw`; none may come out."""
    outputs = [
        call(config, "sales_summary", {"period": "all"}),
        call(config, "product_breakdown", {"period": "all"}),
        call(config, "monthly_trend", {"months": 36}),
        call(config, "list_sales", {"period": "all", "limit": 100}),
        call(config, "source_status"),
    ]
    conn = sqlite3.connect(config.db_path)
    raw = " ".join(r for (r,) in conn.execute("SELECT raw FROM sales WHERE raw IS NOT NULL"))
    conn.close()
    assert "@" in raw  # the test would mean nothing otherwise
    for result in outputs:
        assert not result.is_error
        text = " ".join(block.text for block in result.content) + str(result.structured_content)
        assert "@" not in text
        for word in ("email", "purchaser", "license_key", "ip_country"):
            assert word not in text


def test_weekly_review_prompt_points_at_last_week(config):
    async def go():
        async with Client(mcp_server.build(config)) as client:
            listed = [p.name for p in (await client.list_prompts()).prompts]
            return listed, await client.get_prompt("weekly_review")

    listed, prompt = anyio.run(go)
    assert listed == ["weekly_review"]
    text = prompt.messages[0].content.text
    assert "date_from='2026-01-19'" in text and "date_to='2026-01-25'" in text  # demo today: Mon 26. 1.
    assert "sales_summary" in text and "source_status" in text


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


def test_each_call_logs_tool_and_duration_without_numbers(config):
    stream = io.StringIO()
    handler = mcp_server.configure_logging(stream)
    try:
        call(config, "list_sales", {"period": "all", "limit": 3})
    finally:
        mcp_server.log.removeHandler(handler)
    line = stream.getvalue().strip()
    assert "list_sales" in line and line.endswith(" ms")
    assert "USD" not in line and "Kč" not in line


def test_period_parameters_are_the_same_in_every_tool(config):
    listed = {tool.name: tool.input_schema["properties"] for tool in tools(config)}
    with_period = [props for props in listed.values() if "period" in props]
    assert len(with_period) == 3
    for name in ("period", "date_from", "date_to", "marketplaces"):
        assert len({str(props[name]) for props in with_period}) == 1
