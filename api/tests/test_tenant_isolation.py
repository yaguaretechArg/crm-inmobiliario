"""Tenant isolation: what an organization can reach of another one's data, per operation and per table.

Two organizations of their own, Norte (the victim) and Sur (the intruder), both with every module on
and with rows in every table, so a 404 between them never comes only from a module that is off.

- `OPERATIONS`: one case per operation of the API. Sur's admin and agent try to read, edit and find
  (also by phone) Norte's data; a resource of another organization is 404, never 403. Every case
  also checks that nothing of Norte changed. A new operation without a case fails
  `test_every_operation_has_an_isolation_case`.
- `TABLES`: the same at the database (the Data API exposes the tables): with Sur's claims, select,
  update, delete and insert reach none of Norte's rows. A new table without an entry fails
  `test_every_table_has_an_isolation_case`; a new SECURITY DEFINER function callable by the API
  roles fails `test_every_definer_function_was_reviewed`.
- The rules around isolation: a module that is off is 404; an agent on a lead of someone else, 403.

`pytest -v tests/test_tenant_isolation.py` lists every operation and table covered.
"""

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from crm_api.assistant import AssistantReply, TokenUsage
from crm_api.db import Database
from crm_api.main import create_app

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_B, Mint, auth

API = "/api/v1"
N_ADMIN, N_AGENT, S_ADMIN, S_AGENT = (uuid.uuid4() for _ in range(4))
N_PHONE, S_PHONE = "+595 971 000 401", "+595 971 000 402"
N_CLIENT_NAME = "Norberto Aislado"
N_DEV_NAME = "Barrio Norteño"
N_UNIT_CODE = "NT-1"


# ───────── the two organizations ─────────


def _create_org(conn: psycopg.Connection[Any], slug: str, name: str, users: list[tuple[uuid.UUID, str, str]]) -> str:
    branding = {
        "display_name": name,
        "primary": "#123456",
        "primary_ink": "#FFFFFF",
        "internal_note": f"secreto {slug}",
    }
    row = conn.execute(
        "select app.create_organization(%s, %s, %s, '595')", (slug, name, json.dumps(branding))
    ).fetchone()
    assert row is not None
    org = str(row[0])
    for user, role, full_name in users:
        email = f"{role}@{slug}.test"
        conn.execute("insert into auth.users (id, email) values (%s, %s)", (user, email))
        conn.execute("select app.add_member(%s, %s, %s, %s, %s)", (org, user, role, full_name, email))
    return org


def _fill(
    conn: psycopg.Connection[Any], org: str, tag: str, admin: uuid.UUID, phone: str, names: dict[str, str]
) -> dict[str, str]:
    """A row in every table for `org`, as the table owner (what an import or the app would leave)."""
    ids = {k: str(uuid.uuid4()) for k in ("dev", "unit", "client", "lead", "interaction", "usage")}
    conn.execute(
        "insert into developments (id, org_id, name, city) values (%s, %s, %s, 'Oberá')",
        (ids["dev"], org, names["dev"]),
    )
    conn.execute(
        """
        insert into units (id, org_id, development_id, code, title, kind, operation, city, price, cover_path)
        values (%s, %s, %s, %s, 'Lote aislado', 'lote', 'venta', 'Oberá', 30000, %s)
        """,
        (ids["unit"], org, ids["dev"], names["unit"], f"{org}/units/{tag}.jpg"),
    )
    conn.execute("update units set status = 'reservado' where id = %s", (ids["unit"],))  # unit_status_changes
    conn.execute(
        """
        insert into aguavista_lots (unit_id, org_id, number, block, sector, polygon)
        values (%s, %s, '1', '1', 'marina', '[[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]]')
        """,
        (ids["unit"], org),
    )
    conn.execute(
        "insert into clients (id, org_id, name, phone, email) values (%s, %s, %s, %s, %s)",
        (ids["client"], org, names["client"], phone, f"{tag}@cliente.test"),
    )
    conn.execute(
        """
        insert into leads (id, org_id, client_id, unit_id, channel, operation, stage_id, assigned_agent_id)
        select %s, %s, %s, %s, 'web', 'compra', s.id, %s from stages s where s.org_id = %s and s.position = 0
        """,
        (ids["lead"], org, ids["client"], ids["unit"], admin, org),
    )
    conn.execute(
        """
        insert into interactions (id, org_id, lead_id, type_id, author_id, body)
        select %s, %s, %s, t.id, %s, 'Llamó' from interaction_types t where t.org_id = %s and t.key = 'nota'
        """,
        (ids["interaction"], org, ids["lead"], admin, org),
    )
    conn.execute(
        "insert into ai_usage (id, org_id, user_id, model) values (%s, %s, %s, 'claude-haiku-5-5')",
        (ids["usage"], org, admin),
    )
    conn.execute(
        "insert into storage.objects (bucket_id, name) values ('org-files', %s), ('org-public', %s), ('avatars', %s)",
        (f"{org}/doc.pdf", f"{org}/units/{tag}.jpg", f"{org}/{admin}/avatar"),
    )
    conn.execute("update profiles set avatar_path = %s where id = %s", (f"{org}/{admin}/avatar", admin))
    plan = {
        "development_id": ids["dev"], "image_path": f"{org}/aguavista/plan.jpg", "image_width": 3000,
        "image_height": 2000, "sectors": [{"key": "marina", "label": "Marina"}], "financing_plans": [],
    }  # fmt: skip
    conn.execute(
        """
        update organization_modules set enabled = true, config = case when module_key = 'aguavista' then %s::jsonb else config end
        where org_id = %s and module_key in ('aguavista', 'ai_assistant')
        """,
        (json.dumps(plan), org),
    )
    return ids


