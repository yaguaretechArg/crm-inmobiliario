"""Importing leads from a spreadsheet: every row checked and reported, the client joined by phone,
the dates kept, an error undoing only its row, and a dry run that writes nothing."""

import itertools
import re
import threading
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient

from crm_api.lead_import import check_row

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_B, Mint, auth

# Imports go to an agency of their own (other test files list Alfa's clients and leads exactly);
# Beta's seeded catalog and clients (conftest.py) check that nothing crosses agencies.
pytestmark = pytest.mark.usefixtures("crm", "importa")

URL = "/api/v1/imports/leads"
ASU = ZoneInfo("America/Asuncion")
# Ids of their own, made up here: fixed ids collide with other test files' seeds (test_catalog.py).
G_ADMIN, G_AGENT, G_LEFT = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
ROSA = str(uuid.uuid4())
ROSA_PHONE = "+595 973 000 001"
_phones = itertools.count(1)


@pytest.fixture(scope="module")
def importa(schema: str, crm: dict[str, str]) -> str:
    """Importa: an admin, an agent, one who left, a development with unit N-1, a loose unit S-9, and
    Rosa, a client who already asked for N-1 to buy."""
    with psycopg.connect(schema, autocommit=True) as conn:
        row = conn.execute(
            "select app.create_organization('importa', 'Importa',"
            """ '{"display_name": "I", "primary": "#000000", "primary_ink": "#FFFFFF"}', '595')"""
        ).fetchone()
        assert row is not None
        org = str(row[0])
        conn.execute(
            "insert into auth.users (id, email) values (%s, 'admin@importa.test'), (%s, 'agent@importa.test'), (%s, 'left@importa.test')",
            (G_ADMIN, G_AGENT, G_LEFT),
        )
        for user, role, name, email in (
            (G_ADMIN, "admin", "Admin Importa", "admin@importa.test"),
            (G_AGENT, "agent", "Agente Importa", "agent@importa.test"),
            (G_LEFT, "agent", "Se Fue", "left@importa.test"),
        ):
            conn.execute("select app.add_member(%s, %s, %s, %s, %s)", (org, user, role, name, email))
        conn.execute("update memberships set active = false where user_id = %s", (G_LEFT,))
        dev = conn.execute(
            "insert into developments (org_id, name, city) values (%s, 'Barrio Norte', 'Itá') returning id", (org,)
        ).fetchone()
        assert dev is not None
        unit = conn.execute(
            "insert into units (org_id, development_id, code, title, kind, operation, city)"
            " values (%s, %s, 'N-1', 'Lote 1', 'lote', 'venta', 'Itá') returning id",
            (org, dev[0]),
        ).fetchone()
        assert unit is not None
        conn.execute(
            "insert into units (org_id, code, title, kind, operation, city)"
            " values (%s, 'S-9', 'Casa', 'casa', 'venta', 'Itá')",
            (org,),
        )
        conn.execute(
            "insert into clients (id, org_id, name, phone, email) values (%s, %s, 'Rosa Vieja', %s, 'rosa@vieja.test')",
            (ROSA, org, ROSA_PHONE),
        )
        conn.execute(
            "insert into leads (org_id, client_id, unit_id, channel, operation) values (%s, %s, %s, 'web', 'compra')",
            (org, ROSA, unit[0]),
        )
    return org


def _phone() -> str:
    """A phone of its own (0972 …): no seeded client and no other test file uses these."""
    return f"0972 {next(_phones):06d}"


def _row(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "Cliente Importado",
        "phone": _phone(),
        "operation": "compra",
        "channel": "whatsapp",
    }
    base.update(changes)
    return base


def _post(client: TestClient, token: str, rows: list[dict[str, Any]], dry_run: bool) -> Any:
    r = client.post(URL, json={"dry_run": dry_run, "rows": rows}, headers=auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, "ImportLeadsResult")
    return body


