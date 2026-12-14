"""Errors as problem+json: the Postgres → HTTP table of api/README.md, unhandled errors without
internals, and a failure at commit time reaching the client.

The routes under /api/v1/_test exist only in this test app: each one runs, as a member, the
kind of statement that produces the error."""

import socket
import threading
import time
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from fastapi import APIRouter, Depends, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel

from crm_api.auth import Caller, get_caller
from crm_api.db import TRANSACTION_TIMEOUT_SINCE, Database
from crm_api.errors import ApiProblem
from crm_api.main import create_app
from crm_api.settings import Settings

from .contract import assert_problem
from .helpers import ADMIN_A, Mint, auth

# The caller cannot even see the other organization, so its id is fixed here (seed: app.create_organization).
ORG_B_CLIENT_SQL = "insert into public.clients (org_id, name, phone) values ('{org_b}', 'X', '0981 000 111')"
STATEMENTS = {
    # Our own RAISE: its Spanish message reaches the user.
    "own_23503": "select app.check_assignable(app.org_id(), gen_random_uuid())",
    # Constraints and RLS name tables: generic titles.
    "fk_23503": "insert into public.leads (client_id, channel, operation) values (gen_random_uuid(), 'web', 'compra')",
    "check_23514": "insert into public.clients (name, phone) values ('Corto', '12')",
    "rls_42501": ORG_B_CLIENT_SQL,
    "dup_phone": "insert into public.clients (name, phone) values ('Uno', '0985 123 456'), ('Dos', '(0985) 123-456')",
    "missing_lot": "select public.aguavista_set_lot_status(gen_random_uuid(), 'vendido')",
    "unmapped": "select 1 / 0",
    "deferred": "insert into public.t_deferred (x) values (1), (1)",
    "slow": "select pg_sleep(60)",
    "locked": "update public.t_deferred set x = x",
    # Each one under the 4 s statement limit; together over the 6 s transaction limit.
    "several_slow": ("select pg_sleep(3)", "select pg_sleep(3)", "select pg_sleep(3)"),
}


class Body(BaseModel):
    name: str
    amount: int


def _router() -> APIRouter:
    router = APIRouter(prefix="/_test")

    @router.post("/sql/{name}")
    def run(name: str, request: Request, caller: Caller = Depends(get_caller)) -> dict[str, bool]:
        db: Database = request.app.state.db
        statements = STATEMENTS[name]
        with db.member_tx(caller) as conn:
            for statement in (statements,) if isinstance(statements, str) else statements:
                conn.execute(statement.format(org_b=request.app.state.org_b))  # type: ignore[arg-type]
        return {"ok": True}

    @router.post("/boom")
    def boom() -> None:
        raise RuntimeError("secret internal detail: postgres://user:pass@host")

    @router.post("/body")
    def body(_: Body) -> None:
        return None

    return router


@pytest.fixture(scope="module")
def client(settings: Settings, schema: str) -> Iterator[TestClient]:
    with psycopg.connect(schema, autocommit=True) as conn:
        # A deferred constraint fails at COMMIT, after the route's statements ran fine.
        conn.execute("create table if not exists public.t_deferred (x int unique deferrable initially deferred)")
        conn.execute("grant insert, select, update on public.t_deferred to authenticated")
        row = conn.execute("select id from public.organizations where slug = 'beta'").fetchone()
    assert row is not None
    app = create_app(settings=settings, db=Database(settings.database_url))
    app.state.org_b = row[0]
    app.include_router(_router(), prefix="/api/v1")
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    with psycopg.connect(schema, autocommit=True) as conn:
        conn.execute("drop table public.t_deferred")


def _sql(client: TestClient, token: str, name: str):  # type: ignore[no-untyped-def]
    return client.post(f"/api/v1/_test/sql/{name}", headers=auth(token))


class TestDatabaseErrors:
    def test_own_raise_shows_its_message(self, client: TestClient, mint: Mint) -> None:
        body = assert_problem(_sql(client, mint(ADMIN_A), "own_23503"), 422, "invalid")
        assert body["title"].startswith("Asesor inválido")

    @pytest.mark.parametrize(
        ("name", "status", "code"),
        [
            ("fk_23503", 422, "invalid"),
            ("check_23514", 422, "invalid"),
            ("rls_42501", 403, "forbidden"),
            ("missing_lot", 404, "not_found"),
        ],
    )
    def test_constraints_and_rls_get_generic_titles_without_table_names(
        self, client: TestClient, mint: Mint, name: str, status: int, code: str
    ) -> None:
        body = assert_problem(_sql(client, mint(ADMIN_A), name), status, code)
        text = str(body).lower()
        for leak in ("violates", "constraint", "policy", "relation", "leads", "clients", "lot", "aguavista"):
            assert leak not in text, body

    def test_duplicate_phone_is_409_and_nothing_stays(self, client: TestClient, mint: Mint, schema: str) -> None:
        assert_problem(_sql(client, mint(ADMIN_A), "dup_phone"), 409, "duplicate_phone")
        with psycopg.connect(schema) as conn:
            row = conn.execute("select count(*) from public.clients where name in ('Uno', 'Dos')").fetchone()
        assert row == (0,)

    def test_an_unmapped_database_error_is_500_without_details(self, client: TestClient, mint: Mint) -> None:
        body = assert_problem(_sql(client, mint(ADMIN_A), "unmapped"), 500, "internal")
        assert "division" not in str(body).lower()

    def test_a_failure_at_commit_reaches_the_client(self, client: TestClient, mint: Mint, schema: str) -> None:
        r = _sql(client, mint(ADMIN_A), "deferred")
        assert r.status_code >= 400, r.text
        with psycopg.connect(schema) as conn:
            assert conn.execute("select count(*) from public.t_deferred").fetchone() == (0,)