@pytest.fixture(scope="module")
def orgs(schema: str) -> dict[str, Any]:
    with psycopg.connect(schema, autocommit=True) as conn:
        norte = _create_org(
            conn, "aisla-norte", "Norte", [(N_ADMIN, "admin", "Admin Norte"), (N_AGENT, "agent", "Agente Norte")]
        )
        sur = _create_org(conn, "aisla-sur", "Sur", [(S_ADMIN, "admin", "Admin Sur"), (S_AGENT, "agent", "Agente Sur")])
        n = _fill(
            conn, norte, "norte", N_ADMIN, N_PHONE, {"dev": N_DEV_NAME, "unit": N_UNIT_CODE, "client": N_CLIENT_NAME}
        )
        s = _fill(conn, sur, "sur", S_ADMIN, S_PHONE, {"dev": "Barrio Sureño", "unit": "ST-1", "client": "Susana Sur"})
        stages = {
            o: [str(r[0]) for r in conn.execute("select id from stages where org_id = %s order by position", (o,))]
            for o in (norte, sur)
        }
        types = {
            o: [
                str(r[0])
                for r in conn.execute("select id from interaction_types where org_id = %s and not system", (o,))
            ]
            for o in (norte, sur)
        }
    return {"norte": norte, "sur": sur, "n": n, "s": s, "stages": stages, "types": types}


# ───────── every table and how to find Norte's rows in it ─────────


@dataclass(frozen=True)
class Table:
    """`rows`: Norte's rows. `update`: a SET that writes constants and reads no column (a write that
    reads one, also in its WHERE, gets the SELECT policy too, which would hide a broken UPDATE policy)."""

    rows: str
    update: str
    # Changes to the copy of a Norte row that the insert attempt sends (given the `orgs` fixture): only
    # what a BEFORE trigger rejects before the policy gets to decide (constraints run after it).
    copy: Callable[[dict[str, Any]], dict[str, Any]] = lambda orgs: {}
    # Role -> SQLSTATE of a trigger that refuses the insert before the policy, always, for that role.
    refused_first: dict[str, str] | None = None


# Every table of `public` (the Data API exposes them all), plus Storage.
TABLES: dict[str, Table] = {
    "organizations": Table("id = %(norte)s", "name = 'Pisada'"),
    "organization_modules": Table("org_id = %(norte)s", "config = '{}'"),
    "memberships": Table("org_id = %(norte)s", "active = true"),
    "profiles": Table("id = any(%(norte_users)s)", "full_name = 'Pisado'"),
    # Yaguaretech's people: no organization sees them (as_sur adds a row).
    "superadmins": Table("true", "created_at = now()"),
    "stages": Table("org_id = %(norte)s", "name = 'Pisada'"),
    "interaction_types": Table("org_id = %(norte)s", "name = 'Pisado'"),
    "clients": Table("org_id = %(norte)s", "notes = 'pisado'"),
    "leads": Table("org_id = %(norte)s", "channel = 'otro'", lambda orgs: {"assigned_agent_id": None}),
    # For anon the BEFORE trigger reads the type under anon's RLS, sees none and refuses every insert.
    "interactions": Table(
        "org_id = %(norte)s",
        "body = 'pisado'",
        lambda orgs: {"type_id": orgs["types"][orgs["sur"]][0]},
        {"anon": "23514"},
    ),
    "developments": Table("org_id = %(norte)s", "description = 'pisada'"),
    "units": Table("org_id = %(norte)s", "title = 'Pisada'"),
    "aguavista_lots": Table("org_id = %(norte)s", "block = 'pisada'"),
    "unit_status_changes": Table("org_id = %(norte)s", "to_status = 'vendido'"),
    "ai_usage": Table("org_id = %(norte)s", "model = 'pisado'"),
    "storage.objects": Table("name like %(norte_prefix)s", "bucket_id = 'org-files'"),
}


