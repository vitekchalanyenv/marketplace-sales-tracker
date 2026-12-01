"""M9: REST API. Numbers equal overview.py; conventions (time offset, integer money, problem+json, ETag);
the one write (exclusion) with If-Match; privacy; the OpenAPI contract in docs/api/. Demo data only."""

import io
import json
import shutil
import sqlite3
from contextlib import redirect_stdout
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sales_tracker import api, daily, db, demo, overview, readonly
from sales_tracker.models import Sale, Status

AUTH = {"Authorization": "Bearer demo"}
TODAY = daily.local_time(demo.NOW).date()
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def demo_dir(tmp_path_factory):
    work = tmp_path_factory.mktemp("api-demo")
    with redirect_stdout(io.StringIO()):
        demo.run(work=work)
    return work


def make_client(work: Path) -> TestClient:
    data = readonly.DataConfig(work / "sales.db", work / "state.json", work / "katalog.yaml", demo=True)
    return TestClient(api.create_app(api.ApiConfig(data, "demo")))


@pytest.fixture(scope="module")
def client(demo_dir):
    return make_client(demo_dir)


@pytest.fixture
def writable(demo_dir, tmp_path):
    """A private copy of the demo for tests that write."""
    for name in ("sales.db", "state.json", "katalog.yaml"):
        shutil.copy(demo_dir / name, tmp_path / name)
    return make_client(tmp_path)


def expected(demo_dir):
    conn = sqlite3.connect(demo_dir / "sales.db")
    try:
        return overview.load(conn, daily.CzkConverter(demo.DemoRates()))
    finally:
        conn.close()


