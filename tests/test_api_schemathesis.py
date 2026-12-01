"""M9: property-based tests generated from the OpenAPI document (Schemathesis). For every operation,
generated inputs must never give a 5xx, and every response must match the documented status codes,
content types, headers and schemas. Runs in-process against the demo data, no network."""

import io
import shutil
from contextlib import redirect_stdout
from pathlib import Path

import pytest
import schemathesis
from hypothesis import HealthCheck, settings

from sales_tracker import api, demo, readonly

WORK = Path(__file__).parent / ".schemathesis-demo"


def _app():
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir()
    with redirect_stdout(io.StringIO()):
        demo.run(work=WORK)
    data = readonly.DataConfig(WORK / "sales.db", WORK / "state.json", WORK / "katalog.yaml", demo=True)
    return api.create_app(api.ApiConfig(data, "demo"))


schema = schemathesis.openapi.from_asgi("/v1/openapi.json", _app())


@pytest.fixture(scope="module", autouse=True)
def _cleanup():
    yield
    shutil.rmtree(WORK, ignore_errors=True)


@schema.parametrize()
@settings(max_examples=25, deadline=None, suppress_health_check=list(HealthCheck))
def test_api_conforms_to_its_schema(case):
    case.call_and_validate(headers={"Authorization": "Bearer demo"})
