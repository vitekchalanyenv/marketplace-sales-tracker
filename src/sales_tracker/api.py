"""Local REST API over the sales (spec M9): the dashboard's numbers over HTTP, designed like a public API.

Conventions (docs/api/README.md): version in the path, times in ISO 8601 with an offset, money as an integer
in the smallest unit plus currency, errors as application/problem+json (RFC 9457), ETag on every GET, one
small write (excluding a sale) guarded by If-Match. Everything is read through readonly.py, so the numbers
are the dashboard's and the MCP server's; the `raw` column with buyer data is never read.
"""

import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, BeforeValidator, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from sales_tracker import catalog, daily, db, overview, readonly

API_VERSION = "1.0.1"
DEFAULT_PORT = 8600  # Streamlit uses 8501
PROBLEM = "application/problem+json"
REPO = "https://github.com/vitekchalanyenv/marketplace-sales-tracker/blob/main"
DEPRECATION_DOC = f"{REPO}/docs/api/README.md#versioning-and-deprecation"
# /v1/totals was the first name of /v1/summary (symbolic, to show the deprecation mechanics).
TOTALS_DEPRECATED_AT = datetime(2026, 12, 1, tzinfo=UTC)
TOTALS_SUNSET = datetime(2027, 6, 1, tzinfo=UTC)

Marketplace = Literal["gumroad", "fab", "cgtrader", "cosmos"]
PeriodName = Literal["this_month", "last_month", "this_year", "last_12_months", "all", "custom"]


@dataclass(frozen=True)
class ApiConfig:
    data: readonly.DataConfig
    token: str


# --- models (the OpenAPI schemas) --------------------------------------------------------------

class FieldError(BaseModel):
    location: str = Field(description="Where the problem is, e.g. 'query.limit'.")
    message: str


class Problem(BaseModel):
    """RFC 9457 problem details."""

    type: str = Field("about:blank", description="A URI for the problem type; 'about:blank' = see title.")
    title: str
    status: int
    detail: str | None = None
    errors: list[FieldError] | None = Field(None, description="Validation problems, one per field.")


class Money(BaseModel):
    amount_minor: int = Field(description="Integer amount in the smallest unit (cents, haléře). Never a float.")
    currency: str = Field(description="ISO 4217 code.", examples=["USD"])


class Totals(BaseModel):
    units: int = Field(description="Units sold minus refunded units.")
    net: list[Money] = Field(description="Net income (after marketplace fees) per currency; never added up.")
    czk: Money | None = Field(description="Sum in CZK at the ČNB rate of each sale's day; null if a rate is missing.")
    czk_complete: bool


class MarketplaceTotals(Totals):
    marketplace: Marketplace


class PeriodOut(BaseModel):
    first_day: date | None = Field(description="Inclusive, Europe/Prague; null = from the first sale.")
    last_day: date | None = Field(description="Inclusive, Europe/Prague; null = until today.")


class Summary(BaseModel):
    period: PeriodOut
    today: date = Field(description="Today in Europe/Prague (fixed in the demo).")
    total: Totals
    by_marketplace: list[MarketplaceTotals] = Field(description="Highest CZK income first.")


class Product(BaseModel):
    product: str = Field(description="Catalog name; unmatched listings start with 'nespárováno:'.")
    product_key: str | None = Field(description="Catalog key; null for an unmatched listing.")
    units_by_marketplace: dict[str, int]
    totals: Totals


class ProductList(BaseModel):
    period: PeriodOut
    today: date
    items: list[Product] = Field(description="Matched products first, then by CZK income.")


class Month(BaseModel):
    month: str = Field(description="YYYY-MM in Europe/Prague.", examples=["2026-01"])
    marketplace: Marketplace
    czk: Money = Field(description="CZK of the sales that have a rate.")
    czk_complete: bool


class MonthList(BaseModel):
    today: date
    items: list[Month] = Field(description="Oldest month first; months without sales are there with 0.")