def get(client, url, **params):
    response = client.get(url, params=params, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


# --- numbers ---------------------------------------------------------------------------------

@pytest.mark.parametrize("period", ["this_month", "last_month", "this_year", "last_12_months", "all"])
def test_summary_equals_overview(client, demo_dir, period):
    data = get(client, "/v1/summary", period=period)
    selected = overview.select(expected(demo_dir), readonly.resolve_period(period, TODAY))
    total = overview.total(selected)
    assert data["total"]["units"] == total.units
    assert {m["currency"]: m["amount_minor"] for m in data["total"]["net"]} == total.by_currency
    assert data["total"]["czk"] == {"amount_minor": total.czk_complete, "currency": "CZK"}
    assert [m["marketplace"] for m in data["by_marketplace"]] == [n for n, _ in overview.by_marketplace(selected)]


def test_summary_from_to_and_marketplace_filter(client, demo_dir):
    data = get(client, "/v1/summary", **{"from": "2026-01-01", "to": "2026-01-31", "marketplace": ["cosmos", "fab"]})
    period = overview.Period("", date(2026, 1, 1), date(2026, 1, 31))
    total = overview.total(overview.select(expected(demo_dir), period, ["cosmos", "fab"]))
    assert data["period"] == {"first_day": "2026-01-01", "last_day": "2026-01-31"}
    assert data["total"]["units"] == total.units > 0


def test_products_equal_overview_and_cross_platform(client, demo_dir):
    data = get(client, "/v1/products", period="all")
    from sales_tracker.catalog import product_names

    lines = overview.products(expected(demo_dir), product_names(demo_dir / "katalog.yaml"))
    assert [p["product"] for p in data["items"]] == [line.name for line in lines]
    assert [p["totals"]["units"] for p in data["items"]] == [line.total.units for line in lines]
    assert any(len(p["units_by_marketplace"]) == 4 for p in data["items"])
    assert all((p["product_key"] is None) == p["product"].startswith("nespárováno") for p in data["items"])


def test_months_equal_overview(client, demo_dir):
    data = get(client, "/v1/months", months=2)
    first = overview.month_start(TODAY, 1)
    bars = overview.monthly(overview.select(expected(demo_dir), overview.Period("", first, TODAY)))
    assert [(m["month"], m["marketplace"], m["czk"]["amount_minor"]) for m in data["items"]] == [
        (b.month, b.marketplace, b.czk) for b in bars
    ]


def test_sources(client):
    data = get(client, "/v1/sources")
    assert [s["marketplace"] for s in data["items"]] == list(daily.MARKETPLACE_NAMES)


# --- sales, time and money -------------------------------------------------------------------

def test_sales_are_the_counted_ones_newest_first_with_paging(client, demo_dir):
    rows = expected(demo_dir)
    first = get(client, "/v1/sales", limit=5)
    assert first["total"] == len(rows)
    newest = sorted(rows, key=lambda r: (r.sold_at, r.marketplace, r.external_id), reverse=True)
    assert [s["external_id"] for s in first["items"]] == [r.external_id for r in newest[:5]]
    second = get(client, "/v1/sales", limit=5, offset=5)
    assert [s["external_id"] for s in second["items"]] == [r.external_id for r in newest[5:10]]
    oldest = get(client, "/v1/sales", limit=1, sort="sold_at")
    assert oldest["items"][0]["external_id"] == min(rows, key=lambda r: (r.sold_at, r.marketplace, r.external_id)).external_id


def test_sales_filters(client):
    fab = get(client, "/v1/sales", marketplace="fab", limit=100)
    assert fab["total"] > 0 and {s["marketplace"] for s in fab["items"]} == {"fab"}
    january = get(client, "/v1/sales", **{"from": "2026-01-20", "to": "2026-01-26", "limit": 100})
    assert all("2026-01-20" <= s["local_date"] <= "2026-01-26" for s in january["items"])
    name = fab["items"][0]["product"]
    by_product = get(client, "/v1/sales", product=name[:5].lower(), limit=100)
    assert by_product["total"] > 0 and all(name[:5].lower() in s["product"].lower() for s in by_product["items"])


def test_time_has_an_offset_and_day_only_marketplaces_have_no_time(client):
    items = get(client, "/v1/sales", limit=100)["items"]
    timed = [s for s in items if s["marketplace"] in ("gumroad", "cosmos")]
    day_only = [s for s in items if s["marketplace"] in ("fab", "cgtrader")]
    assert timed and day_only
    assert all(s["sold_at"].endswith("Z") for s in timed)
    assert all(s["sold_at"] is None and s["local_date"] for s in day_only)


def test_money_is_never_a_float(client):
    schema = client.get("/v1/openapi.json").json()["components"]["schemas"]
    assert schema["Money"]["properties"]["amount_minor"]["type"] == "integer"
    body = client.get("/v1/sales", params={"limit": 100}, headers=AUTH).text
    assert not any(isinstance(v, float) for v in _values(json.loads(body)))


def _values(node):
    if isinstance(node, dict):
        for value in node.values():
            yield from _values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _values(value)
    else:
        yield node


def test_sale_in_the_dst_change_hour_is_unambiguous(tmp_path):
    """25. 10. 2026 02:30 happens twice in Prague (CEST, then CET); in UTC they are an hour apart."""
    conn = db.connect(tmp_path / "sales.db")
    db.upsert_sales(conn, [
        Sale(marketplace="cosmos", external_id=ext, product_title="Vymyšlený", product_ref=None,
             sold_at=at, gross_cents=1000, net_cents=900, currency="USD", status=Status.SOLD, raw={})
        for ext, at in (("first", datetime(2026, 10, 25, 0, 30, tzinfo=UTC)),
                        ("second", datetime(2026, 10, 25, 1, 30, tzinfo=UTC)))
    ])
    conn.close()
    client = make_client(tmp_path)
    items = get(client, "/v1/sales", sort="sold_at")["items"]
    assert [s["sold_at"] for s in items] == ["2026-10-25T00:30:00Z", "2026-10-25T01:30:00Z"]
    assert {s["local_date"] for s in items} == {"2026-10-25"}


# --- errors ----------------------------------------------------------------------------------

def assert_problem(response, status):
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["status"] == status and body["title"] and body["type"] == "about:blank"
    assert "Traceback" not in response.text
    return body


def test_no_token_is_401(client):
    response = client.get("/v1/summary")
    assert_problem(response, 401)
    assert response.headers["www-authenticate"] == "Bearer"
    assert_problem(client.get("/v1/summary", headers={"Authorization": "Bearer wrong"}), 401)


def test_unknown_sale_is_404(client):
    assert_problem(client.get("/v1/sales/fab/does-not-exist", headers=AUTH), 404)


def test_bad_parameters(client):
    body = assert_problem(client.get("/v1/sales", params={"marketplace": "fabb"}, headers=AUTH), 422)
    assert body["errors"][0]["location"] == "query.marketplace.0"
    assert_problem(client.get("/v1/sales", params={"limit": 0}, headers=AUTH), 422)
    assert_problem(client.get("/v1/sales", params={"limit": 101}, headers=AUTH), 422)
    assert_problem(client.get("/v1/months", params={"months": 37}, headers=AUTH), 422)
    body = assert_problem(client.get("/v1/sales", params={"from": "2026-02-01", "to": "2026-01-01"}, headers=AUTH), 400)
    assert "is after" in body["detail"]
    body = assert_problem(client.get("/v1/summary", params={"period": "all", "from": "2026-01-01"}, headers=AUTH), 400)
    assert "only used with period='custom'" in body["detail"]


def test_unknown_query_parameter_is_refused(client):
    """Found by Schemathesis: a typo like ?marketplce=fab was ignored and returned every marketplace."""
    body = assert_problem(client.get("/v1/sales", params={"marketplce": "fab"}, headers=AUTH), 422)
    assert body["errors"] == [{"location": "query.marketplce", "message": "Unknown query parameter."}]


def test_dates_only_as_yyyy_mm_dd(client):
    """Found by Schemathesis: ?to=0 was read as a Unix time."""
    for bad in ("0", "1700000000", "26.1.2026"):
        assert_problem(client.get("/v1/sales", params={"to": bad}, headers=AUTH), 422)


def test_405_lists_every_method_of_the_path(client):
    """Found by Schemathesis: PUT and DELETE are separate routes, Allow listed only one of them."""
    response = client.get("/v1/sales/fab/x/exclusion", headers=AUTH)
    assert_problem(response, 405)
    assert response.headers["allow"] == "DELETE, PUT"


def test_unknown_path_is_a_problem_too(client):
    assert_problem(client.get("/v2/summary", headers=AUTH), 404)


# --- caching and deprecation -----------------------------------------------------------------

def test_etag_and_304(client):
    first = client.get("/v1/summary", params={"period": "all"}, headers=AUTH)
    etag = first.headers["etag"]
    again = client.get("/v1/summary", params={"period": "all"}, headers={**AUTH, "If-None-Match": etag})
    assert again.status_code == 304 and again.headers["etag"] == etag and again.content == b""
    other = client.get("/v1/summary", params={"period": "this_month"}, headers={**AUTH, "If-None-Match": etag})
    assert other.status_code == 200


def test_deprecated_alias(client):
    old = client.get("/v1/totals", params={"period": "all"}, headers=AUTH)
    new = client.get("/v1/summary", params={"period": "all"}, headers=AUTH)
    assert old.json() == new.json()
    assert old.headers["deprecation"] == "@1796083200"  # 2026-12-01T00:00:00Z
    assert old.headers["sunset"] == "Tue, 01 Jun 2027 00:00:00 GMT"
    assert 'rel="deprecation"' in old.headers["link"] and "</v1/summary>" in old.headers["link"]
    assert "deprecation" not in new.headers
    spec = client.get("/v1/openapi.json").json()["paths"]
    assert spec["/v1/totals"]["get"]["deprecated"] is True
    assert "deprecated" not in spec["/v1/summary"]["get"]


# --- the write: exclusion --------------------------------------------------------------------

def test_exclusion_with_if_match(writable):
    client = writable
    sale = client.get("/v1/sales", params={"marketplace": "cosmos", "limit": 1}, headers=AUTH).json()["items"][0]
    url = f"/v1/sales/cosmos/{sale['external_id']}"
    before_units = get(client, "/v1/summary", period="all")["total"]["units"]
    etag = client.get(url, headers=AUTH).headers["etag"]

    assert_problem(client.put(url + "/exclusion", json={"reason": "test"}, headers=AUTH), 428)
    assert_problem(client.put(url + "/exclusion", json={"reason": "test"}, headers={**AUTH, "If-Match": '"stale"'}), 412)

    done = client.put(url + "/exclusion", json={"reason": "test"}, headers={**AUTH, "If-Match": etag})
    assert done.status_code == 200 and done.json()["excluded"] is True and done.json()["exclusion_reason"] == "test"
    assert done.headers["etag"] != etag
    # a retry with the same (now stale) If-Match changes nothing and still succeeds: idempotent
    retry = client.put(url + "/exclusion", json={"reason": "test"}, headers={**AUTH, "If-Match": etag})
    assert retry.status_code == 200 and retry.json() == done.json()
    assert get(client, "/v1/summary", period="all")["total"]["units"] == before_units - sale["units"]
    assert client.get(url, headers=AUTH).json()["excluded"] is True  # still readable by its key

    for _ in range(2):  # idempotent
        removed = client.delete(url + "/exclusion", headers=AUTH)
        assert removed.status_code == 204 and removed.content == b"" and removed.headers["etag"] == etag
    assert get(client, "/v1/summary", period="all")["total"]["units"] == before_units


def test_if_match_needs_the_strong_etag_and_if_none_match_takes_a_weak_one(writable):
    """RFC 9110: If-Match uses the strong comparison, so W/"<etag>" must not authorise a write;
    If-None-Match uses the weak comparison, so W/"<etag>" still gives 304."""
    client = writable
    sale = get(client, "/v1/sales", marketplace="cosmos", limit=1)["items"][0]
    url = f"/v1/sales/cosmos/{sale['external_id']}"
    etag = client.get(url, headers=AUTH).headers["etag"]
    weak = client.put(url + "/exclusion", json={"reason": "x"}, headers={**AUTH, "If-Match": f"W/{etag}"})
    assert_problem(weak, 412)
    assert client.get(url, headers={**AUTH, "If-None-Match": f"W/{etag}"}).status_code == 304
    listed = client.put(url + "/exclusion", json={"reason": "x"}, headers={**AUTH, "If-Match": f'"other", {etag}'})
    assert listed.status_code == 200


def test_exclusion_errors(writable):
    assert_problem(writable.put("/v1/sales/fab/nope/exclusion", json={"reason": "x"}, headers={**AUTH, "If-Match": "*"}), 404)
    body = assert_problem(writable.put("/v1/sales/fab/nope/exclusion", json={"reason": "   "}, headers={**AUTH, "If-Match": "*"}), 422)
    assert body["errors"][0]["location"] == "body.reason"
    assert_problem(writable.delete("/v1/sales/fab/nope/exclusion"), 401)


def test_exclusion_is_the_same_as_the_exclude_command(writable, tmp_path):
    sale = get(writable, "/v1/sales", marketplace="gumroad", limit=1)["items"][0]
    url = f"/v1/sales/gumroad/{sale['external_id']}/exclusion"
    writable.put(url, json={"reason": "via API"}, headers={**AUTH, "If-Match": "*"})
    conn = sqlite3.connect(tmp_path / "sales.db")
    row = conn.execute("SELECT excluded, excluded_reason FROM sales WHERE marketplace = 'gumroad' AND external_id = ?",
                       (sale["external_id"],)).fetchone()
    conn.close()
    assert row == (1, "via API")


# --- privacy and contract --------------------------------------------------------------------

def test_no_buyer_data_anywhere(client, demo_dir):
    conn = sqlite3.connect(demo_dir / "sales.db")
    raw = " ".join(r for (r,) in conn.execute("SELECT raw FROM sales"))
    some = conn.execute("SELECT marketplace, external_id FROM sales WHERE marketplace = 'gumroad'").fetchone()
    conn.close()
    assert "@" in raw  # otherwise the test proves nothing
    bodies = [
        client.get(url, params=params, headers=AUTH).text for url, params in [
            ("/v1/summary", {"period": "all"}), ("/v1/products", {"period": "all"}), ("/v1/months", {"months": 36}),
            ("/v1/sources", {}), ("/v1/sales", {"limit": 100}), (f"/v1/sales/{some[0]}/{some[1]}", {}),
        ]
    ]
    for body in bodies:
        assert "@" not in body
        for word in ("email", "purchaser", "license_key", "ip_country"):
            assert word not in body


def test_openapi_snapshot_is_up_to_date():
    """The specification is the contract: change the API and docs/api/openapi-v1.json in the same commit
    (`uv run python -m sales_tracker api --write-openapi`), and say what changed in docs/api/CHANGELOG.md."""
    saved = (ROOT / "docs/api/openapi-v1.json").read_text(encoding="utf-8")
    assert saved == api.openapi_text(), "API changed: regenerate docs/api/openapi-v1.json and update the CHANGELOG"


def test_openapi_basics():
    spec = api.openapi_document()
    assert spec["openapi"].startswith("3.1")
    assert spec["info"]["version"] == api.API_VERSION
    assert all(path.startswith("/v1/") for path in spec["paths"])
