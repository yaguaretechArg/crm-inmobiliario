"""Interactions: types as data, the history of a lead and of a client, and logging what happened."""

import itertools
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from crm_api.routes import interactions as interactions_route

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_A, ADMIN_B, AGENT_A, LEFT_A, Mint, auth

_phones = itertools.count(1)
NOT_YOURS = "Solo podés registrar interacciones en los leads que tenés asignados"

# A development and a unit of these tests only: the shared ones are counted by other tests.
HIST_DEV = "10000000-0000-0000-0000-0000000000c9"
HIST_UNIT = "20000000-0000-0000-0000-0000000000c9"


@pytest.fixture(scope="module")
def history_property(schema: str, crm: dict[str, str]) -> None:
    with psycopg.connect(schema, autocommit=True) as conn:
        conn.execute(
            "insert into developments (id, org_id, name, city)"
            " select %s::uuid, id, 'Barrio Historial', 'Villa Historial' from organizations where slug = 'alfa'",
            (HIST_DEV,),
        )
        conn.execute(
            "insert into units (id, org_id, development_id, code, title, kind, operation, status, city)"
            " select %s::uuid, id, %s::uuid, 'H-1', 'Lote del historial', 'lote', 'venta', 'disponible',"
            " 'Villa Historial'"
            " from organizations where slug = 'alfa'",
            (HIST_UNIT, HIST_DEV),
        )


def _types(client: TestClient, token: str) -> dict[str, str]:
    r = client.get("/api/v1/interaction-types", headers=auth(token))
    assert r.status_code == 200, r.text
    return {t["key"]: t["id"] for t in r.json()}


def _new_lead(client: TestClient, mint: Mint, agent: uuid.UUID | None, **fields: Any) -> dict[str, Any]:
    """A client and a lead of their own (phones +595 976 …: nobody else searches them)."""
    token = mint(ADMIN_A)
    c = client.post(
        "/api/v1/clients", json={"name": "Historial", "phone": f"+595 976 {next(_phones):06d}"}, headers=auth(token)
    )
    assert c.status_code == 201, c.text
    body = {"client_id": c.json()["id"], "channel": "web", "operation": "compra", **fields}
    body["assigned_agent_id"] = str(agent) if agent else None
    r = client.post("/api/v1/leads", json=body, headers=auth(token))
    assert r.status_code == 201, r.text
    lead: dict[str, Any] = r.json()
    return lead


def _post(client: TestClient, token: str, lead_id: str, body: dict[str, Any]) -> Any:
    return client.post(f"/api/v1/leads/{lead_id}/interactions", json=body, headers=auth(token))