class Sale(BaseModel):
    marketplace: Marketplace
    external_id: str = Field(description="The marketplace's ID; with marketplace, the key of the sale.")
    product: str = Field(description="Catalog name, or the listing title when unmatched.")
    product_key: str | None
    sold_at: datetime | None = Field(
        description="UTC with offset. Null for Fab and CGTrader, whose reports give only the day."
    )
    local_date: date = Field(description="The day of the sale in Europe/Prague.")
    units: int = Field(description="Negative for a refund row.")
    net: Money
    czk: Money | None = Field(description="Null when the ČNB rate is not in the cache.")
    status: str = Field(description="'sold', 'refunded' or 'partially_refunded'.")
    excluded: bool = Field(description="Left out of all totals (e.g. a test purchase).")
    exclusion_reason: str | None


class SalePage(BaseModel):
    total: int = Field(description="Sales matching the filters.")
    limit: int
    offset: int
    items: list[Sale]


class Source(BaseModel):
    marketplace: Marketplace
    automatic: bool = Field(description="Downloaded by the daily agent; otherwise uploaded by hand.")
    last_sale: date | None = Field(description="Newest counted sale, Europe/Prague.")
    last_update: datetime | None = Field(description="Last successful download, or last new record (manual).")
    stale: bool = Field(description="Needs attention, by the same rules as the morning e-mail.")
    note: str | None = Field(description="The morning e-mail's line for hand-uploaded reports (Czech).")


class SourceList(BaseModel):
    today: date
    items: list[Source]


class ExclusionIn(BaseModel):
    reason: str = Field(min_length=1, max_length=200, pattern=r"\S", examples=["test purchase"])


# --- errors ------------------------------------------------------------------------------------

class ApiProblem(Exception):
    def __init__(self, status: int, title: str, detail: str | None = None, headers: dict | None = None):
        self.status, self.title, self.detail, self.headers = status, title, detail, headers or {}


def problem(status: int, title: str, detail: str | None = None, errors: list[FieldError] | None = None,
            headers: dict | None = None) -> JSONResponse:
    body = Problem(title=title, status=status, detail=detail, errors=errors)
    return JSONResponse(body.model_dump(exclude_none=True), status_code=status, media_type=PROBLEM,
                        headers=headers)


def _problem_doc(description: str) -> dict:
    return {"description": description, "model": Problem, "content": {PROBLEM: {}}}


COMMON = {401: _problem_doc("Missing or wrong bearer token."), 422: _problem_doc("Invalid parameter.")}
READ = {**COMMON, 304: {"description": "Not modified (If-None-Match matched the ETag)."},
        400: _problem_doc("Parameters that do not fit together.")}


# --- helpers -----------------------------------------------------------------------------------