def _qualified(table: str) -> sql.Composable:
    schema, _, name = table.rpartition(".")
    return sql.Identifier(schema or "public", name)


def _params(norte: str) -> dict[str, Any]:
    return {"norte": norte, "norte_users": [N_ADMIN, N_AGENT], "norte_prefix": f"{norte}/%"}


def _rows(table: str) -> sql.Composable:
    return sql.SQL("select t::text from {} t where {} order by 1").format(
        _qualified(table), sql.SQL(TABLES[table].rows)
    )


def _snapshot(conn: psycopg.Connection[Any], norte: str, table: str | None = None) -> dict[str, list[str]]:
    """Norte's rows in every table (or in one), read as the owner: what the cases compare before and after."""
    params = _params(norte)
    return {t: [r[0] for r in conn.execute(_rows(t), params)] for t in ([table] if table else TABLES)}


def _is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _norte_ids(conn: psycopg.Connection[Any], norte: str) -> set[str]:
    """Every id of a Norte row: none may show up in an answer to Sur."""
    found: set[str] = {norte, str(N_ADMIN), str(N_AGENT)}
    params = _params(norte)
    for table, spec in TABLES.items():
        if table == "superadmins":
            continue
        query = sql.SQL("select to_jsonb(t) from {} t where {}").format(_qualified(table), sql.SQL(spec.rows))
        for (row,) in conn.execute(query, params):
            found |= {str(v) for k, v in row.items() if (k == "id" or k.endswith("_id")) and _is_uuid(v)}
    return found


# ───────── API: one case per operation ─────────


