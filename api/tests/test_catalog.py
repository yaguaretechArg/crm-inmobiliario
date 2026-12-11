"""Catalog: developments with their counts and open leads, units and their filters, photo URLs."""

from typing import Any
from urllib.parse import quote

import psycopg
import pytest
from fastapi.testclient import TestClient

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_A, ADMIN_B, AGENT_A, Mint, auth

# A development of its own in each organization: the lead tests add leads to the shared seed,
# so counts are asserted on rows nobody else touches.
CATALOG_SEED = """
with o as (select (select id from organizations where slug = 'alfa') as a, (select id from organizations where slug = 'beta') as b)
insert into developments (id, org_id, name, city, description, financing, cover_path)
select '10000000-0000-0000-0000-0000000000e1'::uuid, a, 'Zeta Lagos', 'Hohenau', 'Lotes frente al lago', 'Hasta 60 cuotas', a::text || '/devs/zeta.jpg' from o
union all select '10000000-0000-0000-0000-0000000000e2'::uuid, b, 'Zeta Sur', 'Hohenau', '', null, null from o;

insert into units (id, org_id, development_id, code, title, kind, operation, status, city, area_m2, price, currency, cover_path)
select '20000000-0000-0000-0000-0000000000e1'::uuid, id, '10000000-0000-0000-0000-0000000000e1'::uuid, 'Z-1', 'Lote 1 frente al lago', 'lote', 'venta', 'disponible', 'Hohenau', 450, 30000, 'USD', id::text || '/units/z 1.jpg'
from organizations where slug = 'alfa'
union all select '20000000-0000-0000-0000-0000000000e2'::uuid, id, '10000000-0000-0000-0000-0000000000e1'::uuid, 'Z-2', 'Casa modelo', 'casa', 'venta', 'reservado', 'Hohenau', 120.5, 95000, 'USD', null
from organizations where slug = 'alfa'
union all select '20000000-0000-0000-0000-0000000000e3'::uuid, id, '10000000-0000-0000-0000-0000000000e1'::uuid, 'Z-3', 'Depto 2B', 'departamento', 'alquiler', 'vendido', 'Hohenau', null, 3500000, 'PYG', null
from organizations where slug = 'alfa';

insert into clients (id, org_id, name, phone)
select '30000000-0000-0000-0000-0000000000e1'::uuid, id, 'Cliente Catálogo', '+595 970 000 001' from organizations where slug = 'alfa';

-- Two open leads (one on a unit, one on the development) and a won one: open_lead_count = 2.
insert into leads (org_id, client_id, unit_id, development_id, channel, operation, stage_id)
select o.id, '30000000-0000-0000-0000-0000000000e1'::uuid, '20000000-0000-0000-0000-0000000000e1'::uuid, null, 'web', 'compra',
       (select id from stages where org_id = o.id and position = 1) from organizations o where o.slug = 'alfa'
union all
select o.id, '30000000-0000-0000-0000-0000000000e1'::uuid, null, '10000000-0000-0000-0000-0000000000e1'::uuid, 'web', 'compra',
       (select id from stages where org_id = o.id and position = 0) from organizations o where o.slug = 'alfa'
union all
select o.id, '30000000-0000-0000-0000-0000000000e1'::uuid, '20000000-0000-0000-0000-0000000000e2'::uuid, null, 'web', 'compra',
       (select id from stages where org_id = o.id and kind = 'won') from organizations o where o.slug = 'alfa';
"""

ZETA = "10000000-0000-0000-0000-0000000000e1"
ZETA_B = "10000000-0000-0000-0000-0000000000e2"
Z1, Z2, Z3 = (f"20000000-0000-0000-0000-0000000000e{i}" for i in (1, 2, 3))


@pytest.fixture(scope="module")
def catalog(schema: str, crm: dict[str, str]) -> str:
    """Loads the catalog rows above; returns organization A's id (photo paths start with it)."""
    with psycopg.connect(schema, autocommit=True) as conn:
        conn.execute(CATALOG_SEED)
        row = conn.execute("select id from organizations where slug = 'alfa'").fetchone()
    assert row is not None
    return str(row[0])


def _get(client: TestClient, token: str, path: str, **params: str) -> list[dict[str, Any]]:
    r = client.get(f"/api/v1/{path}", params=params, headers=auth(token))
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    for row in rows:
        assert_schema(row, "Development" if path == "developments" else "Unit")
    return rows


def _public(client: TestClient, path: str) -> str:
    return f"{client.app.state.settings.public_files_url}/{quote(path)}"  # type: ignore[attr-defined]