def _digits(phone: str) -> str:
    """A test phone (0972 …) as Paraguay stores it: 595972…."""
    return "595" + re.sub(r"\D", "", phone).lstrip("0")


def _noon(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=ASU)


def _leads_of(schema: str, phone: str) -> list[dict[str, Any]]:
    """The leads of Importa's client with this phone."""
    with psycopg.connect(schema) as conn:
        cur = conn.execute(
            """
            select c.name as client, l.created_via, l.created_by, l.created_at, l.last_interaction_at,
                   l.channel, l.operation, s.name as stage, l.lost_reason, l.assigned_agent_id,
                   u.code as unit, d.name as development,
                   (select json_agg(json_build_object('body', i.body, 'at', i.occurred_at, 'type', t.key))
                    from interactions i join interaction_types t on t.id = i.type_id where i.lead_id = l.id) as notes
            from leads l join clients c on c.id = l.client_id join stages s on s.id = l.stage_id
            left join units u on u.id = l.unit_id left join developments d on d.id = l.development_id
            join organizations o on o.id = l.org_id and o.slug = 'importa'
            where c.phone_normalized = %s order by l.created_at
            """,
            (_digits(phone),),
        )
        cols = [c.name for c in cur.description or []]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


class TestCheckRow:
    @pytest.mark.parametrize(
        ("change", "problem"),
        [
            ({"name": "  "}, "Nombre: falta"),
            ({"name": "a\u0000b"}, "Nombre: tiene un carácter inválido"),
            ({"name": "\ud800"}, "Nombre: tiene un carácter inválido"),
            ({"name": "n" * 201}, "Nombre: hasta 200"),
            ({"name": 5}, "Nombre: tiene que ser texto"),
            ({"phone": "0981"}, "Teléfono: con característica"),
            ({"phone": "9" * 31}, "Teléfono: hasta 30"),
            ({"phone": True}, "Teléfono: tiene que ser texto o número"),
            ({"email": "no es mail"}, "Email: no es un email"),
            ({"operation": "venta"}, "Operación: compra, alquiler"),
            ({"channel": "fax"}, "Canal:"),
            ({"channel": None}, "Canal: falta"),
            ({"lost_reason": "m" * 501}, "Motivo de pérdida: hasta 500"),
            ({"created_on": "2026-11-15"}, "Fecha de consulta: dd/mm/aaaa"),
            ({"created_on": "31/02/2026"}, "Fecha de consulta: esa fecha no existe"),
            ({"created_on": "15/11/2026\n"}, None),  # trimmed: a valid day
            ({"note_on": 12.5}, "Fecha de la última nota: dd/mm/aaaa"),
            ({"note_on": 10}, "Fecha de la última nota: dd/mm/aaaa"),  # before 1900-03-01
            ({"note_on": False}, "Fecha de la última nota: dd/mm/aaaa"),
            ({"note": "x" * 5001}, "Última nota: hasta 5000"),
            ({"unit_code": "c" * 51}, "Código de unidad: hasta 50"),
        ],
    )
    def test_a_bad_value_is_reported_on_its_row(self, change: dict[str, Any], problem: str | None) -> None:
        clean, problems = check_row(_row(**change), 0)
        if problem is None:
            assert clean is not None and problems == []
        else:
            assert clean is None and any(problem in p for p in problems), problems

    def test_every_problem_of_a_row_is_reported_together(self) -> None:
        _, problems = check_row({"name": "", "phone": "1", "operation": "x", "channel": "x"}, 0)
        assert len(problems) == 4

    def test_numbers_from_excel_and_clean_values(self) -> None:
        clean, _ = check_row(
            _row(
                phone=981555101.0, created_on=46341, note_on="1/2/2027", email=" ANA@Mail.TEST ", operation=" Compra "
            ),
            3,
        )
        assert clean is not None
        got = (clean["row"], clean["phone"], clean["created_on"], clean["note_on"], clean["email"], clean["operation"])
        assert got == (3, "981555101", "2026-11-15", "2027-02-01", "ana@mail.test", "compra")  # Excel's day 46341