class TestTypes:
    def test_the_organizations_types_in_order_with_the_system_ones_marked(self, client: TestClient, mint: Mint) -> None:
        r = client.get("/api/v1/interaction-types", headers=auth(mint(AGENT_A)))
        for t in r.json():
            assert_schema(t, "InteractionType")
        keys = [t["key"] for t in r.json()]
        assert keys == [
            "nota",
            "llamada",
            "mensaje",
            "visita",
            "presupuesto",
            "financiacion",
            "oferta",
            "cambio_etapa",
            "reasignacion",
        ]
        assert [t["key"] for t in r.json() if t["system"]] == ["cambio_etapa", "reasignacion"]
        other = _types(client, mint(ADMIN_B))
        assert not set(other.values()) & {t["id"] for t in r.json()}

    def test_a_type_added_to_the_organization_is_usable_without_code(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute(
                "insert into interaction_types (org_id, key, name, position, fields) "
                "select id, 'audio', 'Audio de WhatsApp', 9, 'none' from organizations where slug = 'alfa'"
            )
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        r = _post(client, token, lead["id"], {"type_id": _types(client, token)["audio"], "body": "Mandó un audio"})
        assert r.status_code == 201, r.text
        assert r.json()["type"]["name"] == "Audio de WhatsApp"


class TestCreate:
    def test_the_assigned_agent_logs_a_call_as_its_author_and_it_moves_the_last_contact(
        self, client: TestClient, mint: Mint
    ) -> None:
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        assert lead["last_interaction_at"] is None
        r = _post(client, token, lead["id"], {"type_id": _types(client, token)["llamada"], "body": "  Pide fotos  "})
        assert r.status_code == 201, r.text
        assert_schema(r.json(), "Interaction")
        got = r.json()
        assert (got["body"], got["details"], got["type"]["key"], got["lead_label"]) == (
            "Pide fotos",
            {},
            "llamada",
            None,
        )
        assert got["author"] == {"id": str(AGENT_A), "name": "Agente Alfa", "role": "agent", "avatar_path": None}
        after = client.get(f"/api/v1/leads/{lead['id']}", headers=auth(token)).json()
        assert after["last_interaction_at"] == got["occurred_at"]

    def test_a_quote_and_a_financing_plan_keep_their_details_clean(self, client: TestClient, mint: Mint) -> None:
        token = mint(AGENT_A)
        types = _types(client, token)
        lead = _new_lead(client, mint, AGENT_A)
        quote = _post(
            client,
            token,
            lead["id"],
            {"type_id": types["presupuesto"], "details": {"amount": 198000, "currency": "USD", "extra": 1}},
        )
        assert quote.status_code == 201, quote.text
        assert quote.json()["details"] == {"amount": 198000, "currency": "USD"}
        plan = {
            "plan_name": "  30 + 36  ",
            "down_payment": 30000,
            "installments": 36.4,
            "installment": 4500,
            "currency": "USD",
        }
        financing = _post(client, token, lead["id"], {"type_id": types["financiacion"], "details": plan})
        assert financing.status_code == 201, financing.text
        assert financing.json()["details"] == {
            "plan_name": "30 + 36",
            "down_payment": 30000,
            "installments": 36,
            "installment": 4500,
            "currency": "USD",
        }

    @pytest.mark.parametrize(
        ("key", "body", "title"),
        [
            ("presupuesto", {"details": {"amount": 1000}}, "Elegí la moneda"),
            ("oferta", {"details": {"currency": "USD"}}, "Cargá un monto mayor a cero"),
            ("presupuesto", {"details": {"amount": 0, "currency": "PYG"}}, "Cargá un monto mayor a cero"),
            ("presupuesto", {"details": {"amount": "100", "currency": "USD"}}, "Cargá un monto mayor a cero"),
            (
                "financiacion",
                {"details": {"down_payment": 1, "currency": "USD"}},
                "Completá anticipo, cantidad de cuotas y valor de la cuota",
            ),
            ("llamada", {"body": "   "}, "Escribí qué pasó"),
            ("nota", {"body": "x", "occurred_at": "2099-01-01T00:00:00Z"}, "La fecha no puede ser futura"),
        ],
    )
    def test_the_rules_of_each_type_answer_422_with_their_message(
        self, client: TestClient, mint: Mint, key: str, body: dict[str, Any], title: str
    ) -> None:
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        r = _post(client, token, lead["id"], {"type_id": _types(client, token)[key], **body})
        assert assert_problem(r, 422, "invalid")["title"] == title

    def test_an_older_interaction_does_not_move_the_last_contact_back(self, client: TestClient, mint: Mint) -> None:
        token = mint(AGENT_A)
        nota = _types(client, token)["nota"]
        lead = _new_lead(client, mint, AGENT_A)
        recent = _post(client, token, lead["id"], {"type_id": nota, "body": "Hoy"}).json()["occurred_at"]
        old = (datetime.now(UTC) - timedelta(days=3)).isoformat()
        assert (
            _post(client, token, lead["id"], {"type_id": nota, "body": "Antes", "occurred_at": old}).status_code == 201
        )
        assert client.get(f"/api/v1/leads/{lead['id']}", headers=auth(token)).json()["last_interaction_at"] == recent

    def test_an_agent_cannot_log_on_someone_elses_or_an_unassigned_lead_but_an_admin_can(
        self, client: TestClient, mint: Mint
    ) -> None:
        agent, admin = mint(AGENT_A), mint(ADMIN_A)
        nota = _types(client, agent)["nota"]
        for lead in (_new_lead(client, mint, LEFT_A), _new_lead(client, mint, None)):
            r = _post(client, agent, lead["id"], {"type_id": nota, "body": "x"})
            assert assert_problem(r, 403, "forbidden")["title"] == NOT_YOURS
            assert _post(client, admin, lead["id"], {"type_id": nota, "body": "Lo llamé yo"}).status_code == 201

    def test_a_system_unknown_or_foreign_type_is_422(self, client: TestClient, mint: Mint) -> None:
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        types, foreign = _types(client, token), _types(client, mint(ADMIN_B))
        for type_id in (types["cambio_etapa"], types["reasignacion"], foreign["nota"], "nota", str(uuid.uuid4())):
            r = _post(client, token, lead["id"], {"type_id": type_id, "body": "x"})
            assert assert_problem(r, 422, "invalid")["title"] == "Tipo de interacción inválido", type_id

    def test_another_organizations_or_a_malformed_lead_is_404(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        nota = _types(client, token)["nota"]
        for lead_id in (crm["lead_b"], "lead-1"):
            assert_problem(_post(client, token, lead_id, {"type_id": nota, "body": "x"}), 404, "not_found")

    @pytest.mark.parametrize(
        ("body", "title"),
        [
            ({"body": "Llamé\u0000"}, "Texto: tiene un carácter inválido"),
            ({"body": "x" * 5001}, "Texto: hasta 5000 caracteres"),
            ({"body": "x", "details": {"plan_name": "a\u0000"}}, "Los datos tienen un carácter inválido"),
            ({"body": "x", "details": {"notes": "y" * 5000}}, "Los datos de la interacción son demasiado largos"),
            ({"body": "x", "details": ["no", "es", "objeto"]}, "Revisá los datos de la interacción"),
            ({"body": "x", "occurred_at": "2026-12-01T10:00:00"}, "Revisá los datos enviados"),  # no time zone
        ],
    )
    def test_text_details_and_date_that_cannot_be_stored_are_422(
        self, client: TestClient, mint: Mint, body: dict[str, Any], title: str
    ) -> None:
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        r = _post(client, token, lead["id"], {"type_id": _types(client, token)["nota"], **body})
        assert assert_problem(r, 422, "invalid")["title"] == title

    @pytest.mark.parametrize(
        ("fields", "title"),
        [
            ('"body": "Llam\\ud800"', "Texto: tiene un carácter inválido"),
            ('"details": {"plan_name": "\\udfff"}', "Los datos tienen un carácter inválido"),
            ('"details": {"\\ud800": "x"}', "Los datos tienen un carácter inválido"),
        ],
    )
    def test_a_lone_surrogate_is_422_not_a_database_error(
        self, client: TestClient, mint: Mint, fields: str, title: str
    ) -> None:
        # JSON accepts "\ud800" but psycopg cannot encode it to UTF-8 (sent raw: httpx cannot either).
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        type_id = _types(client, token)["nota"]
        r = client.post(
            f"/api/v1/leads/{lead['id']}/interactions",
            content=f'{{"type_id": "{type_id}", {fields}}}',
            headers={**auth(token), "Content-Type": "application/json"},
        )
        assert assert_problem(r, 422, "invalid")["title"] == title

    def test_the_details_limit_counts_compact_json_bytes_like_the_mock(self, client: TestClient, mint: Mint) -> None:
        # {"notes":"y…"} is 12 bytes plus the text: 4084 fills the 4 KB exactly, 4085 goes over.
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        nota = _types(client, token)["nota"]
        fits = _post(client, token, lead["id"], {"type_id": nota, "body": "x", "details": {"notes": "y" * 4084}})
        assert fits.status_code == 201, fits.text
        over = _post(client, token, lead["id"], {"type_id": nota, "body": "x", "details": {"notes": "y" * 4085}})
        assert assert_problem(over, 422, "invalid")["title"] == "Los datos de la interacción son demasiado largos"

    def test_nan_in_the_details_is_422_not_a_database_error(self, client: TestClient, mint: Mint) -> None:
        token = mint(AGENT_A)
        lead = _new_lead(client, mint, AGENT_A)
        type_id = _types(client, token)["presupuesto"]
        raw = f'{{"type_id": "{type_id}", "details": {{"amount": NaN, "currency": "USD"}}}}'
        r = client.post(
            f"/api/v1/leads/{lead['id']}/interactions",
            content=raw,
            headers={**auth(token), "Content-Type": "application/json"},
        )
        assert assert_problem(r, 422, "invalid")["title"] == "Los datos tienen un carácter inválido"

    def test_reassigned_while_the_agent_was_logging_is_403_and_nothing_is_saved(
        self, client: TestClient, mint: Mint, schema: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        token = mint(AGENT_A)
        nota = _types(client, token)["nota"]
        lead = _new_lead(client, mint, AGENT_A)
        real = interactions_route.as_uuid
        calls = {"n": 0}

        def reassigned_meanwhile(value: str | None) -> uuid.UUID | None:
            calls["n"] += 1
            if calls["n"] == 2:  # the type's id: after the route checked the lead was the agent's
                with psycopg.connect(schema, autocommit=True) as other:
                    other.execute("update leads set assigned_agent_id = %s where id = %s", (LEFT_A, lead["id"]))
            return real(value)

        monkeypatch.setattr(interactions_route, "as_uuid", reassigned_meanwhile)
        r = _post(client, token, lead["id"], {"type_id": nota, "body": "x"})
        assert_problem(r, 403, "forbidden")
        with psycopg.connect(schema) as conn:
            count = conn.execute(
                "select count(*) from interactions i join interaction_types t on t.id = i.type_id "
                "where i.lead_id = %s and t.key = 'nota'",
                (lead["id"],),
            ).fetchone()
        assert count == (0,)


class TestHistory:
    def test_the_lead_history_newest_first_with_the_stage_change_and_seen_by_every_member(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        agent, admin = mint(AGENT_A), mint(ADMIN_A)
        types = _types(client, agent)
        lead = _new_lead(client, mint, AGENT_A)
        first = _post(
            client,
            agent,
            lead["id"],
            {
                "type_id": types["llamada"],
                "body": "Primera",
                "occurred_at": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
            },
        )
        assert first.status_code == 201, first.text
        stage = client.get("/api/v1/stages", headers=auth(agent)).json()[2]["id"]
        assert (
            client.patch(f"/api/v1/leads/{lead['id']}", json={"stage_id": stage}, headers=auth(agent)).status_code
            == 200
        )
        second = _post(client, agent, lead["id"], {"type_id": types["nota"], "body": "Última"})
        assert second.status_code == 201, second.text
        # Another agent reads it too (everyone in the organization sees every history).
        r = client.get(f"/api/v1/leads/{lead['id']}/interactions", headers=auth(mint(LEFT_A)))
        assert r.status_code == 200, r.text
        for row in r.json():
            assert_schema(row, "Interaction")
        keys = [(i["type"]["key"], i["body"]) for i in r.json()]
        assert keys == [("nota", "Última"), ("cambio_etapa", None), ("llamada", "Primera")]
        change = r.json()[1]
        assert change["details"]["to_stage_id"] == stage and change["author"]["id"] == str(AGENT_A)
        assert client.get(f"/api/v1/leads/{lead['id']}/interactions", headers=auth(admin)).json() == r.json()

    def test_the_client_history_joins_every_lead_with_its_property(
        self, client: TestClient, mint: Mint, history_property: None
    ) -> None:
        token = mint(ADMIN_A)
        nota = _types(client, token)["nota"]
        on_unit = _new_lead(client, mint, ADMIN_A, unit_id=HIST_UNIT)
        r = client.post(
            "/api/v1/leads",
            json={
                "client_id": on_unit["client"]["id"],
                "development_id": HIST_DEV,
                "channel": "web",
                "operation": "compra",
                "assigned_agent_id": str(ADMIN_A),
            },
            headers=auth(token),
        )
        on_dev = r.json()
        older = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        assert (
            _post(
                client, token, on_dev["id"], {"type_id": nota, "body": "Del desarrollo", "occurred_at": older}
            ).status_code
            == 201
        )
        assert _post(client, token, on_unit["id"], {"type_id": nota, "body": "Del lote"}).status_code == 201
        history = client.get(f"/api/v1/clients/{on_unit['client']['id']}/interactions", headers=auth(mint(AGENT_A)))
        assert history.status_code == 200, history.text
        for row in history.json():
            assert_schema(row, "Interaction")
        assert [(i["body"], i["lead_label"]) for i in history.json()] == [
            ("Del lote", "Lote del historial"),
            ("Del desarrollo", "Barrio Historial"),
        ]

    def test_another_organizations_or_a_malformed_id_is_404(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        for path in (f"leads/{crm['lead_b']}", "leads/lead-1", f"clients/{crm['marcos_b']}", "clients/cli-1"):
            assert_problem(client.get(f"/api/v1/{path}/interactions", headers=auth(token)), 404, "not_found")

    def test_an_author_without_a_membership_any_more_shows_as_unknown(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        temp = uuid.uuid4()
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("insert into auth.users (id, email) values (%s, 'temp@a.test')", (temp,))
            conn.execute(
                "select app.add_member((select id from organizations where slug = 'alfa'), %s, 'admin', 'Temporal', 'temp@a.test')",
                (temp,),
            )
        lead = _new_lead(client, mint, AGENT_A)
        token = mint(temp)
        assert (
            _post(client, token, lead["id"], {"type_id": _types(client, token)["nota"], "body": "x"}).status_code == 201
        )
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("delete from memberships where user_id = %s", (temp,))
        [row] = client.get(f"/api/v1/leads/{lead['id']}/interactions", headers=auth(mint(ADMIN_A))).json()
        assert row["author"] is None and row["body"] == "x"