class TestDevelopments:
    def test_each_organization_sees_only_its_own_with_counts_and_cover(
        self, client: TestClient, mint: Mint, catalog: str, crm: dict[str, str]
    ) -> None:
        rows = {d["id"]: d for d in _get(client, mint(AGENT_A), "developments")}
        assert ZETA in rows and ZETA_B not in rows and crm["dev_b"] not in rows
        zeta = rows[ZETA]
        assert (zeta["unit_count"], zeta["available_count"]) == (3, 1)
        assert zeta["cover_url"] == _public(client, f"{catalog}/devs/zeta.jpg")
        assert rows[crm["dev_a"]]["cover_url"] is None
        names = [d["name"] for d in _get(client, mint(AGENT_A), "developments")]
        assert names == sorted(names, key=str.lower)

    def test_search_by_name_or_city_and_filter_by_city(
        self, client: TestClient, mint: Mint, catalog: str, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        assert [d["id"] for d in _get(client, token, "developments", q="zeta")] == [ZETA]
        assert [d["id"] for d in _get(client, token, "developments", q="HOHENAU")] == [ZETA]
        # Case and accents are ignored in the free text ("Barrio Río", "Encarnación").
        for q in ("rio", "RÍO", "encarnacion"):
            assert crm["dev_a"] in [d["id"] for d in _get(client, token, "developments", q=q)], q
        assert [d["id"] for d in _get(client, token, "developments", city="Hohenau")] == [ZETA]
        assert _get(client, token, "developments", city="hohenau") == []  # the city filter is exact
        assert _get(client, token, "developments", q="%") == []
        assert _get(client, token, "developments", q="\uff3f") == []  # full-width low line folds to "_", still literal
        nul = client.get("/api/v1/developments", params={"q": "ze\u0000"}, headers=auth(token))
        assert assert_problem(nul, 422, "invalid")["title"] == "Búsqueda: tiene un carácter inválido"

    def test_the_record_counts_open_leads_on_the_development_and_its_units(
        self, client: TestClient, mint: Mint, catalog: str
    ) -> None:
        r = client.get(f"/api/v1/developments/{ZETA}", headers=auth(mint(AGENT_A)))
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "DevelopmentDetail")
        assert (r.json()["description"], r.json()["financing"], r.json()["open_lead_count"]) == (
            "Lotes frente al lago", "Hasta 60 cuotas", 2,
        )  # fmt: skip

    def test_another_organizations_or_a_malformed_id_is_404(self, client: TestClient, mint: Mint, catalog: str) -> None:
        assert_problem(client.get(f"/api/v1/developments/{ZETA_B}", headers=auth(mint(ADMIN_A))), 404, "not_found")
        assert_problem(client.get("/api/v1/developments/dev-118", headers=auth(mint(ADMIN_A))), 404, "not_found")
        assert_problem(client.get(f"/api/v1/developments/{ZETA}", headers=auth(mint(ADMIN_B))), 404, "not_found")


class TestUnits:
    def test_a_developments_units_with_numbers_and_photo(self, client: TestClient, mint: Mint, catalog: str) -> None:
        rows = _get(client, mint(AGENT_A), "units", development_id=ZETA)
        assert [u["code"] for u in rows] == ["Z-1", "Z-2", "Z-3"]
        z1, z2, z3 = rows
        assert (z1["area_m2"], z1["price"], z1["cover_url"]) == (
            450,
            30000,
            _public(client, f"{catalog}/units/z 1.jpg"),
        )
        assert "%20" in z1["cover_url"]  # the path is URL-encoded
        assert (z2["area_m2"], z2["cover_url"]) == (120.5, None)
        assert (z3["area_m2"], z3["currency"], z3["operation"]) == (None, "PYG", "alquiler")

    def test_filters_by_resale_kind_status_operation_and_text(
        self, client: TestClient, mint: Mint, catalog: str, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        resale = [u["id"] for u in _get(client, token, "units", development_id="none")]
        assert crm["unit_a_resale"] in resale and Z1 not in resale and crm["unit_b"] not in resale
        assert [u["id"] for u in _get(client, token, "units", development_id=ZETA, kind="casa")] == [Z2]
        assert [u["id"] for u in _get(client, token, "units", development_id=ZETA, status="vendido")] == [Z3]
        assert [u["id"] for u in _get(client, token, "units", development_id=ZETA, operation="alquiler")] == [Z3]
        assert [u["id"] for u in _get(client, token, "units", q="frente al lago")] == [Z1]
        assert [u["id"] for u in _get(client, token, "units", q="z-2")] == [Z2]
        assert [u["id"] for u in _get(client, token, "units", q="FRENTE AL LÁGO")] == [Z1]  # case and accents
        assert _get(client, token, "units", development_id="dev-42") == []  # not an id: matches nothing
        assert _get(client, token, "units", development_id="") == []  # present but empty: not an id either
        assert _get(client, token, "units", q="_") == []
        assert_problem(client.get("/api/v1/units", params={"kind": "chalet"}, headers=auth(token)), 422, "invalid")

    def test_another_organizations_or_a_malformed_unit_is_404(
        self, client: TestClient, mint: Mint, catalog: str, crm: dict[str, str]
    ) -> None:
        ok = client.get(f"/api/v1/units/{Z1}", headers=auth(mint(AGENT_A)))
        assert ok.status_code == 200 and ok.json()["title"] == "Lote 1 frente al lago"
        assert_schema(ok.json(), "Unit")
        assert_problem(client.get(f"/api/v1/units/{crm['unit_b']}", headers=auth(mint(ADMIN_A))), 404, "not_found")
        assert_problem(client.get("/api/v1/units/unit-2451", headers=auth(mint(ADMIN_A))), 404, "not_found")
