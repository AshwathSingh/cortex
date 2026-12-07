from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from neo4j import GraphDatabase
from neo4j.exceptions import DriverError, Neo4jError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db.base import Base
from app.db.postgres import get_session
from app.db.schema import apply_constraints
from app.main import app
from tests.payloads import TEST_WORKSPACE_ID, TEST_WORKSPACE_IDS

# Every node a test writes carries workspace_id, so one predicate finds all of it
# -- including Author nodes, which the old repo-prefix cleanup could not match.
_CLEANUP = "MATCH (n) WHERE n.workspace_id IN $workspaces DETACH DELETE n"


def _wipe_test_data(driver) -> None:
    with driver.session() as s:
        s.run(_CLEANUP, workspaces=list(TEST_WORKSPACE_IDS)).consume()


@pytest.fixture(autouse=True)
def _no_real_jev(monkeypatch):
    """The suite never reaches the real Jev API (it costs money) or starts the
    Connection Agent from an app lifespan, whatever the developer's .env holds."""
    monkeypatch.setattr(settings, "jev_api_key", None)


@pytest.fixture(scope="session")
def neo4j_driver():
    """Real Neo4j driver; skips the test if the database isn't reachable."""
    # The application's lifespan closes its cached driver. Keep the test
    # session independent so an API shutdown cannot invalidate later fixtures.
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password))
    try:
        driver.verify_connectivity()
        apply_constraints(driver)
    except (DriverError, Neo4jError, OSError) as e:
        driver.close()
        pytest.skip(f"Neo4j not available (docker compose up -d neo4j): {e}")
    try:
        yield driver
    finally:
        driver.close()


@pytest.fixture
def graph(neo4j_driver):
    """Test graph: only ever creates/deletes reserved-workspace data."""
    _wipe_test_data(neo4j_driver)
    yield TestGraph(neo4j_driver)
    _wipe_test_data(neo4j_driver)


class TestGraph:
    __test__ = False  # not a pytest test class

    def __init__(self, driver):
        self.driver = driver

    def _one(self, query: str, **params):
        with self.driver.session() as s:
            return s.run(query, **params).single()[0]

    def counts(self, workspace_id: str = TEST_WORKSPACE_ID) -> dict:
        p = {"ws": workspace_id}
        return {
            "Author": self._one(
                "MATCH (a:Author {workspace_id: $ws}) RETURN count(a)", **p
            ),
            "PullRequest": self._one(
                "MATCH (n:PullRequest {workspace_id: $ws}) RETURN count(n)", **p
            ),
            "Issue": self._one(
                "MATCH (n:Issue {workspace_id: $ws}) RETURN count(n)", **p
            ),
            "AUTHORED": self._one(
                "MATCH (a:Author {workspace_id: $ws})-[r:AUTHORED]->() RETURN count(r)", **p
            ),
        }

    def node(
        self, label: str, node_id: int, workspace_id: str = TEST_WORKSPACE_ID
    ) -> dict | None:
        with self.driver.session() as s:
            rec = s.run(
                f"MATCH (n:{label} {{id: $id, workspace_id: $ws}}) RETURN n",
                id=node_id,
                ws=workspace_id,
            ).single()
        return dict(rec["n"]) if rec else None

    def author_of(
        self, label: str, node_id: int, workspace_id: str = TEST_WORKSPACE_ID
    ) -> int | None:
        with self.driver.session() as s:
            rec = s.run(
                f"MATCH (a:Author)-[:AUTHORED]->(n:{label} {{id: $id, workspace_id: $ws}}) "
                "RETURN a.id AS id",
                id=node_id,
                ws=workspace_id,
            ).single()
        return rec["id"] if rec else None


@contextmanager
def _relational_database() -> Iterator[sessionmaker[Session]]:
    """An in-memory SQLite standing in for Postgres, with the real schema."""
    engine = create_engine(
        "sqlite://",
        # One shared connection: the TestClient calls from another thread, and a
        # second connection would open a different (empty) in-memory database.
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    # SQLite ignores foreign keys unless asked; without this ON DELETE CASCADE (what
    # workspace deletion relies on) would silently do nothing in these tests.
    @event.listens_for(engine, "connect")
    def _enforce_foreign_keys(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def db_sessions() -> Iterator[sessionmaker[Session]]:
    """A relational database on its own, for service-level tests. Use `api_db`
    when the test goes through an endpoint."""
    with _relational_database() as test_sessions:
        yield test_sessions


@pytest.fixture
def api_db() -> Iterator[tuple[TestClient, sessionmaker[Session]]]:
    """TestClient plus a relational database, for endpoints behind auth.

    An in-memory SQLite stands in for Postgres, the approach `test_auth_api.py`
    and `test_workspaces_api.py` use: the real queries and the real
    `get_current_user` run, so authorisation is genuinely exercised.
    """
    with _relational_database() as test_sessions:

        def override_session() -> Iterator[Session]:
            with test_sessions() as session:
                yield session

        app.dependency_overrides[get_session] = override_session
        original_secure_cookies = settings.secure_cookies
        settings.secure_cookies = False  # TestClient does not send cookies over TLS
        try:
            # Deliberately not `with TestClient(app)`: that runs the app lifespan,
            # whose shutdown calls close_driver() and would close the Neo4j driver
            # shared with the session-scoped `neo4j_driver` fixture, breaking every
            # later graph test.
            yield TestClient(app), test_sessions
        finally:
            settings.secure_cookies = original_secure_cookies
            app.dependency_overrides.pop(get_session, None)