def _server_version(dsn: str) -> int:
    with psycopg.connect(dsn) as conn:
        return conn.info.server_version


class TestTimeBudget:
    """One test per row of the budget table in crm_api/db.py. Supabase's per-role limits do not apply
    after SET ROLE, so the API sets its own. Margins are wide (below the Lambda's 29 s, well above
    each limit) so a slow machine does not make them flaky."""

    def test_every_transaction_sets_its_limits(self, schema: str) -> None:
        db = Database(schema)
        try:
            with db.anon_tx() as conn:
                row = conn.execute(
                    "select current_setting('statement_timeout') as s, current_setting('lock_timeout') as l,"
                    " current_setting('transaction_timeout', true) as t"
                ).fetchone()
        finally:
            db.close()
        expected_tx = "6s" if _server_version(schema) >= TRANSACTION_TIMEOUT_SINCE else None
        assert row == {"s": "4s", "l": "3s", "t": expected_tx}

    def test_an_unanswered_key_set_fetch_is_503(self, settings: Settings, mint: Mint) -> None:
        # A server that accepts the connection and never answers (worse than a refused one).
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        accepted: list[socket.socket] = []
        threading.Thread(target=lambda: accepted.append(listener.accept()[0]), daemon=True).start()
        hanging = settings.model_copy(update={"supabase_url": f"http://127.0.0.1:{listener.getsockname()[1]}"})
        try:
            app = create_app(settings=hanging, db=Database(settings.database_url))
            with TestClient(app, raise_server_exceptions=False) as c:
                started = time.monotonic()
                assert_problem(c.get("/api/v1/me", headers=auth(mint(ADMIN_A))), 503, "unavailable")
                assert time.monotonic() - started < 12
        finally:
            for s in accepted:
                s.close()
            listener.close()

    def test_waiting_for_a_pooled_connection_is_503(self, settings: Settings, schema: str) -> None:
        db = Database(schema, max_size=1)
        app = create_app(settings=settings, db=db)
        try:
            with TestClient(app, raise_server_exceptions=False) as c, db.pool().connection():  # the only one, taken
                started = time.monotonic()
                assert_problem(c.get("/api/v1/public/organizations/alfa/branding"), 503, "unavailable")
                assert time.monotonic() - started < 12
        finally:
            db.close()

    def test_several_slow_statements_are_cut_by_the_transaction_limit(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        if _server_version(schema) < TRANSACTION_TIMEOUT_SINCE:
            pytest.skip("transaction_timeout needs Postgres 17 (CI runs this on its 17 job)")
        started = time.monotonic()
        assert_problem(_sql(client, mint(ADMIN_A), "several_slow"), 503, "unavailable")
        assert time.monotonic() - started < 9  # the three 3 s statements would take 9 s
        # The pool dropped the connection Postgres closed: the next request works.
        assert client.get("/api/v1/public/organizations/alfa/branding").status_code == 200

    def test_a_slow_statement_is_cut_with_503_not_left_running(self, client: TestClient, mint: Mint) -> None:
        started = time.monotonic()
        assert_problem(_sql(client, mint(ADMIN_A), "slow"), 503, "unavailable")
        assert time.monotonic() - started < 30  # pg_sleep(60) was cancelled

    def test_waiting_on_a_lock_is_cut_with_503(self, client: TestClient, mint: Mint, schema: str) -> None:
        with psycopg.connect(schema) as holder:
            holder.execute("insert into public.t_deferred (x) values (42)")
            holder.execute("lock table public.t_deferred in exclusive mode")
            started = time.monotonic()
            assert_problem(_sql(client, mint(ADMIN_A), "locked"), 503, "unavailable")
            assert time.monotonic() - started < 30
            holder.rollback()


class TestOtherErrors:
    def test_an_unhandled_exception_is_500_without_internals(self, client: TestClient) -> None:
        body = assert_problem(client.post("/api/v1/_test/boom"), 500, "internal")
        assert "secret" not in str(body) and "postgres" not in str(body)

    def test_an_invalid_body_is_422_naming_the_fields(self, client: TestClient) -> None:
        body = assert_problem(client.post("/api/v1/_test/body", json={"name": 1}), 422, "invalid")
        assert body["detail"] == "amount, name"

    def test_unknown_route_and_method_are_problems_too(self, client: TestClient) -> None:
        assert_problem(client.get("/api/v1/nada"), 404, "not_found")
        assert_problem(client.post("/api/v1/me"), 405, "method_not_allowed")

    def test_an_unreachable_key_set_is_503_not_401(self, settings: Settings, mint: Mint) -> None:
        # The project URL cannot be reached: an infrastructure failure must not log the user out.
        down = settings.model_copy(update={"supabase_url": "http://127.0.0.1:9"})
        with TestClient(
            create_app(settings=down, db=Database(settings.database_url)), raise_server_exceptions=False
        ) as c:
            assert_problem(c.get("/api/v1/me", headers=auth(mint(ADMIN_A))), 503, "unavailable")

    def test_a_caller_without_organization_does_not_touch_the_database(self, settings: Settings) -> None:
        db = Database("postgresql://nobody@127.0.0.1:9/none")  # any connection attempt would fail
        caller = Caller(user_id=uuid.uuid4(), email=None, org_id=None, org_role=None, claims={})
        with pytest.raises(ApiProblem) as e, db.member_tx(caller):
            pass
        assert e.value.code == "no_membership"
