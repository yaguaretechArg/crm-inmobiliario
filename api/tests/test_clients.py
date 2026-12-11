"""Clients: list and search, the phone unique per organization, the record with its leads, editing."""

import itertools
import json
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_A, ADMIN_B, AGENT_A, NOBODY, Mint, auth

GAMMA_BRANDING = json.dumps({"display_name": "Gamma", "primary": "#123456", "primary_ink": "#FFFFFF"})

_phones = itertools.count(1)


def _list(client: TestClient, token: str, **params: str) -> list[dict[str, Any]]:
    r = client.get("/api/v1/clients", params=params, headers=auth(token))
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    for row in rows:
        assert_schema(row, "ClientSummary")
    return rows


class TestList:
    def test_each_organization_sees_only_its_clients(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        a = {c["id"] for c in _list(client, mint(AGENT_A))}
        b = {c["id"] for c in _list(client, mint(ADMIN_B))}
        assert {crm["marcos"], crm["lucia"], crm["no_leads"]} <= a
        assert crm["marcos_b"] in b
        assert not a & b

    def test_the_summary_counts_leads_and_the_last_activity(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        rows = {c["id"]: c for c in _list(client, mint(ADMIN_A))}
        marcos, none = rows[crm["marcos"]], rows[crm["no_leads"]]
        assert (marcos["lead_count"], marcos["open_lead_count"]) == (2, 1)  # the won lead is not open
        assert marcos["last_activity_at"] is not None
        assert (none["lead_count"], none["open_lead_count"], none["last_activity_at"]) == (0, 0, None)
        order = [c["id"] for c in _list(client, mint(ADMIN_A))]
        assert order.index(crm["marcos"]) < order.index(crm["no_leads"])  # no activity goes last

    def test_search_by_name_email_or_part_of_the_phone(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_A)
        assert [c["id"] for c in _list(client, token, q="benítez")] == [crm["marcos"]]
        assert [c["id"] for c in _list(client, token, q="PAZ.TEST")] == [crm["lucia"]]
        assert [c["id"] for c in _list(client, token, q="555-101")] == [crm["marcos"]]

    @pytest.mark.parametrize("q", ["lucia paz", "LUCIA PAZ", "Lucía Paz", "lúcia páz", "PÁZ.TEST"])
    def test_the_search_ignores_case_and_accents_on_both_sides(
        self, client: TestClient, mint: Mint, crm: dict[str, str], q: str
    ) -> None:
        # Stored "Lucía Paz" / "lucia@paz.test" ("lucia paz" is only in the name): an accent in the
        # data or in the query is the same letter.
        assert [c["id"] for c in _list(client, mint(ADMIN_A), q=q)] == [crm["lucia"]]

    def test_the_search_folds_n_tilde_and_diaeresis(self, client: TestClient, mint: Mint) -> None:
        token = mint(ADMIN_A)
        r = client.post(
            "/api/v1/clients", json={"name": "Ñandutí Güemes", "phone": "+595 977 000 001"}, headers=auth(token)
        )
        assert r.status_code == 201, r.text
        for q in ("nanduti", "ÑANDU", "guemes", "Güe"):
            assert [c["id"] for c in _list(client, token, q=q)] == [r.json()["id"]], q

    def test_wildcards_in_the_search_are_taken_literally(self, client: TestClient, mint: Mint) -> None:
        assert _list(client, mint(ADMIN_A), q="%") == []
        assert _list(client, mint(ADMIN_A), q="_") == []
        assert _list(client, mint(ADMIN_A), q="luc_a") == []
        assert _list(client, mint(ADMIN_A), q="lucía%") == []
        # unaccent turns the full-width forms into "%", "_" and "\\": still literal after folding.
        for q in ("\uff05", "\uff3f", "luc\uff3fa", "\uff3c", "a\uff3c"):
            assert _list(client, mint(ADMIN_A), q=q) == [], ascii(q)

    def test_exact_phone_lookup_finds_the_duplicate_in_the_organization_only(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        assert [c["id"] for c in _list(client, mint(AGENT_A), phone="(0595) 981-555-101".replace("0595", "595"))] == [
            crm["marcos"]
        ]
        assert [c["id"] for c in _list(client, mint(ADMIN_B), phone="+595 981 555 101")] == [crm["marcos_b"]]
        assert _list(client, mint(AGENT_A), phone="sin dígitos") == []
        # Blank is still an exact lookup that matches nothing, not "no filter".
        assert _list(client, mint(AGENT_A), phone="   ") == []
        assert _list(client, mint(AGENT_A), phone="") == []

    def test_a_search_or_phone_with_nul_or_too_long_is_422(self, client: TestClient, mint: Mint) -> None:
        token = mint(ADMIN_A)
        for params, title in (
            ({"q": "a\u0000"}, "Búsqueda: tiene un carácter inválido"),
            ({"q": "a" * 201}, "Búsqueda: hasta 200 caracteres"),
            ({"phone": "0981\u0000"}, "Teléfono: tiene un carácter inválido"),
            ({"phone": "9" * 31}, "Teléfono: hasta 30 caracteres"),
        ):
            r = client.get("/api/v1/clients", params=params, headers=auth(token))
            assert assert_problem(r, 422, "invalid")["title"] == title


class TestCreate:
    def test_creates_the_client(self, client: TestClient, mint: Mint) -> None:
        body = {"name": "  Ana Ríos ", "phone": "+595 985 700 001", "email": " ", "notes": "Llamó por el lago"}
        r = client.post("/api/v1/clients", json=body, headers=auth(mint(AGENT_A)))
        assert r.status_code == 201, r.text
        assert_schema(r.json(), "Client")
        assert (r.json()["name"], r.json()["email"], r.json()["notes"]) == ("Ana Ríos", None, "Llamó por el lago")

    def test_a_phone_already_in_the_organization_is_409_with_the_existing_client(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        r = client.post("/api/v1/clients", json={"name": "Otro", "phone": "595981555101"}, headers=auth(mint(AGENT_A)))
        body = assert_problem(r, 409, "duplicate_phone")
        assert body["detail"] == crm["marcos"]
        assert "Marcos Benítez" in body["title"]

    def test_the_same_phone_is_fine_in_another_organization(self, client: TestClient, mint: Mint) -> None:
        r = client.post(
            "/api/v1/clients", json={"name": "Lucía en Beta", "phone": "+595 982 000 222"}, headers=auth(mint(ADMIN_B))
        )
        assert r.status_code == 201, r.text

    def test_blank_name_or_short_phone_is_422_with_a_message_for_the_user(self, client: TestClient, mint: Mint) -> None:
        token = mint(AGENT_A)
        blank = assert_problem(
            client.post("/api/v1/clients", json={"name": " \n\t", "phone": "0981 700 002"}, headers=auth(token)),
            422,
            "invalid",
        )
        assert blank["title"] == "Completá el nombre"
        short = assert_problem(
            client.post("/api/v1/clients", json={"name": "Ana", "phone": "12-34"}, headers=auth(token)), 422, "invalid"
        )
        assert short["title"].startswith("Cargá un teléfono")
        missing = assert_problem(
            client.post("/api/v1/clients", json={"name": "Ana"}, headers=auth(token)), 422, "invalid"
        )
        assert missing["title"] == "Revisá los datos enviados"

    @pytest.mark.parametrize(
        ("field", "value", "title"),
        [
            ("name", "Ana\u0000", "Nombre: tiene un carácter inválido"),
            ("name", "A" * 201, "Nombre: hasta 200 caracteres"),
            ("phone", "0981\u0000700 003", "Teléfono: tiene un carácter inválido"),
            ("phone", "".join(str(i) for i in range(1500))[:5000], "Teléfono: hasta 30 caracteres"),
            ("email", "ana\u0000@rios.test", "Email: tiene un carácter inválido"),
            ("email", "a" * 250 + "@x.py", "Email: hasta 254 caracteres"),
            ("email", "no es mail", "Revisá el email"),
            ("email", "ana@rios.test\n", None),  # a trailing newline is stripped, not an error
            ("notes", "Llamó\u0000", "Notas: tiene un carácter inválido"),
            ("notes", "n" * 5001, "Notas: hasta 5000 caracteres"),
        ],
    )
    def test_nul_too_long_or_a_bad_email_is_422_with_a_message_for_the_user(
        self, client: TestClient, mint: Mint, field: str, value: str, title: str | None
    ) -> None:
        body = {"name": "Ana Ríos", "phone": f"+595 972 {next(_phones):06d}", field: value}
        r = client.post("/api/v1/clients", json=body, headers=auth(mint(AGENT_A)))
        if title is None:
            assert r.status_code == 201, r.text
        else:
            assert assert_problem(r, 422, "invalid")["title"] == title

    @pytest.mark.parametrize(
        ("field", "title"),
        [("name", "Nombre: tiene un carácter inválido"), ("notes", "Notas: tiene un carácter inválido")],
    )
    def test_a_lone_surrogate_is_422_not_a_database_error(
        self, client: TestClient, mint: Mint, field: str, title: str
    ) -> None:
        # JSON accepts "\ud800" but psycopg cannot encode it to UTF-8 (sent raw: httpx cannot either).
        fields = {"name": "Ana Ríos", "phone": f"+595 972 {next(_phones):06d}"}
        raw = ", ".join(f'"{k}": "{v}"' for k, v in fields.items() if k != field)
        r = client.post(
            "/api/v1/clients",
            content=f'{{{raw}, "{field}": "x\\ud800"}}',
            headers={**auth(mint(AGENT_A)), "Content-Type": "application/json"},
        )
        assert assert_problem(r, 422, "invalid")["title"] == title

    def test_the_longest_accepted_values_are_saved(self, client: TestClient, mint: Mint) -> None:
        body = {
            "name": "\U0001f600" * 200,  # the limit counts characters (code points), like the mock
            "phone": "+595 973 000 001" + " " * 14,
            "email": "a" * 240 + "@rios.test.py",
            "notes": "n" * 5000,
        }
        r = client.post("/api/v1/clients", json=body, headers=auth(mint(AGENT_A)))
        assert r.status_code == 201, r.text
        assert len(r.json()["email"]) == 253


class TestPhoneNormalization:
    """Organization A normalizes as in Paraguay (595); B has no country (digits only, as before)."""

    def test_the_local_form_of_an_existing_number_is_a_duplicate(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        r = client.post("/api/v1/clients", json={"name": "Otro", "phone": "0981 555 101"}, headers=auth(mint(AGENT_A)))
        assert assert_problem(r, 409, "duplicate_phone")["detail"] == crm["marcos"]
        patch = client.patch(
            f"/api/v1/clients/{crm['no_leads']}", json={"phone": "0982 000 222"}, headers=auth(mint(AGENT_A))
        )
        assert assert_problem(patch, 409, "duplicate_phone")["detail"] == crm["lucia"]

    def test_the_exact_lookup_and_the_search_find_either_form(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(AGENT_A)
        for phone in ("0981 555 101", "981 555 101", "595981555101", "+595 981 555 101"):
            assert [c["id"] for c in _list(client, token, phone=phone)] == [crm["marcos"]], phone
        assert [c["id"] for c in _list(client, token, q="0981 555")] == [crm["marcos"]]
        lead_ids = [
            lead["id"] for lead in client.get("/api/v1/leads", params={"q": "0982 000"}, headers=auth(token)).json()
        ]
        assert crm["lead_lucia_dev"] in lead_ids
        assert crm["lucia"] in [c["id"] for c in _list(client, token, q="000 222")]  # a middle fragment
        assert _list(client, token, q="0") == []  # only zeros: no phone search (it would match everyone)

    def test_a_foreign_number_with_plus_is_kept_as_written(self, client: TestClient, mint: Mint) -> None:
        token = mint(AGENT_A)
        first = client.post(
            "/api/v1/clients", json={"name": "Desde Posadas", "phone": "+54 9 376 499 0001"}, headers=auth(token)
        )
        assert first.status_code == 201, first.text
        assert (
            first.json()["phone"] == "+54 9 376 499 0001"
        )  # what the user typed is kept; only the comparison is normalized
        again = client.post(
            "/api/v1/clients", json={"name": "Otra vez", "phone": "0054 9 376 499 0001"}, headers=auth(token)
        )
        assert assert_problem(again, 409, "duplicate_phone")["detail"] == first.json()["id"]

    def test_the_local_zero_kept_after_the_code_is_the_same_number(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(AGENT_A)
        for phone in ("+595 0981 555 101", "+595 (0)981 555 101", "595 0981 555 101"):
            r = client.post("/api/v1/clients", json={"name": "Otro", "phone": phone}, headers=auth(token))
            assert assert_problem(r, 409, "duplicate_phone")["detail"] == crm["marcos"], phone

    def test_editing_a_client_left_duplicated_by_a_country_change_names_the_other(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        with psycopg.connect(schema, autocommit=True) as conn:
            org = conn.execute("select app.create_organization('gamma', 'Gamma', %s)", (GAMMA_BRANDING,)).fetchone()
            assert org is not None
            org_id = org[0]
            conn.execute("select app.add_member(%s, %s, 'admin', 'Admin Gamma', 'admin@g.test')", (org_id, NOBODY))
            rows = conn.execute(
                """
                insert into clients (org_id, name, phone, created_at) values
                  (%s, 'Viejo', '0982 000 777', now() - interval '1 day'), (%s, 'Nuevo', '+595 982 000 777', now())
                returning id, name
                """,
                (org_id, org_id),
            ).fetchall()
            ids = {name: str(cid) for cid, name in rows}
            listed = conn.execute("select client_name from app.set_phone_country(%s, '595')", (org_id,)).fetchall()
            assert listed == [("Viejo",)]
            try:
                r = client.patch(f"/api/v1/clients/{ids['Viejo']}", json={"notes": "x"}, headers=auth(mint(NOBODY)))
            finally:
                conn.execute("delete from memberships where org_id = %s", (org_id,))
        body = assert_problem(r, 409, "duplicate_phone")
        assert (body["detail"], body["title"]) == (ids["Nuevo"], "Ya existe un cliente con ese teléfono: Nuevo")

    def test_an_organization_without_country_compares_digits_only(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(ADMIN_B)  # Beta has "+595 981 555 101" (marcos_b)
        assert _list(client, token, phone="0981 555 101") == []
        r = client.post("/api/v1/clients", json={"name": "Local en Beta", "phone": "0981 555 101"}, headers=auth(token))
        assert r.status_code == 201, r.text


class TestGet:
    def test_the_record_brings_all_its_leads_newest_first(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        r = client.get(f"/api/v1/clients/{crm['marcos']}", headers=auth(mint(AGENT_A)))
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "ClientDetail")
        assert [lead["id"] for lead in r.json()["leads"]] == [crm["lead_marcos_lot"], crm["lead_marcos_won"]]

    def test_another_organizations_client_or_a_malformed_id_is_404(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        assert_problem(client.get(f"/api/v1/clients/{crm['marcos_b']}", headers=auth(mint(ADMIN_A))), 404, "not_found")
        assert_problem(client.get("/api/v1/clients/cli-04", headers=auth(mint(ADMIN_A))), 404, "not_found")


class TestUpdate:
    def test_edits_only_the_fields_sent(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        token = mint(AGENT_A)
        r = client.patch(f"/api/v1/clients/{crm['no_leads']}", json={"notes": "Prefiere WhatsApp"}, headers=auth(token))
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "Client")
        assert (r.json()["name"], r.json()["notes"]) == ("Sin Consultas", "Prefiere WhatsApp")
        same = client.patch(f"/api/v1/clients/{crm['no_leads']}", json={}, headers=auth(token))
        assert same.status_code == 200 and same.json()["notes"] == "Prefiere WhatsApp"

    def test_another_clients_phone_is_409_and_a_blank_name_is_422(
        self, client: TestClient, mint: Mint, crm: dict[str, str]
    ) -> None:
        token = mint(AGENT_A)
        dup = client.patch(
            f"/api/v1/clients/{crm['no_leads']}", json={"phone": "(595) 982-000-222"}, headers=auth(token)
        )
        assert assert_problem(dup, 409, "duplicate_phone")["detail"] == crm["lucia"]
        assert_problem(
            client.patch(f"/api/v1/clients/{crm['no_leads']}", json={"name": ""}, headers=auth(token)), 422, "invalid"
        )
        assert_problem(
            client.patch(f"/api/v1/clients/{crm['no_leads']}", json={"name": None}, headers=auth(token)), 422, "invalid"
        )

    def test_a_bad_email_or_too_long_notes_is_422(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        token = mint(AGENT_A)
        url = f"/api/v1/clients/{crm['no_leads']}"
        assert (
            assert_problem(client.patch(url, json={"email": "sin-arroba"}, headers=auth(token)), 422, "invalid")[
                "title"
            ]
            == "Revisá el email"
        )
        assert_problem(client.patch(url, json={"notes": "n" * 5001}, headers=auth(token)), 422, "invalid")
        assert client.patch(url, json={"email": None}, headers=auth(token)).json()["email"] is None

    def test_another_organizations_client_is_404(self, client: TestClient, mint: Mint, crm: dict[str, str]) -> None:
        r = client.patch(f"/api/v1/clients/{crm['marcos_b']}", json={"notes": "x"}, headers=auth(mint(ADMIN_A)))
        assert_problem(r, 404, "not_found")
