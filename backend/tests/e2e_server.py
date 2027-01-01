"""Starts the real API on a throwaway database with one incident per customer, for the browser tests."""

import os
import sys

os.environ["RESOLVEAI_TEST_DB"] = "resolveai_test_browser"

import uvicorn  # noqa: E402
from conftest import AS_OF, create_test_database  # noqa: E402

from resolveai.api.app import create_app  # noqa: E402
from resolveai.db import app_engine, tenant_session  # noqa: E402
from resolveai.retrieval import index_runbooks, read_runbooks  # noqa: E402
from resolveai_sim import builder  # noqa: E402
from resolveai_sim.pipeline import Scenario  # noqa: E402

os.environ["DEMO_AS_OF"] = AS_OF.isoformat()
create_test_database()
engine = app_engine()
for tenant_id, scenario in (("retailco", Scenario.failed_job), ("fleetco", Scenario.business_change)):
    builder.load(os.environ["OWNER_DATABASE_URL"], builder.build(tenant_id, scenario, 42, AS_OF))
    with tenant_session(engine, tenant_id) as session:
        index_runbooks(session, tenant_id, read_runbooks(tenant_id))
engine.dispose()
uvicorn.run(create_app(), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