class Ctx:
    """What a case needs: the client, tokens for Sur's users and Norte's ids."""

    def __init__(self, client: TestClient, mint: Mint, orgs: dict[str, Any], schema: str, norte_ids: set[str]) -> None:
        self.client, self.orgs, self.schema, self.norte_ids = client, orgs, schema, norte_ids
        self.admin, self.agent = auth(mint(S_ADMIN)), auth(mint(S_AGENT))
        self.n, self.s = orgs["n"], orgs["s"]

    def get(self, path: str, headers: dict[str, str] | None = None, **params: Any) -> Any:
        r = self.client.get(API + path, params=params, headers=self.admin if headers is None else headers)
        assert r.status_code == 200, r.text
        return r.json()

    def blind(self, response: Any) -> None:
        """The answer names nothing of Norte: no id, no name, no phone."""
        text = response.text if hasattr(response, "text") else json.dumps(response)
        leaked = {i for i in self.norte_ids if i in text}
        assert not leaked, f"ids of Norte in the answer: {leaked}"
        for word in (N_CLIENT_NAME, N_DEV_NAME, N_UNIT_CODE, "971 000 401", "971000401", "secreto aisla-norte"):
            assert word not in text, word

    def not_found(self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> None:
        for h in (self.admin, self.agent) if headers is None else (headers,):
            r = self.client.request(method, API + path, json=body, headers=h)
            assert_problem(r, 404, "not_found")
            self.blind(r)


def _public_branding(c: Ctx) -> None:
    # Public: only the brand of the slug asked for, and never the rest of its settings.
    r = c.client.get(f"{API}/public/organizations/aisla-sur/branding")
    assert r.status_code == 200 and set(r.json()) == {"slug", "branding"}
    c.blind(r)
    norte = c.client.get(f"{API}/public/organizations/aisla-norte/branding", headers=c.admin).json()
    assert set(norte) == {"slug", "branding"} and "internal_note" not in norte["branding"]


def _get_me(c: Ctx) -> None:
    for h in (c.admin, c.agent):
        me = c.get("/me", headers=h)
        assert me["organization"]["id"] == c.orgs["sur"]
        c.blind(me)


def _update_me(c: Ctx) -> None:
    for path in (f"{c.orgs['norte']}/{N_ADMIN}/avatar", f"{c.orgs['norte']}/{S_ADMIN}/avatar"):
        r = c.client.patch(f"{API}/me", json={"avatar_path": path}, headers=c.admin)
        assert_problem(r, 422, "invalid")
    c.blind(c.client.patch(f"{API}/me", json={"name": "Admin Sur"}, headers=c.admin))


def _list_stages(c: Ctx) -> None:
    assert {s["id"] for s in c.get("/stages")} == set(c.orgs["stages"][c.orgs["sur"]])
    c.blind(c.get("/stages"))


def _list_agents(c: Ctx) -> None:
    assert {a["id"] for a in c.get("/agents")} == {str(S_ADMIN), str(S_AGENT)}
    c.blind(c.get("/agents", headers=c.agent))


def _list_interaction_types(c: Ctx) -> None:
    rows = c.get("/interaction-types")
    assert {t["id"] for t in rows if not t["system"]} == set(c.orgs["types"][c.orgs["sur"]])
    c.blind(rows)


def _list_clients(c: Ctx) -> None:
    assert c.s["client"] in {x["id"] for x in c.get("/clients")}
    for params in (
        {},
        {"q": "Norberto"},
        {"q": "971 000 401"},
        {"q": "cliente.test"},
        {"phone": N_PHONE},
        {"phone": "0971 000 401"},
    ):
        rows = c.get("/clients", **params)
        c.blind(rows)
    assert c.get("/clients", phone=N_PHONE) == []


def _create_client(c: Ctx) -> None:
    # Norte's phone is free in Sur: no 409 that would reveal Norte's client.
    r = c.client.post(f"{API}/clients", json={"name": "Otro Norberto", "phone": N_PHONE}, headers=c.agent)
    try:
        assert r.status_code == 201, r.text
        assert set(c.norte_ids) & set(r.text.split('"')) == set()
    finally:
        # Gone again, so the other cases can look Norte's phone up in Sur and find nothing.
        with psycopg.connect(c.schema, autocommit=True) as conn:
            conn.execute("delete from clients where org_id = %s and name = 'Otro Norberto'", (c.orgs["sur"],))


def _get_client(c: Ctx) -> None:
    c.not_found("GET", f"/clients/{c.n['client']}")


def _update_client(c: Ctx) -> None:
    c.not_found("PATCH", f"/clients/{c.n['client']}", {"name": "Robado"})
    # Sur's own client taking Norte's phone is not a duplicate either.
    r = c.client.patch(f"{API}/clients/{c.s['client']}", json={"phone": "0971 000 401"}, headers=c.admin)
    assert r.status_code == 200, r.text
    c.client.patch(f"{API}/clients/{c.s['client']}", json={"phone": S_PHONE}, headers=c.admin)


def _list_leads(c: Ctx) -> None:
    assert c.s["lead"] in {x["id"] for x in c.get("/leads")}
    c.blind(c.get("/leads"))
    norte_stage = c.orgs["stages"][c.orgs["norte"]][0]
    for params in (
        {"unit_id": c.n["unit"]}, {"development_id": c.n["dev"]}, {"agent_id": str(N_ADMIN)},
        {"stage_id": norte_stage}, {"q": "Norberto"}, {"q": "971000401"},
    ):  # fmt: skip
        assert c.get("/leads", headers=c.agent, **params) == [], params


def _lead_body(c: Ctx, **changes: Any) -> dict[str, Any]:
    return {"client_id": c.s["client"], "channel": "web", "operation": "compra", **changes}


def _create_lead(c: Ctx) -> None:
    for body in (
        _lead_body(c, client_id=c.n["client"]),
        _lead_body(c, unit_id=c.n["unit"]),
        _lead_body(c, development_id=c.n["dev"]),
    ):
        c.not_found("POST", "/leads", body)
    norte_stage = c.orgs["stages"][c.orgs["norte"]][0]
    for body in (_lead_body(c, stage_id=norte_stage), _lead_body(c, assigned_agent_id=str(N_ADMIN))):
        r = c.client.post(f"{API}/leads", json=body, headers=c.admin)
        assert_problem(r, 422, "invalid")
        c.blind(r)


def _get_lead(c: Ctx) -> None:
    c.not_found("GET", f"/leads/{c.n['lead']}")


def _update_lead(c: Ctx) -> None:
    c.not_found("PATCH", f"/leads/{c.n['lead']}", {"channel": "otro"})
    own = f"/leads/{c.s['lead']}"
    c.not_found("PATCH", own, {"unit_id": c.n["unit"]}, headers=c.admin)
    c.not_found("PATCH", own, {"development_id": c.n["dev"]}, headers=c.admin)
    norte_stage = c.orgs["stages"][c.orgs["norte"]][1]
    for body in ({"stage_id": norte_stage}, {"assigned_agent_id": str(N_AGENT)}):
        assert_problem(c.client.patch(API + own, json=body, headers=c.admin), 422, "invalid")


def _list_developments(c: Ctx) -> None:
    assert {d["id"] for d in c.get("/developments")} == {c.s["dev"]}
    assert c.get("/developments", q="Norteño") == [] and c.get("/developments", headers=c.agent, city="Oberá") != []
    c.blind(c.get("/developments", city="Oberá"))


def _get_development(c: Ctx) -> None:
    c.not_found("GET", f"/developments/{c.n['dev']}")
    # Norte's open lead on a unit of Norte's development does not count in Sur's.
    assert c.get(f"/developments/{c.s['dev']}")["open_lead_count"] == 1


def _list_units(c: Ctx) -> None:
    assert {u["id"] for u in c.get("/units")} == {c.s["unit"]}
    assert c.get("/units", development_id=c.n["dev"]) == [] and c.get("/units", q=N_UNIT_CODE) == []
    c.blind(c.get("/units", headers=c.agent))


def _get_unit(c: Ctx) -> None:
    c.not_found("GET", f"/units/{c.n['unit']}")


def _list_lead_interactions(c: Ctx) -> None:
    c.not_found("GET", f"/leads/{c.n['lead']}/interactions")


def _create_interaction(c: Ctx) -> None:
    sur_type = c.orgs["types"][c.orgs["sur"]][0]
    c.not_found("POST", f"/leads/{c.n['lead']}/interactions", {"type_id": sur_type, "body": "x"})
    norte_type = c.orgs["types"][c.orgs["norte"]][0]
    r = c.client.post(
        f"{API}/leads/{c.s['lead']}/interactions", json={"type_id": norte_type, "body": "x"}, headers=c.admin
    )
    assert_problem(r, 422, "invalid")


def _list_client_interactions(c: Ctx) -> None:
    c.not_found("GET", f"/clients/{c.n['client']}/interactions")


def _list_aguavista_lots(c: Ctx) -> None:
    rows = c.get("/modules/aguavista/lots", headers=c.agent)
    assert [x["unit_id"] for x in rows] == [c.s["unit"]]
    c.blind(rows)


def _update_aguavista_lot(c: Ctx) -> None:
    c.not_found("PATCH", f"/modules/aguavista/lots/{c.n['unit']}", {"status": "vendido"})


def _get_aguavista_plan(c: Ctx) -> None:
    plan = c.get("/modules/aguavista/plan", headers=c.agent)
    assert c.orgs["sur"] in plan["image_url"]
    c.blind(plan)


class ProposesNorte:
    """An assistant that answers with Norte's unit and Norte's client phone, as a confused model could."""

    model = "claude-haiku-5-5"

    def __init__(self, unit: str) -> None:
        self.unit = unit

    def propose(self, context: str, text: str, timeout_s: float) -> AssistantReply:
        data = {
            "client_name": "Norberto", "client_phone": N_PHONE, "client_email": "", "channel": "whatsapp",
            "operation": "compra", "property_id": self.unit, "interaction_type": "nota", "summary": "x",
        }  # fmt: skip
        return AssistantReply(data=data, usage=TokenUsage())


def _create_lead_proposal(c: Ctx) -> None:
    assistant = ProposesNorte(c.n["unit"])
    settings = c.client.app.state.settings  # type: ignore[attr-defined]
    db = Database(settings.database_url)
    try:
        with TestClient(create_app(settings=settings, db=db, assistant=assistant)) as ai:
            r = ai.post(
                f"{API}/ai/lead-proposals",
                json={"text": "Hola, soy Norberto, 0971 000 401", "source": "pegado"},
                headers=c.agent,
            )
    finally:
        db.close()
    assert r.status_code == 200, r.text
    assert_schema(r.json(), "LeadProposal")
    # The phone is in the text, so it stays; it matches no client of Sur (Norte's is not offered).
    assert r.json()["existing_client"] is None
    assert r.json()["lead"]["unit_id"] is None and r.json()["lead"]["development_id"] is None
    c.blind({k: v for k, v in r.json().items() if k != "client"})


def _import_leads(c: Ctx) -> None:
    def run(unit: str, development: str, agent: str) -> list[Any]:
        row = {"operation": "compra", "channel": "web"}
        rows = [
            {**row, "name": "Norberto", "phone": N_PHONE},
            {**row, "name": "X", "phone": "0971 000 499", "unit_code": unit},
            {**row, "name": "X", "phone": "0971 000 498", "development": development},
            {**row, "name": "X", "phone": "0971 000 497", "agent_email": agent},
        ]
        r = c.client.post(f"{API}/imports/leads", json={"dry_run": True, "rows": rows}, headers=c.admin)
        assert r.status_code == 200, r.text
        assert all(x["client_id"] is None and x["lead_id"] is None for x in r.json()["rows"])
        return [(x["status"], x["messages"]) for x in r.json()["rows"]]

    # Norte's phone is a new client in Sur; Norte's unit, development and agent read exactly like
    # ones that exist nowhere (each message names only what was sent).
    norte = run(N_UNIT_CODE, N_DEV_NAME, "admin@aisla-norte.test")
    nowhere = run("ZZ-404", "Barrio Inexistente", "nadie@ningun.test")
    assert [s for s, _ in norte] == ["created", "error", "error", "error"]
    swap = {N_UNIT_CODE: "ZZ-404", N_DEV_NAME: "Barrio Inexistente", "admin@aisla-norte.test": "nadie@ningun.test"}

    def neutral(messages: list[str]) -> list[str]:
        for old, new in swap.items():
            messages = [m.replace(old, new) for m in messages]
        return messages

    assert [(s, neutral(m)) for s, m in norte] == nowhere


OPERATIONS: dict[str, Callable[[Ctx], None]] = {
    "getPublicBranding": _public_branding,
    "getMe": _get_me,
    "updateMe": _update_me,
    "listStages": _list_stages,
    "listAgents": _list_agents,
    "listInteractionTypes": _list_interaction_types,
    "listClients": _list_clients,
    "createClient": _create_client,
    "getClient": _get_client,
    "updateClient": _update_client,
    "listLeads": _list_leads,
    "createLead": _create_lead,
    "getLead": _get_lead,
    "updateLead": _update_lead,
    "listDevelopments": _list_developments,
    "getDevelopment": _get_development,
    "listUnits": _list_units,
    "getUnit": _get_unit,
    "listLeadInteractions": _list_lead_interactions,
    "createInteraction": _create_interaction,
    "listClientInteractions": _list_client_interactions,
    "listAguavistaLots": _list_aguavista_lots,
    "updateAguavistaLot": _update_aguavista_lot,
    "getAguavistaPlan": _get_aguavista_plan,
    "createLeadProposal": _create_lead_proposal,
    "importLeads": _import_leads,
}


def _served_operations(client: TestClient) -> set[str]:
    paths = client.app.openapi()["paths"]  # type: ignore[attr-defined]
    return {op["operationId"] for ops in paths.values() for op in ops.values() if isinstance(op, dict)}


def test_every_operation_has_an_isolation_case(client: TestClient) -> None:
    served = _served_operations(client)
    assert served, "the app serves no operation"
    assert served - OPERATIONS.keys() == set(), "operations without an isolation case: add them to OPERATIONS"
    assert OPERATIONS.keys() - served == set(), "cases for operations the API no longer serves"


@pytest.fixture(scope="module")
def norte_ids(orgs: dict[str, Any], schema: str) -> set[str]:
    with psycopg.connect(schema) as conn:
        return _norte_ids(conn, orgs["norte"])


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
def test_operation_reaches_nothing_of_another_organization(
    operation: str, client: TestClient, mint: Mint, orgs: dict[str, Any], schema: str, norte_ids: set[str]
) -> None:
    with psycopg.connect(schema) as conn:
        before = _snapshot(conn, orgs["norte"])
    OPERATIONS[operation](Ctx(client, mint, orgs, schema, norte_ids))
    with psycopg.connect(schema) as conn:
        assert _snapshot(conn, orgs["norte"]) == before, f"{operation} changed data of another organization"


def test_a_token_naming_another_organization_reaches_nothing(
    client: TestClient, mint: Mint, orgs: dict[str, Any]
) -> None:
    token = auth(mint(S_ADMIN, overrides={"org_id": orgs["norte"]}))
    for path in ("/me", "/clients", "/leads", f"/leads/{orgs['n']['lead']}", "/modules/aguavista/lots"):
        assert_problem(client.get(API + path, headers=token), 403, "no_membership")


# ───────── the rules around isolation ─────────


class TestModulesAndRoles:
    def test_a_module_that_is_off_is_404_on_every_route(self, client: TestClient, mint: Mint) -> None:
        token = auth(mint(ADMIN_B))  # the seed's Beta: every module off
        for method, path, body in (
            ("GET", "/modules/aguavista/lots", None),
            ("GET", "/modules/aguavista/plan", None),
            ("PATCH", f"/modules/aguavista/lots/{uuid.uuid4()}", {"status": "vendido"}),
            ("POST", "/ai/lead-proposals", {"text": "Hola", "source": "pegado"}),
        ):
            assert_problem(client.request(method, API + path, json=body, headers=token), 404, "not_found")

    def test_an_agent_on_a_lead_of_someone_else_is_403_and_nothing_changes(
        self, client: TestClient, mint: Mint, orgs: dict[str, Any], schema: str
    ) -> None:
        token = auth(mint(N_AGENT))  # Norte's lead is assigned to Norte's admin
        lead = orgs["n"]["lead"]
        with psycopg.connect(schema) as conn:
            before = _snapshot(conn, orgs["norte"])
        assert_problem(client.patch(f"{API}/leads/{lead}", json={"channel": "otro"}, headers=token), 403, "forbidden")
        body = {"type_id": orgs["types"][orgs["norte"]][0], "body": "x"}
        assert_problem(client.post(f"{API}/leads/{lead}/interactions", json=body, headers=token), 403, "forbidden")
        # Reading is allowed: every agent of the organization sees every lead.
        assert client.get(f"{API}/leads/{lead}", headers=token).status_code == 200
        with psycopg.connect(schema) as conn:
            assert _snapshot(conn, orgs["norte"]) == before


# ───────── the database: one case per table ─────────


def test_every_table_has_an_isolation_case(schema: str) -> None:
    with psycopg.connect(schema) as conn:
        tables = {
            r[0]
            for r in conn.execute(
                "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace"
                " where n.nspname = 'public' and c.relkind in ('r', 'p', 'v', 'm', 'f')"
            )
        }
    public = {t for t in TABLES if "." not in t}
    assert tables - public == set(), "tables or views of public without an isolation case: add them to TABLES"
    assert public - tables == set(), "cases for tables that no longer exist"


@pytest.fixture
def as_sur(schema: str, orgs: dict[str, Any]) -> Iterator[psycopg.Connection[Any]]:
    """One transaction, always rolled back: a superadmin row, then Sur's admin as Supabase would run them."""
    with psycopg.connect(schema) as conn:
        conn.execute("insert into superadmins (user_id) values (%s)", (N_ADMIN,))
        empty = [t for t, rows in _snapshot(conn, orgs["norte"]).items() if not rows]
        assert not empty, f"Norte has no rows in: {empty}"
        event = json.dumps({"user_id": str(S_ADMIN), "claims": {"sub": str(S_ADMIN), "role": "authenticated"}})
        claims = conn.execute("select public.custom_access_token_hook(%s::jsonb) -> 'claims'", (event,)).fetchone()
        assert claims is not None and claims[0]["org_id"] == orgs["sur"]
        conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims[0]),))
        try:
            yield conn
        finally:
            conn.rollback()