class TestImport:
    def test_a_dry_run_says_what_would_happen_row_by_row_and_writes_nothing(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        repeated = _phone()
        rows = [
            _row(phone=repeated, name="Nueva Persona", unit_code="N-1"),
            _row(phone=repeated, name="Nueva Persona", development="Barrio Norte", operation="alquiler"),
            _row(phone=ROSA_PHONE, name="Otro Nombre", unit_code="S-9"),  # Rosa, already a client
            _row(phone="0973 000 001", name="Rosa Vieja", unit_code="N-1"),  # Rosa already asked for N-1
            _row(stage="Inexistente"),
            _row(name=""),
        ]
        body = _post(client, mint(G_ADMIN), rows, dry_run=True)
        assert body["dry_run"] is True
        statuses = [r["status"] for r in body["rows"]]
        assert statuses == ["created", "client_existed", "client_existed", "skipped", "error", "error"]
        assert body["rows"][2]["messages"] == ["El cliente ya existía como «Rosa Vieja»: se mantiene ese nombre"]
        assert body["rows"][3]["messages"] == ["Ya existe esta consulta para este cliente"]
        assert body["rows"][4]["messages"] == ["Etapa «Inexistente»: no existe en esta inmobiliaria"]
        assert body["summary"] == {"total": 6, "created": 1, "client_existed": 2, "skipped": 1, "errors": 2}
        assert all(r["client_id"] is None and r["lead_id"] is None for r in body["rows"])
        assert _leads_of(schema, repeated) == []
        with psycopg.connect(schema) as conn:
            rosa = conn.execute("select count(*) from leads where client_id = %s", (ROSA,)).fetchone()
        assert rosa is not None and rosa[0] == 1  # her own only

    def test_imports_the_rows_with_their_dates_stage_agent_property_and_note(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        phone = _phone()
        rows = [
            _row(
                phone=phone,
                name="Ana Importada",
                email="ana@importada.test",
                client_notes="Busca lote",
                stage="contactado",
                agent_email="AGENT@IMPORTA.test",
                unit_code="n-1",
                created_on="15/11/2026",
                note="Pidió el plano",
                note_on="20/11/2026",
                row=7,
            ),
            _row(
                phone=phone,
                operation="alquiler",
                stage="Perdido",
                lost_reason="Eligió otro",
                development="Barrio Norte",
                created_on=46300,  # an Excel date cell: 2026-10-05
            ),
        ]
        body = _post(client, mint(G_ADMIN), rows, dry_run=False)
        assert [(r["row"], r["status"]) for r in body["rows"]] == [(7, "created"), (2, "client_existed")]
        assert all(r["client_id"] and r["lead_id"] for r in body["rows"])
        by_operation = {lead["operation"]: lead for lead in _leads_of(schema, phone)}
        first, second = by_operation["compra"], by_operation["alquiler"]
        assert (first["client"], first["created_via"], first["created_by"]) == ("Ana Importada", "import", G_ADMIN)
        assert first["created_at"] == _noon(date(2026, 11, 15))
        # A unit alone leaves the development empty, as POST /leads does.
        assert (first["stage"], first["assigned_agent_id"], first["unit"], first["development"]) == (
            "Contactado",
            G_AGENT,
            "N-1",
            None,
        )
        [note] = first["notes"]
        assert (note["body"], note["type"], datetime.fromisoformat(note["at"])) == (
            "Pidió el plano",
            "nota",
            _noon(date(2026, 11, 20)),
        )
        assert first["last_interaction_at"] == _noon(date(2026, 11, 20))
        assert (second["stage"], second["lost_reason"], second["unit"], second["development"]) == (
            "Perdido",
            "Eligió otro",
            None,
            "Barrio Norte",
        )
        assert second["created_at"] == _noon(date(2026, 10, 5))
        assert second["last_interaction_at"] is None and second["notes"] is None

    def test_an_existing_client_keeps_its_name_and_email(self, client: TestClient, mint: Mint, schema: str) -> None:
        row = _row(
            phone="0973 000 001", name="Otra Rosa", email="otra@mail.test", operation="alquiler", unit_code="S-9"
        )
        body = _post(client, mint(G_ADMIN), [row], dry_run=False)
        assert body["rows"][0]["status"] == "client_existed"
        with psycopg.connect(schema) as conn:
            got = conn.execute("select name, email from clients where id = %s", (ROSA,)).fetchone()
        assert got == ("Rosa Vieja", "rosa@vieja.test")

    def test_an_error_undoes_only_its_row_and_running_again_skips_what_was_imported(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        good, bad = _phone(), _phone()
        rows = [_row(phone=good, unit_code="S-9"), _row(phone=bad, agent_email="admin@b.test")]
        body = _post(client, mint(G_ADMIN), rows, dry_run=False)
        assert [r["status"] for r in body["rows"]] == ["created", "error"]
        assert body["rows"][1]["messages"] == ["Asesor admin@b.test: no es un miembro activo de la inmobiliaria"]
        assert len(_leads_of(schema, good)) == 1 and _leads_of(schema, bad) == []
        with psycopg.connect(schema) as conn:
            left = conn.execute("select count(*) from clients where phone_normalized = %s", (_digits(bad),)).fetchone()
        assert left is not None and left[0] == 0  # the failed row's client was undone too
        again = _post(client, mint(G_ADMIN), rows[:1], dry_run=False)
        assert again["rows"][0]["status"] == "skipped" and len(_leads_of(schema, good)) == 1

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            ({"unit_code": "B-1"}, "Unidad B-1: no está en el catálogo"),  # Beta's
            ({"unit_code": "Z-0"}, "Unidad Z-0: no está en el catálogo"),
            ({"development": "Loteo Sur"}, "Desarrollo «Loteo Sur»: no está en el catálogo"),  # Beta's
            ({"unit_code": "S-9", "development": "Barrio Norte"}, "La unidad S-9 no es del desarrollo «Barrio Norte»"),
            ({"lost_reason": "Caro"}, "El motivo de pérdida va solo con una etapa de pérdida"),
            ({"agent_email": "left@importa.test"}, "Asesor left@importa.test: no es un miembro activo"),
            ({"agent_email": "admin@b.test"}, "Asesor admin@b.test: no es un miembro activo"),
            ({"note_on": "01/01/2026"}, "Hay fecha de la última nota pero no la nota"),
            (
                {"created_on": "10/01/2026", "note": "n", "note_on": "01/01/2026"},
                "no puede ser anterior a la de la consulta",
            ),
            ({"created_on": "FUTURE"}, "Fecha de consulta: no puede ser futura"),
            ({"note": "n", "note_on": "FUTURE"}, "Fecha de la última nota: no puede ser futura"),
        ],
    )
    def test_what_the_database_resolves_is_reported(
        self, client: TestClient, mint: Mint, change: dict[str, Any], message: str
    ) -> None:
        future = (datetime.now(ASU).date() + timedelta(days=2)).strftime("%d/%m/%Y")
        change = {k: (future if v == "FUTURE" else v) for k, v in change.items()}
        body = _post(client, mint(G_ADMIN), [_row(**change)], dry_run=True)
        assert body["rows"][0]["status"] == "error"
        assert any(message in m for m in body["rows"][0]["messages"]), body["rows"][0]["messages"]

    def test_a_note_dated_today_is_not_in_the_future(self, client: TestClient, mint: Mint, schema: str) -> None:
        phone = _phone()
        today = datetime.now(ASU).date().strftime("%d/%m/%Y")
        body = _post(
            client, mint(G_ADMIN), [_row(phone=phone, created_on=today, note="Hoy", note_on=today)], dry_run=False
        )
        assert body["rows"][0]["status"] == "created"
        [lead] = _leads_of(schema, phone)
        assert lead["created_at"] <= datetime.now(UTC) and lead["last_interaction_at"] <= datetime.now(UTC)

    def test_nothing_crosses_agencies(self, client: TestClient, mint: Mint) -> None:
        # Rosa's phone means nothing in Beta; Beta's Marcos B. (595981555101; Beta has no country, so
        # phones compare by their digits) is found there and only there.
        rosa_in_beta = _post(client, mint(ADMIN_B), [_row(phone=ROSA_PHONE, name="Rosa Vieja")], dry_run=True)
        assert rosa_in_beta["rows"][0]["status"] == "created"
        marcos = _post(
            client,
            mint(ADMIN_B),
            [_row(phone="+595 981 555 101", name="Marcos B.", operation="alquiler")],
            dry_run=True,
        )
        assert marcos["rows"][0]["status"] == "client_existed" and marcos["rows"][0]["messages"] == []

    def test_two_imports_at_once_do_not_duplicate_leads(self, client: TestClient, mint: Mint, schema: str) -> None:
        # Only leads for a client that already exists: nothing else would make the second request wait.
        # The same file twice at the same moment, like a double click on confirm.
        rows = [
            _row(phone=ROSA_PHONE, name="Rosa Vieja", operation="alquiler", development="Barrio Norte"),
            _row(phone=ROSA_PHONE, name="Rosa Vieja", operation="compra", unit_code="S-9"),
        ]
        token = mint(G_ADMIN)
        barrier = threading.Barrier(2)
        answers: list[Any] = []

        def send() -> None:
            barrier.wait()
            answers.append(client.post(URL, json={"dry_run": False, "rows": rows}, headers=auth(token)).json())

        threads = [threading.Thread(target=send) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        statuses = sorted(tuple(r["status"] for r in a["rows"]) for a in answers)
        assert statuses == [("client_existed", "client_existed"), ("skipped", "skipped")]
        with psycopg.connect(schema) as conn:
            got = conn.execute(
                """
                select count(*) from leads l left join units u on u.id = l.unit_id left join developments d on d.id = l.development_id
                where l.client_id = %s and ((l.operation = 'alquiler' and d.name = 'Barrio Norte') or (l.operation = 'compra' and u.code = 'S-9'))
                """,
                (ROSA,),
            ).fetchone()
        assert got is not None and got[0] == 2

    def test_a_thousand_rows_fit_in_the_request_time(self, client: TestClient, mint: Mint) -> None:
        rows = [_row(note="Nota", created_on="01/12/2026", note_on="02/12/2026") for _ in range(1000)]
        started = time.monotonic()
        body = _post(client, mint(G_ADMIN), rows, dry_run=False)
        elapsed = time.monotonic() - started
        assert body["summary"]["created"] == 1000
        assert elapsed < 4, elapsed  # the statement limit of every transaction (db.py) is 4 s


class TestRefusals:
    def test_only_an_admin_imports(self, client: TestClient, mint: Mint) -> None:
        r = client.post(URL, json={"dry_run": True, "rows": [_row()]}, headers=auth(mint(G_AGENT)))
        assert_problem(r, 403, "forbidden")

    @pytest.mark.parametrize(
        "body",
        [
            {"dry_run": True, "rows": []},
            {"rows": [{"name": "x"}]},
            {"dry_run": True, "rows": [{"name": "x", "columna": "y"}]},
            {"dry_run": True, "rows": [{"name": ["x"]}]},
            {"dry_run": True, "rows": [{"name": "x"}] * 1001},
            {"dry_run": True, "rows": [{"row": 0, "name": "x"}]},
        ],
    )
    def test_a_malformed_body_is_422(self, client: TestClient, mint: Mint, body: dict[str, Any]) -> None:
        assert_problem(client.post(URL, json=body, headers=auth(mint(G_ADMIN))), 422, "invalid")