def _iso_date(value: Any) -> Any:
    """Only YYYY-MM-DD: Pydantic would otherwise read ?to=0 as a Unix time (1970-01-01)."""
    if not isinstance(value, date) and not (isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
        raise ValueError("Use a date as YYYY-MM-DD.")
    return value


IsoDate = Annotated[date, BeforeValidator(_iso_date)]


def _allowed_methods(app: FastAPI, path: str) -> list[str]:
    from starlette.routing import Match

    scope = {"type": "http", "path": path, "method": "GET"}
    methods = set()
    for route in app.routes:
        if getattr(route, "methods", None) and route.matches(scope)[0] != Match.NONE:
            methods |= route.methods
    return sorted(methods)

def etag_of(body: bytes) -> str:
    return '"' + hashlib.sha256(body).hexdigest()[:32] + '"'


def _matches(header: str | None, etag: str, *, strong: bool) -> bool:
    """RFC 9110 13.1.1 / 13.1.2: If-Match uses the strong comparison (a weak W/"…" tag never matches);
    If-None-Match uses the weak one (W/ ignored)."""
    if header is None:
        return False
    if header.strip() == "*":
        return True
    tags = [part.strip() for part in header.split(",")]
    if strong:
        return etag in tags
    return etag in [tag.removeprefix("W/") for tag in tags]


def respond(request: Request, model: BaseModel, headers: dict | None = None, status: int = 200) -> Response:
    """JSON with a strong ETag; 304 when the client already has this representation."""
    body = model.model_dump_json().encode()
    etag = etag_of(body)
    common = {"ETag": etag, "Cache-Control": "private, no-cache", **(headers or {})}
    if request.method == "GET" and _matches(request.headers.get("if-none-match"), etag, strong=False):
        return Response(status_code=304, headers=common)
    return Response(body, status_code=status, media_type="application/json", headers=common)


def _money(cents: int | None, currency: str) -> Money | None:
    return None if cents is None else Money(amount_minor=cents, currency=currency)


def _totals(total: overview.Total) -> dict:
    return {
        "units": total.units,
        "net": [Money(amount_minor=c, currency=cur) for cur, c in sorted(total.by_currency.items())],
        "czk": _money(total.czk_complete, "CZK"),
        "czk_complete": not total.czk_missing,
    }


def _period(period: overview.Period) -> PeriodOut:
    return PeriodOut(first_day=period.start, last_day=period.end)


# --- the app -----------------------------------------------------------------------------------

def create_app(config: ApiConfig) -> FastAPI:
    data = config.data
    app = FastAPI(
        title="Marketplace sales tracker API",
        version=API_VERSION,
        summary="Sales of 3D assets from Gumroad, Fab, CGTrader and Cosmos: the dashboard's numbers over HTTP.",
        description=(
            "Local, read-mostly API. Conventions: version in the path; times in ISO 8601 with an offset "
            "(`sold_at` in UTC) plus `local_date` in Europe/Prague; money as `{amount_minor, currency}`, never a "
            "float; errors as `application/problem+json` (RFC 9457); an `ETag` on every GET (`If-None-Match` → "
            "304); the only write, excluding a sale, needs `If-Match`. Details and the reasons: "
            f"[docs/api/README.md]({REPO}/docs/api/README.md)."
        ),
        openapi_url="/v1/openapi.json",
        docs_url="/docs",
        redoc_url=None,
        responses={500: _problem_doc("Unexpected error (no details are exposed).")},
    )
    bearer = HTTPBearer(auto_error=False, description="The API_TOKEN from .env (`demo` in the demo).")

    def require_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
        if credentials is None or not secrets.compare_digest(credentials.credentials.encode(), config.token.encode()):
            raise ApiProblem(401, "Unauthorized", "Send 'Authorization: Bearer <token>'.",
                             {"WWW-Authenticate": "Bearer"})

    def reject_unknown_query(request: Request) -> None:
        """A typo such as ?marketplce=fab would otherwise be ignored and return everything."""
        route = request.scope.get("route")
        allowed = {param.alias for param in route.dependant.query_params} if route else set()
        unknown = sorted(set(request.query_params) - allowed)
        if unknown:
            raise RequestValidationError([
                {"loc": ("query", name), "msg": "Unknown query parameter.", "type": "unknown_parameter"}
                for name in unknown
            ])

    auth = [Depends(require_token), Depends(reject_unknown_query)]

    @app.exception_handler(ApiProblem)
    async def _api_problem(_: Request, exc: ApiProblem):
        return problem(exc.status, exc.title, exc.detail, headers=exc.headers)

    @app.exception_handler(readonly.InvalidInput)
    async def _invalid(_: Request, exc: readonly.InvalidInput):
        return problem(400, "Bad Request", str(exc))

    @app.exception_handler(readonly.DatabaseMissing)
    async def _no_db(_: Request, exc: readonly.DatabaseMissing):
        return problem(503, "Service Unavailable", "The sales database does not exist yet.")

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        errors = [
            FieldError(location=".".join(str(part) for part in error["loc"]), message=error["msg"])
            for error in exc.errors()
        ]
        return problem(422, "Unprocessable Content", "Some parameters are not valid.", errors)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        titles = {400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed"}
        headers = dict(getattr(exc, "headers", None) or {})
        if exc.status_code == 405:  # Starlette lists one route's methods; a path can have several routes
            headers["Allow"] = ", ".join(_allowed_methods(app, request.url.path))
        return problem(exc.status_code, titles.get(exc.status_code, "Error"), str(exc.detail), headers=headers)

    @app.exception_handler(Exception)
    async def _crash(_: Request, exc: Exception):
        return problem(500, "Internal Server Error")

    # shared query parameters (one definition, so the documentation cannot drift apart)
    PeriodQ = Annotated[PeriodName | None, Query(description="Named period; default this_month, or custom with from/to.")]
    FromQ = Annotated[IsoDate | None, Query(alias="from", description="First day, Europe/Prague (YYYY-MM-DD).")]
    ToQ = Annotated[IsoDate | None, Query(alias="to", description="Last day, Europe/Prague (YYYY-MM-DD).")]
    MarketplaceQ = Annotated[list[Marketplace] | None, Query(description="Only these marketplaces (repeatable).")]
    # Read from the request in respond()/change_exclusion(); declared here so the specification shows them.
    IfNoneMatch = Annotated[str | None, Header(alias="If-None-Match", description="An ETag you have: 304 if unchanged.")]
    IfMatch = Annotated[str | None, Header(alias="If-Match", description="The sale's ETag from GET (or *).")]

    def period_of(name: str | None, first: date | None, last: date | None, today: date) -> overview.Period:
        if name is None:
            name = "custom" if (first or last) else "this_month"
        return readonly.resolve_period(name, today, first, last, names=("from", "to"))

    def summary(period: str | None, first: date | None, last: date | None, marketplace: list[str] | None) -> Summary:
        rows, today = readonly.load(data)
        resolved = period_of(period, first, last, today)
        selected = overview.select(rows, resolved, readonly.check_marketplaces(marketplace))
        return Summary(
            period=_period(resolved), today=today, total=Totals(**_totals(overview.total(selected))),
            by_marketplace=[
                MarketplaceTotals(marketplace=name, **_totals(value))
                for name, value in overview.by_marketplace(selected)
            ],
        )

    @app.get("/v1/summary", response_model=Summary, dependencies=auth, responses=READ, tags=["numbers"])
    def get_summary(request: Request, if_none_match: IfNoneMatch = None, period: PeriodQ = None, date_from: FromQ = None, date_to: ToQ = None,
                    marketplace: MarketplaceQ = None):
        """Units and net income for a period, in total and per marketplace (the dashboard's top numbers)."""
        return respond(request, summary(period, date_from, date_to, marketplace))

    @app.get("/v1/totals", response_model=Summary, dependencies=auth, responses=READ, tags=["numbers"],
             deprecated=True)
    def get_totals(request: Request, if_none_match: IfNoneMatch = None, period: PeriodQ = None, date_from: FromQ = None, date_to: ToQ = None,
                   marketplace: MarketplaceQ = None):
        """**Deprecated**: the first name of `/v1/summary`; same data. Removed after the date in `Sunset`."""
        headers = {
            "Deprecation": f"@{int(TOTALS_DEPRECATED_AT.timestamp())}",  # RFC 9745 (structured date)
            "Sunset": TOTALS_SUNSET.strftime("%a, %d %b %Y %H:%M:%S GMT"),  # RFC 8594 (HTTP-date)
            "Link": f'<{DEPRECATION_DOC}>; rel="deprecation", </v1/summary>; rel="successor-version"',
        }
        return respond(request, summary(period, date_from, date_to, marketplace), headers)

    @app.get("/v1/products", response_model=ProductList, dependencies=auth, responses=READ, tags=["numbers"])
    def get_products(request: Request, if_none_match: IfNoneMatch = None, period: PeriodQ = None, date_from: FromQ = None, date_to: ToQ = None,
                     marketplace: MarketplaceQ = None):
        """Each catalog product across marketplaces: units on each one and net income."""
        rows, today = readonly.load(data)
        resolved = period_of(period, date_from, date_to, today)
        selected = overview.select(rows, resolved, readonly.check_marketplaces(marketplace))
        keys = _keys_by_name(selected, catalog.product_names(data.catalog_path))
        lines = overview.products(selected, catalog.product_names(data.catalog_path))
        return respond(request, ProductList(
            period=_period(resolved), today=today,
            items=[
                Product(product=line.name, product_key=keys.get(line.name) if line.matched else None,
                        units_by_marketplace=dict(sorted(line.units_by_marketplace.items())),
                        totals=Totals(**_totals(line.total)))
                for line in lines
            ],
        ))

    @app.get("/v1/months", response_model=MonthList, dependencies=auth, responses=READ, tags=["numbers"])
    def get_months(request: Request, if_none_match: IfNoneMatch = None,
                   months: Annotated[int, Query(ge=1, le=36, description="Months back, this one included.")] = 12):
        """Net income in CZK per month and marketplace (the dashboard's chart)."""
        rows, today = readonly.load(data)
        first = overview.month_start(today, months - 1)
        bars = overview.monthly(overview.select(rows, overview.Period("", first, today)))
        return respond(request, MonthList(today=today, items=[
            Month(month=bar.month, marketplace=bar.marketplace, czk=Money(amount_minor=bar.czk, currency="CZK"),
                  czk_complete=not bar.incomplete)
            for bar in bars
        ]))

    @app.get("/v1/sources", response_model=SourceList, dependencies=auth, responses=READ, tags=["status"])
    def get_sources(request: Request, if_none_match: IfNoneMatch = None):
        """Per marketplace: newest sale, last update, and whether it needs attention."""
        items, today = readonly.sources(data)
        return respond(request, SourceList(today=today, items=[Source(**vars(item)) for item in items]))

    @app.get("/v1/sales", response_model=SalePage, dependencies=auth, responses=READ, tags=["sales"])
    def list_sales(
        request: Request,
        if_none_match: IfNoneMatch = None,
        date_from: FromQ = None,
        date_to: ToQ = None,
        marketplace: MarketplaceQ = None,
        product: Annotated[str | None, Query(max_length=100, description="Product name contains (any case).")] = None,
        sort: Annotated[Literal["-sold_at", "sold_at"], Query(description="Newest or oldest first.")] = "-sold_at",
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ):
        """Sales that count in the totals (no excluded ones), newest first by default."""
        if date_from and date_to and date_from > date_to:
            raise readonly.InvalidInput(f"from {date_from} is after to {date_to}")
        chosen = readonly.check_marketplaces(marketplace)
        sales = [s for s in _sales(data) if s.counted]
        names = catalog.product_names(data.catalog_path)
        if date_from:
            sales = [s for s in sales if s.local_date >= date_from]
        if date_to:
            sales = [s for s in sales if s.local_date <= date_to]
        if chosen:
            sales = [s for s in sales if s.marketplace in chosen]
        if product:
            needle = product.casefold()
            sales = [s for s in sales if needle in s.name(names).casefold()]
        sales.sort(key=lambda s: (s.sold_at_utc, s.marketplace, s.external_id), reverse=sort == "-sold_at")
        page = sales[offset:offset + limit]
        return respond(request, SalePage(total=len(sales), limit=limit, offset=offset,
                                         items=[s.model(names) for s in page]))

    MarketplaceP = Annotated[Marketplace, Path(description="gumroad, fab, cgtrader or cosmos.")]
    ExternalIdP = Annotated[str, Path(min_length=1, max_length=300, description="The marketplace's ID, URL-encoded.")]

    def one_sale(marketplace: str, external_id: str) -> "_SaleRow":
        found = _sales(data, marketplace, external_id)
        if not found:
            raise ApiProblem(404, "Not Found", f"No sale {marketplace}/{external_id}.")
        return found[0]

    @app.get("/v1/sales/{marketplace}/{external_id}", response_model=Sale, dependencies=auth,
             responses={**READ, 404: _problem_doc("No such sale.")}, tags=["sales"])
    def get_sale(request: Request, marketplace: MarketplaceP, external_id: ExternalIdP,
                 if_none_match: IfNoneMatch = None):
        """One sale by its natural key, also when it is excluded or refunded. Its ETag is what If-Match needs."""
        sale = one_sale(marketplace, external_id)
        return respond(request, sale.model(catalog.product_names(data.catalog_path)))

    write_docs = {
        **COMMON,
        400: _problem_doc("The body is not valid JSON."),
        404: _problem_doc("No such sale."),
        412: _problem_doc("If-Match does not match the sale's current ETag (someone changed it)."),
        428: _problem_doc("If-Match is required."),
    }

    def change_exclusion(request: Request, marketplace: str, external_id: str, reason: str | None,
                         require_if_match: bool) -> Response:
        if_match = request.headers.get("if-match")
        if require_if_match and if_match is None:
            raise ApiProblem(428, "Precondition Required",
                             "Send If-Match with the sale's ETag (from GET /v1/sales/{marketplace}/{external_id}).")
        names = catalog.product_names(data.catalog_path)
        conn = sqlite3.connect(data.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")  # read, compare and write as one step
            current = _sales_from(conn, data, marketplace, external_id)
            if not current:
                conn.rollback()
                raise ApiProblem(404, "Not Found", f"No sale {marketplace}/{external_id}.")
            sale = current[0]
            done = sale.excluded == (reason is not None) and (reason is None or sale.exclusion_reason == reason)
            current_etag = etag_of(sale.model(names).model_dump_json().encode())
            # RFC 9110 13.1.1: a change that is already in place may answer 2xx even if the precondition fails,
            # so a retried PUT (whose If-Match is now stale) stays idempotent.
            if if_match is not None and not done and not _matches(if_match, current_etag, strong=True):
                conn.rollback()
                raise ApiProblem(412, "Precondition Failed", "The sale changed since you read it; GET it again.")
            if not done:
                db.set_excluded(conn, marketplace, external_id, reason)  # the same logic as `exclude`
            else:
                conn.rollback()
            updated = _sales_from(conn, data, marketplace, external_id)[0]
        finally:
            conn.close()
        return respond(request, updated.model(names))

    @app.put("/v1/sales/{marketplace}/{external_id}/exclusion", response_model=Sale, dependencies=auth,
             responses=write_docs, tags=["sales"])
    def put_exclusion(request: Request, marketplace: MarketplaceP, external_id: ExternalIdP, body: ExclusionIn,
                      if_match: IfMatch = None):
        """Leave a sale out of all totals. Idempotent; needs If-Match with the sale's ETag."""
        return change_exclusion(request, marketplace, external_id, body.reason.strip(), True)

    @app.delete("/v1/sales/{marketplace}/{external_id}/exclusion", status_code=204, dependencies=auth,
                responses={k: v for k, v in write_docs.items() if k != 428}, tags=["sales"])
    def delete_exclusion(request: Request, marketplace: MarketplaceP, external_id: ExternalIdP,
                         if_match: IfMatch = None):
        """Count the sale again. Idempotent (204 every time); If-Match is checked when sent. The new
        ETag of the sale is in the response's ETag header."""
        updated = change_exclusion(request, marketplace, external_id, None, False)
        return Response(status_code=204, headers={"ETag": updated.headers["ETag"]})

    generated = app.openapi

    def openapi() -> dict[str, Any]:
        return _document_conventions(generated())

    app.openapi = openapi
    return app


def _document_conventions(schema: dict[str, Any]) -> dict[str, Any]:
    """FastAPI puts every response model under application/json; errors are application/problem+json, and the
    ETag / deprecation headers are part of the contract, so the document says so. Idempotent."""
    etag = {"description": "Strong validator of this representation; send it back in If-None-Match or If-Match.",
            "schema": {"type": "string"}}
    deprecation = {
        "Deprecation": {"description": "RFC 9745: when the operation was deprecated (@unix-time).",
                        "schema": {"type": "string"}},
        "Sunset": {"description": "RFC 8594: when it stops working (HTTP-date).", "schema": {"type": "string"}},
        "Link": {"description": "rel=deprecation (the policy) and rel=successor-version (/v1/summary).",
                 "schema": {"type": "string"}},
    }
    for path, operations in schema.get("paths", {}).items():
        for method, operation in operations.items():
            for status, response in operation.get("responses", {}).items():
                content = response.get("content", {})
                if status.isdigit() and int(status) >= 400 and PROBLEM in content and "application/json" in content:
                    content[PROBLEM] = content.pop("application/json")
                if status in ("200", "204") and method in ("get", "put", "delete"):
                    response.setdefault("headers", {})["ETag"] = etag
                if status == "200" and path == "/v1/totals":
                    response["headers"].update(deprecation)
    return schema


# --- sales straight from the table (without `raw`) ----------------------------------------------

@dataclass(frozen=True)
class _SaleRow:
    marketplace: str
    external_id: str
    title: str | None
    product_key: str | None
    quantity: int
    net_cents: int
    currency: str
    sold_at_utc: str
    status: str
    excluded: bool
    exclusion_reason: str | None
    czk: int | None

    @property
    def local_date(self) -> date:
        return daily.local_time(self.sold_at_utc).date()

    @property
    def counted(self) -> bool:  # the same rule as overview.load
        return not self.excluded and (self.status == "sold" or self.quantity < 0)

    def name(self, names: Callable[[str], str]) -> str:
        return names(self.product_key) if self.product_key else (self.title or "(bez názvu)")

    def model(self, names: Callable[[str], str]) -> Sale:
        day_only = self.marketplace in daily.DAY_ONLY
        return Sale(
            marketplace=self.marketplace, external_id=self.external_id, product=self.name(names),
            product_key=self.product_key,
            sold_at=None if day_only else datetime.fromisoformat(self.sold_at_utc).astimezone(UTC),
            local_date=self.local_date, units=self.quantity,
            net=Money(amount_minor=self.net_cents, currency=self.currency),
            czk=_money(self.czk, "CZK"), status=self.status, excluded=self.excluded,
            exclusion_reason=self.exclusion_reason,
        )


_COLUMNS = (
    "marketplace, external_id, product_title, product_key, quantity, COALESCE(net_cents, 0), currency, "
    "sold_at, status, excluded, excluded_reason"
)


def _sales_from(conn: sqlite3.Connection, data: readonly.DataConfig, marketplace: str | None = None,
                external_id: str | None = None) -> list[_SaleRow]:
    where, args = "", ()
    if marketplace is not None:
        where, args = "WHERE marketplace = ? AND external_id = ?", (marketplace, external_id)
    czk = daily.CzkConverter(readonly.rates(data, conn))
    result = []
    for mp, ext, title, key, qty, net, cur, sold_at, status, excluded, reason in conn.execute(
        f"SELECT {_COLUMNS} FROM sales {where}", args
    ):
        haler = net if cur == "CZK" else czk(net, cur, sold_at)
        result.append(_SaleRow(mp, ext, title, key, qty, net, cur, sold_at, status, bool(excluded), reason, haler))
    return result


def _sales(data: readonly.DataConfig, marketplace: str | None = None, external_id: str | None = None):
    conn = readonly.connect(data.db_path)
    try:
        return _sales_from(conn, data, marketplace, external_id)
    finally:
        conn.close()


def _keys_by_name(rows: list[overview.Row], names: Callable[[str], str]) -> dict[str, str]:
    return {names(row.product_key): row.product_key for row in rows if row.product_key}


# --- OpenAPI snapshot and running ----------------------------------------------------------------

def openapi_document() -> dict[str, Any]:
    """The specification as served, independent of data and token (the contract kept in docs/api/)."""
    placeholder = readonly.DataConfig(*(["-"] * 3))  # never read: building the schema touches no data
    return create_app(ApiConfig(placeholder, "-")).openapi()


def openapi_text() -> str:
    return json.dumps(openapi_document(), ensure_ascii=False, indent=2) + "\n"


def run(config: ApiConfig, port: int = DEFAULT_PORT) -> None:
    import uvicorn

    print(f"API běží na http://127.0.0.1:{port} – dokumentace /docs, ukončíš Ctrl+C.")
    uvicorn.run(create_app(config), host="127.0.0.1", port=port, log_level="warning")