def _attempt(
    conn: psycopg.Connection[Any],
    role: str,
    query: sql.Composable,
    params: dict[str, Any],
    norte: str,
    table: str,
    also_refused: str | None = None,
) -> tuple[bool, list[str]]:
    """Runs `query` as `role` and answers whether the database refused it and Norte's rows of `table`
    right after, read as the owner; all rolled back. Only the database's refusal (42501: no privilege or
    a policy) counts as refused: any other error means the attempt stopped before the policy decided,
    and proves nothing."""
    with conn.transaction(force_rollback=True):
        conn.execute(sql.SQL("set local role {}").format(sql.Identifier(role)))
        refused = False
        try:
            with conn.transaction():
                conn.execute(query, params)
        except psycopg.errors.InsufficientPrivilege:
            refused = True
        except psycopg.errors.Error as e:
            if also_refused is None or e.sqlstate != also_refused:
                raise AssertionError(f"{query.as_string(conn)[:60]}…: {type(e).__name__} {e}") from None
            refused = True
        return refused, _snapshot_as_owner(conn, norte, table)


def _snapshot_as_owner(conn: psycopg.Connection[Any], norte: str, table: str) -> list[str]:
    conn.execute("reset role")
    return _snapshot(conn, norte, table)[table]


@pytest.mark.parametrize("table", list(TABLES))
@pytest.mark.parametrize("role", ["authenticated", "anon"])
def test_table_reaches_nothing_of_another_organization(
    table: str, role: str, as_sur: psycopg.Connection[Any], orgs: dict[str, Any]
) -> None:
    conn, norte, spec, target = as_sur, orgs["norte"], TABLES[table], _qualified(table)
    params = _params(norte)
    before = _snapshot(conn, norte, table)[table]

    with conn.transaction(force_rollback=True):
        conn.execute(sql.SQL("set local role {}").format(sql.Identifier(role)))
        try:
            with conn.transaction():
                got = conn.execute(
                    sql.SQL("select count(*) from {} where {}").format(target, sql.SQL(spec.rows)), params
                ).fetchone()
                visible = int(got[0]) if got else 0
        except psycopg.errors.InsufficientPrivilege:
            visible = 0  # no select grant at all
    assert visible == 0, f"{role} of Sur reads {visible} rows of Norte in {table}"

    # Without WHERE: what the policies let through is all the write reaches.
    update = sql.SQL("update {} set {}").format(target, sql.SQL(spec.update))
    assert _attempt(conn, role, update, params, norte, table)[1] == before, f"{role} of Sur changed Norte's {table}"
    delete = sql.SQL("delete from {}").format(target)
    assert _attempt(conn, role, delete, params, norte, table)[1] == before, f"{role} of Sur deleted Norte's {table}"

    # A copy of a Norte row (new id), still saying it is Norte's.
    schema_name, _, name = table.rpartition(".")
    columns = [
        r[0]
        for r in conn.execute(
            "select column_name from information_schema.columns where table_schema = %s and table_name = %s"
            " and is_generated = 'NEVER' and identity_generation is null order by ordinal_position",
            (schema_name or "public", name),
        )
    ]
    sample = conn.execute(
        sql.SQL("select to_jsonb(t) from {} t where {} limit 1").format(target, sql.SQL(spec.rows)), params
    ).fetchone()
    assert sample is not None
    row = {**sample[0], **spec.copy(orgs)}
    if "id" in row and table != "profiles":
        row["id"] = str(uuid.uuid4())
    if table == "storage.objects":
        row["name"] = f"{norte}/intruso.txt"
    cols = sql.SQL(", ").join(map(sql.Identifier, columns))
    insert = sql.SQL("insert into {} ({}) select {} from jsonb_populate_record(null::{}, %(row)s)").format(
        target, cols, cols, target
    )
    refused_first = (spec.refused_first or {}).get(role)
    refused, after = _attempt(conn, role, insert, {"row": json.dumps(row)}, norte, table, refused_first)
    # Refused, and not only "not counted as Norte's": a copy that got in elsewhere still points to Norte.
    assert refused, f"{role} of Sur inserted a copy of a row of Norte in {table}"
    assert after == before, f"{role} of Sur inserted into Norte's {table}"


