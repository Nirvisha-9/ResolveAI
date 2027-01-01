"""Runbook search: relevant, cited, and never another customer's."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from resolveai.db import tenant_session
from resolveai.models import Chunk, Document
from resolveai.retrieval import embed, index_runbooks, read_runbooks, search, split_sections
from resolveai_sim.worlds import WORLDS

pytestmark = pytest.mark.db


def test_embedding_is_repeatable_and_normalized():
    vector = embed("The load failed for a day")
    assert vector == embed("the LOAD failed, for a day!")
    assert sum(v * v for v in vector) == pytest.approx(1)


def test_sections_become_separate_citable_passages():
    assert split_sections("# T\nintro\n## A\none\ntwo\n## B\nthree\n") == (
        "T",
        [("Introduction", "intro"), ("A", "one two"), ("B", "three")],
    )


@pytest.mark.parametrize("tenant_id", WORLDS)
@pytest.mark.parametrize(
    ("query", "document"),
    [
        ("duplicate rows appear more than once", "duplicate_or_incomplete"),
        ("genuine change, source rows and loaded rows match", "genuine_"),
    ],
)
def test_finds_the_relevant_runbook_with_a_citation(index, app, tenant_id, query, document):
    index(tenant_id)
    with tenant_session(app, tenant_id) as session:
        best = search(session, tenant_id, query)[0]
    path, section = best.citation.split("#")
    assert document in path and f"## {section}" in read_runbooks(tenant_id)[path]


@pytest.mark.parametrize("query", ["zebra xylophone", "the of and", "?!"])
def test_no_match_returns_nothing_instead_of_the_least_bad_passage(index, app, query):
    index("retailco")
    with tenant_session(app, "retailco") as session:
        assert search(session, "retailco", query) == []


def test_another_customers_runbooks_are_never_returned(index, app):
    for tenant_id in WORLDS:
        index(tenant_id)
    with tenant_session(app, "retailco") as session:
        # A query in the other customer's vocabulary.
        found = search(session, "retailco", "delivery events partition day depots event key")
        assert all(p.citation.split("#")[0] in read_runbooks("retailco") for p in found)
        # Asking for the other customer inside this customer's session: PostgreSQL returns nothing.
        assert search(session, "fleetco", "duplicate rows appear more than once") == []
        # A query that forgets to filter at all.
        assert set(session.scalars(select(Chunk.tenant_id))) == {"retailco"}
    with Session(app) as session:
        assert session.scalar(select(func.count()).select_from(Document)) == 0


def test_indexing_again_writes_only_changes_and_removes_deleted_files(app, database):
    def run(files):
        with tenant_session(app, "retailco") as session:
            written = index_runbooks(session, "retailco", files)
            return written, set(session.scalars(select(Chunk.text)))

    run({})
    assert run({"a": "# A\none", "b": "# B\ntwo"}) == (2, {"one", "two"})
    assert run({"a": "# A\none", "b": "# B\ntwo"}) == (0, {"one", "two"})
    assert run({"a": "# A\nchanged"}) == (1, {"changed"})
