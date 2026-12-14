"""Module `aguavista`: mounted with require_module (404 when off), its lots, their status and the plan."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import psycopg
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from crm_api.routes import aguavista

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_A, ADMIN_B, Mint, auth

# An organization of its own with the module on and a complete plan; A has the module on with an
# incomplete config (the seed), B has it off.
G_ADMIN = uuid.UUID("00000000-0000-0000-0000-0000000000f1")
G_AGENT = uuid.UUID("00000000-0000-0000-0000-0000000000f2")
DEV = "10000000-0000-0000-0000-0000000000f1"
LOT, HOUSE, PLAIN = (f"20000000-0000-0000-0000-0000000000f{i}" for i in (1, 2, 3))
SQUARE = [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2], [0.1, 0.2]]


@pytest.fixture(scope="module")
def gamma(schema: str, crm: dict[str, str]) -> str:
    with psycopg.connect(schema, autocommit=True) as conn:
        row = conn.execute(
            """select app.create_organization('gamma-av', 'Gamma', '{"display_name": "G", "primary": "#000", "primary_ink": "#fff"}', '595')"""
        ).fetchone()
        assert row is not None
        org = str(row[0])
        conn.execute(
            "insert into auth.users (id, email) values (%s, 'admin@g.test'), (%s, 'agent@g.test')", (G_ADMIN, G_AGENT)
        )
        conn.execute("select app.add_member(%s, %s, 'admin', 'Admin Gamma', 'admin@g.test')", (org, G_ADMIN))
        conn.execute("select app.add_member(%s, %s, 'agent', 'Agente Gamma', 'agent@g.test')", (org, G_AGENT))
        conn.execute(
            "insert into developments (id, org_id, name, city) values (%s, %s, 'Aguavista', 'San Juan')", (DEV, org)
        )
        conn.execute(
            """
            insert into units (id, org_id, development_id, code, title, kind, operation, city, area_m2, price, cover_path) values
              (%(lot)s, %(org)s, %(dev)s, 'AV-1', 'Lote 1', 'lote', 'venta', 'San Juan', 1200, 198000, %(cover)s),
              (%(house)s, %(org)s, %(dev)s, 'AV-2', 'Casa 2', 'duplex', 'venta', 'San Juan', null, null, null),
              (%(plain)s, %(org)s, %(dev)s, 'AV-3', 'Sin lote', 'lote', 'venta', 'San Juan', null, null, null)
            """,
            {"lot": LOT, "house": HOUSE, "plain": PLAIN, "org": org, "dev": DEV, "cover": f"{org}/units/av 1.jpg"},
        )
        conn.execute(
            """
            insert into aguavista_lots (unit_id, org_id, number, block, sector, front_m, features, polygon, approximate) values
              (%s, %s, '3', '63', 'marina', 15, '{al lago}', %s, true),
              (%s, %s, '1', '10', 'golf', null, '{}', null, false)
            """,
            (LOT, org, json.dumps(SQUARE), HOUSE, org),
        )
        conn.execute(
            "insert into clients (id, org_id, name, phone) values ('30000000-0000-0000-0000-0000000000f1', %s, 'Interesado', '+595 975 000 001')",
            (org,),
        )
        # Two open leads on the lot and a won one.
        conn.execute(
            """
            insert into leads (org_id, client_id, unit_id, channel, operation, stage_id)
            select %(org)s, '30000000-0000-0000-0000-0000000000f1', %(lot)s, 'web', 'compra', s.id
            from stages s where s.org_id = %(org)s and (s.position in (0, 1) or s.kind = 'won')
            """,
            {"org": org, "lot": LOT},
        )
        config = {
            "development_id": DEV, "image_path": f"{org}/aguavista/plan.jpg", "image_width": 3000, "image_height": 2860,
            "sectors": [{"key": "marina", "label": "Marina"}],
            "financing_plans": [{"id": "contado", "name": "Contado", "down_payment_pct": 100, "installments": 0, "discount_pct": 10, "annual_rate_pct": 0}],
        }  # fmt: skip
        conn.execute(
            "update organization_modules set enabled = true, config = %s where org_id = %s and module_key = 'aguavista'",
            (json.dumps(config), org),
        )
    return org


def _public(client: TestClient, path: str) -> str:
    return f"{client.app.state.settings.public_files_url}/{quote(path)}"  # type: ignore[attr-defined]


ROUTES = [("GET", "/api/v1/modules/aguavista/lots", None), ("GET", "/api/v1/modules/aguavista/plan", None),
          ("PATCH", f"/api/v1/modules/aguavista/lots/{LOT}", {"status": "vendido"})]  # fmt: skip


class TestMounting:
    def test_every_route_of_the_module_is_mounted_with_require_module(self) -> None:
        routes = [r for r in aguavista.router.routes if isinstance(r, APIRoute)]
        assert len(routes) == 3
        for route in routes:
            keys = {getattr(d.call, "module_key", None) for d in route.dependant.dependencies}
            assert "aguavista" in keys, route.path

    def test_off_for_the_organization_is_404_on_every_route(self, client: TestClient, mint: Mint, gamma: str) -> None:
        token = mint(ADMIN_B)
        for method, path, body in ROUTES:
            assert_problem(client.request(method, path, json=body, headers=auth(token)), 404, "not_found")

    def test_turning_it_off_hides_it_and_turning_it_on_brings_everything_back(
        self, client: TestClient, mint: Mint, gamma: str, schema: str
    ) -> None:
        token = mint(G_AGENT)
        before = client.get("/api/v1/modules/aguavista/lots", headers=auth(token)).json()
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute(
                "update organization_modules set enabled = false where org_id = %s and module_key = 'aguavista'",
                (gamma,),
            )
            try:
                for method, path, body in ROUTES:
                    assert_problem(client.request(method, path, json=body, headers=auth(token)), 404, "not_found")
                assert client.get("/api/v1/me", headers=auth(token)).json()["modules"] == []
            finally:
                conn.execute(
                    "update organization_modules set enabled = true where org_id = %s and module_key = 'aguavista'",
                    (gamma,),
                )
        assert client.get("/api/v1/modules/aguavista/lots", headers=auth(token)).json() == before


class TestLots:
    def test_lots_with_polygon_status_open_leads_and_photo(self, client: TestClient, mint: Mint, gamma: str) -> None:
        r = client.get("/api/v1/modules/aguavista/lots", headers=auth(mint(G_AGENT)))
        assert r.status_code == 200, r.text
        rows: list[dict[str, Any]] = r.json()
        for row in rows:
            assert_schema(row, "AguavistaLot")
        by_id = {row["unit_id"]: row for row in rows}
        assert set(by_id) == {LOT, HOUSE}  # a unit without a lot is not on the plan
        lot, house = by_id[LOT], by_id[HOUSE]
        assert (lot["number"], lot["block"], lot["sector"], lot["polygon"], lot["approximate"]) == (
            "3",
            "63",
            "marina",
            SQUARE,
            True,
        )
        assert (lot["area_m2"], lot["price"], lot["front_m"], lot["features"]) == (1200, 198000, 15, ["al lago"])
        assert lot["open_lead_count"] == 2  # the won lead is not open
        assert lot["cover_url"] == _public(client, f"{gamma}/units/av 1.jpg")
        assert (house["kind"], house["polygon"], house["cover_url"]) == (
            "casa",
            None,
            None,
        )  # a duplex shows as a house

    def test_any_member_changes_the_status(self, client: TestClient, mint: Mint, gamma: str, schema: str) -> None:
        r = client.patch(
            f"/api/v1/modules/aguavista/lots/{HOUSE}", json={"status": "reservado"}, headers=auth(mint(G_AGENT))
        )
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "AguavistaLot")
        assert r.json()["status"] == "reservado"
        with psycopg.connect(schema) as conn:
            assert conn.execute("select status from units where id = %s", (HOUSE,)).fetchone() == ("reservado",)

    def test_each_status_change_keeps_who_and_when(
        self, client: TestClient, mint: Mint, gamma: str, schema: str
    ) -> None:
        def lots() -> dict[str, dict[str, Any]]:
            r = client.get("/api/v1/modules/aguavista/lots", headers=auth(mint(G_AGENT)))
            assert r.status_code == 200, r.text
            for row in r.json():
                assert_schema(row, "AguavistaLot")
            return {row["unit_id"]: row for row in r.json()}

        before = lots()[HOUSE]["status"]
        started = datetime.now(UTC) - timedelta(seconds=5)
        r = client.patch(
            f"/api/v1/modules/aguavista/lots/{HOUSE}", json={"status": "vendido"}, headers=auth(mint(G_ADMIN))
        )
        assert r.status_code == 200, r.text
        change = r.json()["last_status_change"]
        assert (change["from_status"], change["to_status"], change["by"]) == (
            before,
            "vendido",
            {"id": str(G_ADMIN), "name": "Admin Gamma"},
        )
        assert datetime.fromisoformat(change["at"]) >= started
        assert lots()[HOUSE]["last_status_change"] == change  # the list shows the same last change
        assert lots()[LOT]["last_status_change"] is None  # never changed
        # A change without a user (an import with the service role) has no author.
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("update units set status = 'disponible' where id = %s", (HOUSE,))
        last = lots()[HOUSE]["last_status_change"]
        assert (last["from_status"], last["to_status"], last["by"]) == ("vendido", "disponible", None)

    def test_an_invalid_status_is_422_and_a_unit_that_is_not_a_lot_is_404(
        self, client: TestClient, mint: Mint, gamma: str, crm: dict[str, str]
    ) -> None:
        token = mint(G_AGENT)
        assert_problem(
            client.patch(f"/api/v1/modules/aguavista/lots/{LOT}", json={"status": "señado"}, headers=auth(token)),
            422,
            "invalid",
        )
        for unit in (PLAIN, crm["unit_a_lot"], "unit-2451"):
            assert_problem(
                client.patch(f"/api/v1/modules/aguavista/lots/{unit}", json={"status": "vendido"}, headers=auth(token)),
                404,
                "not_found",
            )


class TestPlan:
    def test_the_plan_with_its_public_image(self, client: TestClient, mint: Mint, gamma: str) -> None:
        r = client.get("/api/v1/modules/aguavista/plan", headers=auth(mint(G_AGENT)))
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "AguavistaPlan")
        assert (r.json()["development_id"], r.json()["image_url"]) == (
            DEV,
            _public(client, f"{gamma}/aguavista/plan.jpg"),
        )

    def test_me_shows_the_same_public_config(self, client: TestClient, mint: Mint, gamma: str) -> None:
        [module] = client.get("/api/v1/me", headers=auth(mint(G_ADMIN))).json()["modules"]
        assert module["key"] == "aguavista"
        assert module["config"]["image_url"] == _public(client, f"{gamma}/aguavista/plan.jpg")
        assert "image_path" not in module["config"]

    def test_on_but_not_configured_yet_is_404(self, client: TestClient, mint: Mint) -> None:
        # A has the module on with an incomplete config (no image, no development).
        assert_problem(client.get("/api/v1/modules/aguavista/plan", headers=auth(mint(ADMIN_A))), 404, "not_found")