# SECURITY DEFINER functions the API roles can call skip RLS: each one was checked to act only on the
# caller's own organization. The Data API exposes those in `public` as /rpc endpoints.
DEFINER_FUNCTIONS: dict[str, str] = {
    "public.organization_branding": "public by design: only slug and branding (case getPublicBranding)",
    "public.aguavista_set_lot_status": "only a lot of the caller's organization, P0002 otherwise (case below)",
    "app.org_id": "reads the caller's own membership",
    "app.org_role": "reads the caller's own membership",
    "app.has_module": "a module of the caller's organization",
    "app.reserve_ai_call": "inserts for app.org_id() only",
    "app.finish_ai_call": "updates only a row of app.org_id() and auth.uid() (case below)",
    "app.import_leads": "every lookup and write scoped to app.org_id() (case importLeads)",
}


def test_every_definer_function_was_reviewed(schema: str) -> None:
    with psycopg.connect(schema) as conn:
        found = {
            r[0]
            for r in conn.execute(
                """
                select n.nspname || '.' || p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                where n.nspname in ('public', 'app') and p.prosecdef and p.prorettype <> 'trigger'::regtype
                  and (has_function_privilege('authenticated', p.oid, 'execute')
                       or has_function_privilege('anon', p.oid, 'execute'))
                """
            )
        }
    assert found - DEFINER_FUNCTIONS.keys() == set(), (
        "SECURITY DEFINER functions to review: add them to DEFINER_FUNCTIONS"
    )
    assert DEFINER_FUNCTIONS.keys() - found == set(), (
        "reviewed functions that no longer exist or are no longer callable"
    )


def test_the_lot_function_does_not_reach_another_organization(
    as_sur: psycopg.Connection[Any], orgs: dict[str, Any]
) -> None:
    conn = as_sur
    conn.execute("set local role authenticated")
    with pytest.raises(psycopg.errors.NoDataFound):
        conn.execute("select public.aguavista_set_lot_status(%s, 'vendido')", (orgs["n"]["unit"],))


def test_finishing_an_ai_call_does_not_reach_another_organization(
    as_sur: psycopg.Connection[Any], orgs: dict[str, Any]
) -> None:
    conn = as_sur
    conn.execute("set local role authenticated")
    conn.execute("select app.finish_ai_call(%s, 'ok', 1, 1, 0, 0, 99)", (orgs["n"]["usage"],))
    conn.execute("reset role")
    row = conn.execute("select status, cost_usd from ai_usage where id = %s", (orgs["n"]["usage"],)).fetchone()
    assert row == ("pending", 0)
