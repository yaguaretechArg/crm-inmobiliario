"""Leads: the list and its filters, the record, and creating one (with its first note)."""

import itertools
import uuid
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from crm_api.routes import leads as leads_route

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_A, ADMIN_B, AGENT_A, LEFT_A, Mint, auth


def _ids(client: TestClient, token: str, **params: str) -> list[str]:
    r = client.get("/api/v1/leads", params=params, headers=auth(token))
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    for row in rows:
        assert_schema(row, "Lead")
    return [row["id"] for row in rows]


_phones = itertools.count(1)


def _new_client(client: TestClient, token: str) -> str:
    """A client of its own: tests that create leads must not change the seeded clients other tests count.

    Phones +595 971 000 0NN: no seeded phone or searched digits ("555 101", "982 000") appear in them.
    """
    phone = f"+595 971 {next(_phones):06d}"
    r = client.post("/api/v1/clients", json={"name": "Consulta Nueva", "phone": phone}, headers=auth(token))
    assert r.status_code == 201, r.text
    client_id: str = r.json()["id"]
    return client_id


def _stage_id(client: TestClient, token: str, position: int) -> str:
    stage_id: str = client.get("/api/v1/stages", headers=auth(token)).json()[position]["id"]
    return stage_id


class TestList:
    def test_each_organization_sees_only_its_leads(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        a, b = set(_ids(client, mint(AGENT_A))), set(_ids(client, mint(ADMIN_B)))
        assert {crm["lead_marcos_lot"], crm["lead_lucia_dev"], crm["lead_marcos_won"]} <= a
        assert crm["lead_b"] in b and not a & b

    def test_filters_by_stage_agent_unassigned_and_channel(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        contacted = _ids(client, token, stage_id=_stage_id(client, token, 1))
        assert crm["lead_marcos_lot"] in contacted and crm["lead_lucia_dev"] not in contacted
        unassigned = _ids(client, token, agent_id="none")
        assert crm["lead_lucia_dev"] in unassigned and crm["lead_marcos_lot"] not in unassigned
        assert crm["lead_marcos_lot"] in _ids(client, token, agent_id=str(AGENT_A))
        assert crm["lead_marcos_won"] not in _ids(client, token, agent_id=str(AGENT_A))
        assert crm["lead_marcos_lot"] in _ids(client, token, channel="whatsapp")
        assert crm["lead_lucia_dev"] not in _ids(client, token, channel="whatsapp")

    def test_a_development_includes_the_leads_on_its_units(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        by_dev = _ids(client, token, development_id=crm["dev_a"])
        assert {crm["lead_marcos_lot"], crm["lead_lucia_dev"]} <= set(by_dev)
        assert crm["lead_marcos_won"] not in by_dev  # a resale outside the development
        assert _ids(client, token, unit_id=crm["unit_a_lot"]) == [crm["lead_marcos_lot"]]

    def test_search_by_client_name_or_phone(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        token = mint(ADMIN_A)
        assert set(_ids(client, token, q="benítez")) >= {crm["lead_marcos_lot"], crm["lead_marcos_won"]}
        # Case and accents are ignored, like the client search.
        assert set(_ids(client, token, q="BENITEZ")) == set(_ids(client, token, q="benítez"))
        assert crm["lead_lucia_dev"] in _ids(client, token, q="lucia")
        assert _ids(client, token, q="\uff05") == []  # full-width percent folds to "%", still literal
        assert crm["lead_lucia_dev"] in _ids(client, token, q="982 000")

    def test_a_search_with_nul_or_too_long_is_422(self, client: TestClient, mint: Mint) -> None:
        token = mint(ADMIN_A)
        nul = client.get("/api/v1/leads", params={"q": "be\u0000"}, headers=auth(token))
        assert assert_problem(nul, 422, "invalid")["title"] == "Búsqueda: tiene un carácter inválido"
        assert_problem(client.get("/api/v1/leads", params={"q": "b" * 201}, headers=auth(token)), 422, "invalid")
        assert _ids(client, token, q="b" * 200) == []

    def test_an_id_filter_that_is_not_an_id_matches_nothing(self, client: TestClient, mint: Mint) -> None:
        token = mint(ADMIN_A)
        for key in ("stage_id", "agent_id", "development_id", "unit_id"):
            assert _ids(client, token, **{key: "org-solari:st-new"}) == []
        assert_problem(client.get("/api/v1/leads", params={"channel": "fax"}, headers=auth(token)), 422, "invalid")


@pytest.fixture(scope="class")
def dated(app_client: TestClient, mint: Mint, schema: str) -> dict[str, str]:
    """Three leads of their own, created in 2001 (no other lead is that old), around one day in -03:00."""
    ids = {name: _new_lead(app_client, mint, None) for name in ("night_before", "first_second", "next_day")}
    when = {
        "night_before": "2001-03-01T02:59:59Z",  # 23:59:59 of the 28th in -03:00
        "first_second": "2001-03-01T03:00:00Z",  # 00:00 of the 1st in -03:00
        "next_day": "2001-03-02T03:00:00Z",  # 00:00 of the 2nd: the first moment outside the day
    }
    with psycopg.connect(schema, autocommit=True) as conn:
        for name, moment in when.items():
            conn.execute("update leads set created_at = %s where id = %s", (moment, ids[name]))
    return ids


class TestPeriod:
    """created_from (inclusive) and created_to (exclusive), moments with their zone (contract 0.4.1)."""

    def test_a_day_in_the_browsers_zone_includes_its_start_and_excludes_its_end(
        self, client: TestClient, mint: Mint, dated: dict[str, str]
    ) -> None:
        token = mint(AGENT_A)
        day = {"created_from": "2001-03-01T00:00:00-03:00", "created_to": "2001-03-02T00:00:00-03:00"}
        assert _ids(client, token, **day) == [dated["first_second"]]
        # The same moments written in UTC, with an offset ahead of UTC (the + is sent encoded) or with fractions.
        assert _ids(client, token, created_from="2001-03-01T03:00Z", created_to="2001-03-02T03:00:00Z") == [
            dated["first_second"]
        ]
        assert _ids(client, token, created_from="2001-03-01T06:00:00+03:00", created_to="2001-03-02T03:00:00.000Z") == [
            dated["first_second"]
        ]

    def test_only_one_limit_and_combined_with_other_filters(
        self, client: TestClient, mint: Mint, dated: dict[str, str], crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        before = set(_ids(client, token, created_to="2001-03-01T00:00:00-03:00"))
        assert before == {dated["night_before"]}
        since = set(_ids(client, token, created_from="2001-03-02T00:00:00-03:00"))
        assert dated["next_day"] in since and crm["lead_marcos_lot"] in since and dated["first_second"] not in since
        assert _ids(client, token, created_to="2001-03-03T00:00:00Z", channel="whatsapp") == []
        assert set(_ids(client, token, created_to="2001-03-03T00:00:00Z", channel="web")) == set(dated.values())
        # An empty period (from = to) has no leads; it is not an error.
        assert _ids(client, token, created_from="2001-03-01T03:00:00Z", created_to="2001-03-01T03:00:00Z") == []
        # Far years are accepted, in the mock too (where a year from 0 to 99 must not become 1900 + year).
        assert _ids(client, token, created_to="0050-06-01T00:00:00Z") == []
        assert set(dated.values()) <= set(_ids(client, token, created_from="0050-06-01T00:00:00Z"))
        assert _ids(client, token, created_from="9999-12-31T23:59:59-03:00") == []

    @pytest.mark.parametrize(
        "value",
        [
            "2001-03-01",  # a date without time
            "2001-03-01T00:00:00",  # without zone: it would be counted in UTC
            "",
            "   ",
            "2001-03-01 00:00:00-03:00",  # a space instead of T (also what an unencoded + becomes)
            "2001-03-01T00:00:00 03:00",
            "2001-02-30T00:00:00Z",  # a day that does not exist
            "2001-03-01T24:00:00Z",
            "2001-03-01T00:00:00+24:00",
            "2001-03-01T00:00:00+03:60",
            "2001-03-01T00:00:00.1234567Z",  # more than microseconds
            "2001-03-01T00:00:00Z\n",
            "2001-03-01T00:00:00Z\u0000",
            "1" * 5000,
        ],
    )
    def test_a_moment_without_zone_or_malformed_is_422(self, client: TestClient, mint: Mint, value: str) -> None:
        token = mint(ADMIN_A)
        for key, label in (("created_from", "Desde"), ("created_to", "Hasta")):
            r = client.get("/api/v1/leads", params={key: value}, headers=auth(token))
            problem = assert_problem(r, 422, "invalid")
            assert problem["title"] == f"{label}: usá fecha, hora y zona (por ejemplo 2026-12-01T00:00:00-03:00)"
            assert problem["detail"] == key

    def test_a_period_that_ends_before_it_starts_is_422(self, client: TestClient, mint: Mint) -> None:
        r = client.get(
            "/api/v1/leads",
            params={"created_from": "2001-03-02T00:00:00-03:00", "created_to": "2001-03-01T00:00:00-03:00"},
            headers=auth(mint(ADMIN_A)),
        )
        problem = assert_problem(r, 422, "invalid")
        assert (problem["title"], problem["detail"]) == ("El período termina antes de empezar", "created_to")


class TestGet:
    def test_the_lead_with_its_client_property_and_agent(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        lot = client.get(f"/api/v1/leads/{crm['lead_marcos_lot']}", headers=auth(mint(AGENT_A))).json()
        assert_schema(lot, "Lead")
        assert lot["client"]["name"] == "Marcos Benítez"
        assert lot["property"] == {"kind": "unit", "id": crm["unit_a_lot"], "label": "Lote 1"}
        assert lot["assigned_agent"] == {
            "id": str(AGENT_A),
            "name": "Agente Alfa",
            "role": "agent",
            "avatar_path": None,
        }
        dev = client.get(f"/api/v1/leads/{crm['lead_lucia_dev']}", headers=auth(mint(AGENT_A))).json()
        assert dev["property"] == {"kind": "development", "id": crm["dev_a"], "label": "Barrio Río"}
        assert dev["assigned_agent"] is None

    def test_another_organizations_lead_or_a_malformed_id_is_404(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        assert_problem(client.get(f"/api/v1/leads/{crm['lead_b']}", headers=auth(mint(ADMIN_A))), 404, "not_found")
        assert_problem(client.get("/api/v1/leads/lead-1", headers=auth(mint(ADMIN_A))), 404, "not_found")


class TestCreate:
    def test_an_agents_lead_is_theirs_and_starts_in_the_first_stage(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(AGENT_A)
        body = {
            "client_id": _new_client(client, token),
            "channel": "instagram",
            "operation": "compra",
            "assigned_agent_id": str(ADMIN_A),
        }
        r = client.post("/api/v1/leads", json=body, headers=auth(token))
        assert r.status_code == 201, r.text
        assert_schema(r.json(), "Lead")
        assert r.json()["assigned_agent"]["id"] == str(AGENT_A)
        assert r.json()["stage_id"] == _stage_id(client, token, 0)
        assert (r.json()["created_via"], r.json()["last_interaction_at"]) == ("formulario", None)

    def test_the_first_note_is_its_first_interaction(
        self, client: TestClient, mint: Mint, crm: dict[str, str], schema: str
    ) -> None:
        token = mint(AGENT_A)
        body = {
            "client_id": _new_client(client, token),
            "channel": "web",
            "operation": "compra",
            "note": "  Vio el reel del lago  ",
        }
        r = client.post("/api/v1/leads", json=body, headers=auth(token))
        assert r.status_code == 201, r.text
        assert r.json()["last_interaction_at"] is not None
        with psycopg.connect(schema) as conn:
            rows = conn.execute(
                "select t.key, i.body, i.author_id from interactions i join interaction_types t on t.id = i.type_id where i.lead_id = %s",
                (r.json()["id"],),
            ).fetchall()
        assert rows == [("nota", "Vio el reel del lago", AGENT_A)]

    def test_an_admin_assigns_and_picks_the_property(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        token = mint(ADMIN_A)
        body = {
            "client_id": _new_client(client, token), "unit_id": crm["unit_a_resale"], "channel": "referido",
            "operation": "compra", "assigned_agent_id": str(AGENT_A), "created_via": "ia",
        }  # fmt: skip
        r = client.post("/api/v1/leads", json=body, headers=auth(token))
        assert r.status_code == 201, r.text
        assert (r.json()["assigned_agent"]["id"], r.json()["property"]["label"], r.json()["created_via"]) == (
            str(AGENT_A), "Casa reventa", "ia",
        )  # fmt: skip

    def test_another_organizations_client_or_property_is_404(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        base = {"client_id": crm["marcos"], "channel": "web", "operation": "compra"}
        assert_problem(
            client.post("/api/v1/leads", json={**base, "client_id": crm["marcos_b"]}, headers=auth(token)),
            404,
            "not_found",
        )
        assert_problem(
            client.post("/api/v1/leads", json={**base, "unit_id": crm["unit_b"]}, headers=auth(token)), 404, "not_found"
        )
        assert_problem(
            client.post("/api/v1/leads", json={**base, "development_id": crm["dev_b"]}, headers=auth(token)),
            404,
            "not_found",
        )
        assert_problem(
            client.post("/api/v1/leads", json={**base, "unit_id": "unit-2451"}, headers=auth(token)), 404, "not_found"
        )

    def test_an_invalid_stage_or_agent_is_422(
        self, client: TestClient, mint: Mint, crm: dict[str, str], schema: str
    ) -> None:
        token = mint(ADMIN_A)
        base = {"client_id": crm["marcos"], "channel": "web", "operation": "compra"}
        other_stage = _stage_id(client, mint(ADMIN_B), 0)
        assert (
            assert_problem(
                client.post("/api/v1/leads", json={**base, "stage_id": other_stage}, headers=auth(token)),
                422,
                "invalid",
            )["title"]
            == "Etapa inválida"
        )
        assert_problem(
            client.post("/api/v1/leads", json={**base, "assigned_agent_id": str(ADMIN_B)}, headers=auth(token)),
            422,
            "invalid",
        )
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("update memberships set active = false where user_id = %s", (LEFT_A,))
            try:
                left = client.post(
                    "/api/v1/leads", json={**base, "assigned_agent_id": str(LEFT_A)}, headers=auth(token)
                )
            finally:
                conn.execute("update memberships set active = true where user_id = %s", (LEFT_A,))
        assert assert_problem(left, 422, "invalid")["title"].startswith("Asesor inválido")

    def test_a_unit_and_a_development_must_match(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        token = mint(ADMIN_A)
        base = {"client_id": _new_client(client, token), "channel": "web", "operation": "compra"}
        other = client.post(
            "/api/v1/leads",
            json={**base, "unit_id": crm["unit_a_resale"], "development_id": crm["dev_a"]},
            headers=auth(token),
        )  # a resale is not in any development
        assert assert_problem(other, 422, "invalid")["title"] == "La unidad no es de ese desarrollo"
        same = client.post(
            "/api/v1/leads",
            json={**base, "unit_id": crm["unit_a_lot"], "development_id": crm["dev_a"]},
            headers=auth(token),
        )
        assert same.status_code == 201, same.text
        assert same.json()["property"]["label"] == "Lote 1"

    def test_an_agent_sending_any_assignee_still_gets_the_lead(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(AGENT_A)
        body = {
            "client_id": _new_client(client, token),
            "channel": "web",
            "operation": "compra",
            "assigned_agent_id": "x",
        }
        r = client.post("/api/v1/leads", json=body, headers=auth(token))
        assert r.status_code == 201, r.text
        assert r.json()["assigned_agent"]["id"] == str(AGENT_A)
        admin = client.post("/api/v1/leads", json=body, headers=auth(mint(ADMIN_A)))
        assert assert_problem(admin, 422, "invalid")["title"] == "Asesor inválido"

    def test_a_note_with_nul_or_too_long_is_422_and_nothing_is_saved(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        token = mint(AGENT_A)
        client_id = _new_client(client, token)
        base = {"client_id": client_id, "channel": "web", "operation": "compra"}
        nul = client.post("/api/v1/leads", json={**base, "note": "Vio\u0000 el lago"}, headers=auth(token))
        assert assert_problem(nul, 422, "invalid")["title"] == "Nota: tiene un carácter inválido"
        long = client.post("/api/v1/leads", json={**base, "note": "x" * 5001}, headers=auth(token))
        assert assert_problem(long, 422, "invalid")["title"] == "Nota: hasta 5000 caracteres"
        assert client.post("/api/v1/leads", json={**base, "note": "x" * 5000}, headers=auth(token)).status_code == 201
        with psycopg.connect(schema) as conn:
            count = conn.execute("select count(*) from leads where client_id = %s", (client_id,)).fetchone()
        assert count == (1,)


def _new_lead(client: TestClient, mint: Mint, agent: uuid.UUID | None, **fields: str) -> str:
    """A lead of its own, created by the admin and assigned to `agent`."""
    token = mint(ADMIN_A)
    body: dict[str, Any] = {"client_id": _new_client(client, token), "channel": "web", "operation": "compra", **fields}
    body["assigned_agent_id"] = str(agent) if agent else None
    r = client.post("/api/v1/leads", json=body, headers=auth(token))
    assert r.status_code == 201, r.text
    lead_id: str = r.json()["id"]
    return lead_id


def _patch(client: TestClient, token: str, lead_id: str, body: dict[str, Any]) -> Any:
    return client.patch(f"/api/v1/leads/{lead_id}", json=body, headers=auth(token))


def _history(schema: str, lead_id: str, key: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(schema) as conn:
        return conn.execute(
            """
            select i.details, i.author_id from interactions i join interaction_types t on t.id = i.type_id
            where i.lead_id = %s and t.key = %s order by i.created_at, i.id
            """,
            (lead_id, key),
        ).fetchall()


class TestUpdate:
    def test_the_assigned_agent_moves_the_stage_and_edits_channel_and_operation(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        stage = _stage_id(client, token, 2)
        r = _patch(client, token, lead, {"stage_id": stage, "channel": "referido", "operation": "alquiler"})
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "Lead")
        assert (r.json()["stage_id"], r.json()["channel"], r.json()["operation"]) == (stage, "referido", "alquiler")
        [(details, author)] = _history(schema, lead, "cambio_etapa")
        assert (details["to_stage_id"], author) == (stage, AGENT_A)

    def test_an_agent_cannot_edit_someone_elses_or_an_unassigned_lead(self, client: TestClient, mint: Mint) -> None:
        token = mint(AGENT_A)
        for lead in (_new_lead(client, mint, LEFT_A), _new_lead(client, mint, None)):
            for body in ({"channel": "otro"}, {}):
                r = _patch(client, token, lead, body)
                assert assert_problem(r, 403, "forbidden")["title"] == "Solo podés editar los leads que tenés asignados"
            assert client.get(f"/api/v1/leads/{lead}", headers=auth(token)).json()["channel"] == "web"

    def test_only_an_admin_reassigns_and_the_change_is_in_the_history(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        agent = mint(AGENT_A)
        for value in (str(LEFT_A), "x", None):
            r = _patch(client, agent, lead, {"assigned_agent_id": value})
            assert assert_problem(r, 403, "forbidden")["title"] == "Solo un admin puede reasignar leads"
        assert _patch(client, agent, lead, {"assigned_agent_id": str(AGENT_A), "channel": "otro"}).status_code == 200
        assert _history(schema, lead, "reasignacion") == []  # the same agent is not a change

        admin = mint(ADMIN_A)
        before = client.get(f"/api/v1/leads/{lead}", headers=auth(admin)).json()["last_interaction_at"]
        r = _patch(client, admin, lead, {"assigned_agent_id": str(LEFT_A)})
        assert r.status_code == 200, r.text
        assert r.json()["assigned_agent"] == {
            "id": str(LEFT_A),
            "name": "Ya No Está",
            "role": "agent",
            "avatar_path": None,
        }
        assert r.json()["last_interaction_at"] == before  # reassigning is not contact with the client
        assert _patch(client, admin, lead, {"assigned_agent_id": None}).json()["assigned_agent"] is None
        assert _history(schema, lead, "reasignacion") == [
            (
                {
                    "from_agent": {"id": str(AGENT_A), "name": "Agente Alfa"},
                    "to_agent": {"id": str(LEFT_A), "name": "Ya No Está"},
                },
                ADMIN_A,
            ),
            ({"from_agent": {"id": str(LEFT_A), "name": "Ya No Está"}, "to_agent": None}, ADMIN_A),
        ]

    def test_after_a_reassignment_the_new_agent_edits_and_the_old_one_cannot(
        self, client: TestClient, mint: Mint
    ) -> None:
        lead = _new_lead(client, mint, LEFT_A)
        assert _patch(client, mint(AGENT_A), lead, {"channel": "otro"}).status_code == 403
        assert _patch(client, mint(ADMIN_A), lead, {"assigned_agent_id": str(AGENT_A)}).status_code == 200
        assert _patch(client, mint(AGENT_A), lead, {"channel": "otro"}).status_code == 200
        assert _patch(client, mint(LEFT_A), lead, {"channel": "web"}).status_code == 403

    def test_an_invalid_agent_or_someone_who_left_is_422(self, client: TestClient, mint: Mint, schema: str) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        admin = mint(ADMIN_A)
        assert (
            assert_problem(_patch(client, admin, lead, {"assigned_agent_id": "x"}), 422, "invalid")["title"]
            == "Asesor inválido"
        )
        assert_problem(_patch(client, admin, lead, {"assigned_agent_id": str(ADMIN_B)}), 422, "invalid")
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("update memberships set active = false where user_id = %s", (LEFT_A,))
            try:
                left = _patch(client, admin, lead, {"assigned_agent_id": str(LEFT_A)})
            finally:
                conn.execute("update memberships set active = true where user_id = %s", (LEFT_A,))
        assert assert_problem(left, 422, "invalid")["title"].startswith("Asesor inválido")
        assert _history(schema, lead, "reasignacion") == []

    def test_another_organizations_lead_or_a_malformed_id_is_404(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        for token in (mint(ADMIN_A), mint(AGENT_A)):  # 404, not 403: the lead does not exist for them
            assert_problem(_patch(client, token, crm["lead_b"], {"channel": "otro"}), 404, "not_found")
            assert_problem(_patch(client, token, "lead-1", {"channel": "otro"}), 404, "not_found")

    def test_an_invalid_stage_channel_or_operation_is_422(self, client: TestClient, mint: Mint) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        other = _stage_id(client, mint(ADMIN_B), 1)
        for body, title in (
            ({"stage_id": other}, "Etapa inválida"),
            ({"stage_id": "x"}, "Etapa inválida"),
            ({"stage_id": None}, "Elegí una etapa"),
            ({"channel": None}, "Elegí el canal y la operación"),
            ({"operation": None}, "Elegí el canal y la operación"),
            ({"channel": "fax"}, "Revisá los datos enviados"),
        ):
            assert assert_problem(_patch(client, token, lead, body), 422, "invalid")["title"] == title

    def test_the_property_checks_the_values_the_lead_ends_up_with(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A, development_id=crm["dev_a"])
        # A unit alone replaces the development, as in the new-lead form.
        r = _patch(client, token, lead, {"unit_id": crm["unit_a_resale"]})
        assert r.json()["property"]["label"] == "Casa reventa"
        # The resale is in no development: adding one is 422.
        bad = _patch(client, token, lead, {"development_id": crm["dev_a"]})
        assert assert_problem(bad, 422, "invalid")["title"] == "La unidad no es de ese desarrollo"
        # A unit of the development, sent with it, is fine.
        ok = _patch(client, token, lead, {"unit_id": crm["unit_a_lot"], "development_id": crm["dev_a"]})
        assert ok.status_code == 200 and ok.json()["property"]["label"] == "Lote 1"
        assert lead in _ids(client, token, development_id=crm["dev_a"])
        # Back to the development only.
        back = _patch(client, token, lead, {"unit_id": None})
        assert back.json()["property"] == {"kind": "development", "id": crm["dev_a"], "label": "Barrio Río"}
        for body in ({"unit_id": crm["unit_b"]}, {"development_id": crm["dev_b"]}, {"unit_id": "unit-2451"}):
            assert_problem(_patch(client, token, lead, body), 404, "not_found")

    def test_reassigned_while_the_agent_was_editing_is_403_and_nothing_changes(
        self, client: TestClient, mint: Mint, schema: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        stage = _stage_id(client, token, 3)
        real_stage = leads_route._stage

        def reassigned_meanwhile(conn: Any, raw: str) -> Any:
            # Runs after the route read the lead as the agent's and before its update.
            with psycopg.connect(schema, autocommit=True) as other:
                other.execute("update leads set assigned_agent_id = %s where id = %s", (LEFT_A, lead))
            return real_stage(conn, raw)

        monkeypatch.setattr(leads_route, "_stage", reassigned_meanwhile)
        r = _patch(client, token, lead, {"stage_id": stage})
        assert assert_problem(r, 403, "forbidden")["title"] == "Solo podés editar los leads que tenés asignados"
        assert client.get(f"/api/v1/leads/{lead}", headers=auth(token)).json()["stage_id"] != stage


LOST = 6  # «Perdido», the stage of kind `lost` in every new organization
WON = 5  # «Cerrado», kind `won`


class TestLostReason:
    def test_moving_to_lost_keeps_the_reason_on_the_lead_and_in_the_history(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        lost = _stage_id(client, token, LOST)
        r = _patch(client, token, lead, {"stage_id": lost, "lost_reason": "  No le dieron el crédito  "})
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "Lead")
        assert (r.json()["stage_id"], r.json()["lost_reason"]) == (lost, "No le dieron el crédito")
        [(details, _author)] = _history(schema, lead, "cambio_etapa")
        assert details == {
            "from_stage_id": _stage_id(client, token, 0),
            "to_stage_id": lost,
            "lost_reason": "No le dieron el crédito",
        }

    def test_reopening_drops_the_reason_and_the_history_keeps_each_loss(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        lost, open_ = _stage_id(client, token, LOST), _stage_id(client, token, 1)
        assert _patch(client, token, lead, {"stage_id": lost, "lost_reason": "Compró en otro lado"}).status_code == 200
        reopened = _patch(client, token, lead, {"stage_id": open_})
        assert reopened.status_code == 200 and reopened.json()["lost_reason"] is None
        assert _patch(client, token, lead, {"stage_id": lost, "lost_reason": "Se mudó"}).status_code == 200
        reasons = [d.get("lost_reason") for d, _ in _history(schema, lead, "cambio_etapa")]
        assert reasons == ["Compró en otro lado", None, "Se mudó"]

    def test_the_reason_can_be_edited_while_the_lead_is_lost_without_a_new_stage_change(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        _patch(client, token, lead, {"stage_id": _stage_id(client, token, LOST), "lost_reason": "Precio"})
        edited = _patch(client, token, lead, {"lost_reason": "Precio y ubicación"})
        assert edited.status_code == 200 and edited.json()["lost_reason"] == "Precio y ubicación"
        cleared = _patch(client, token, lead, {"lost_reason": "   "})  # blank is null
        assert cleared.status_code == 200 and cleared.json()["lost_reason"] is None
        assert len(_history(schema, lead, "cambio_etapa")) == 1  # only the move to lost is in the history

    @pytest.mark.parametrize("stage", [None, 1, WON])  # unchanged (first stage), open, won
    def test_a_reason_for_a_lead_that_is_not_lost_is_422_and_nothing_changes(
        self, client: TestClient, mint: Mint, stage: int | None
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        body: dict[str, Any] = {"lost_reason": "Precio"}
        if stage is not None:
            body["stage_id"] = _stage_id(client, token, stage)
        r = _patch(client, token, lead, body)
        assert assert_problem(r, 422, "invalid")["title"] == "El motivo es solo para leads perdidos"
        after = client.get(f"/api/v1/leads/{lead}", headers=auth(token)).json()
        assert (after["stage_id"], after["lost_reason"]) == (_stage_id(client, token, 0), None)
        # A null reason is fine anywhere: it says there is none.
        assert _patch(client, token, lead, {"lost_reason": None}).status_code == 200

    @pytest.mark.parametrize(
        ("reason", "title"),
        [
            ("Caro\u0000", "Motivo: tiene un carácter inválido"),
            ("x" * 501, "Motivo: hasta 500 caracteres"),
        ],
    )
    def test_a_reason_that_cannot_be_stored_is_422(
        self, client: TestClient, mint: Mint, reason: str, title: str
    ) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        r = _patch(client, token, lead, {"stage_id": _stage_id(client, token, LOST), "lost_reason": reason})
        assert assert_problem(r, 422, "invalid")["title"] == title
        assert client.get(f"/api/v1/leads/{lead}", headers=auth(token)).json()["stage_id"] == _stage_id(
            client, token, 0
        )

    def test_the_longest_reason_and_a_lone_surrogate(self, client: TestClient, mint: Mint) -> None:
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(AGENT_A)
        lost = _stage_id(client, token, LOST)
        longest = _patch(client, token, lead, {"stage_id": lost, "lost_reason": "\U0001f600" * 500})  # code points
        assert longest.status_code == 200 and len(longest.json()["lost_reason"]) == 500
        # JSON accepts "\ud800" but psycopg cannot encode it to UTF-8 (sent raw: httpx cannot either).
        r = client.patch(
            f"/api/v1/leads/{lead}",
            content='{"lost_reason": "x\\ud800"}',
            headers={**auth(token), "Content-Type": "application/json"},
        )
        assert assert_problem(r, 422, "invalid")["title"] == "Motivo: tiene un carácter inválido"

    def test_an_agent_cannot_give_a_reason_on_someone_elses_lead(self, client: TestClient, mint: Mint) -> None:
        lead = _new_lead(client, mint, LEFT_A)
        token = mint(AGENT_A)
        r = _patch(client, token, lead, {"stage_id": _stage_id(client, token, LOST), "lost_reason": "Precio"})
        assert_problem(r, 403, "forbidden")
