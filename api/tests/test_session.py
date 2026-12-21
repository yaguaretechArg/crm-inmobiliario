"""GET /me and the session rules: same cases as describe("sesión") in web/src/mocks/api.test.ts."""

import time
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from crm_api.db import Database
from crm_api.main import create_app
from crm_api.settings import Settings

from .contract import assert_problem, assert_schema
from .helpers import ADMIN_A, ADMIN_B, AGENT_A, LEFT_A, NOBODY, Mint, auth


class TestMe:
    def test_brings_the_organization_brand_and_active_modules_of_the_token(
        self, client: TestClient, mint: Mint
    ) -> None:
        r = client.get("/api/v1/me", headers=auth(mint(ADMIN_A)))
        assert r.status_code == 200, r.text
        me = r.json()
        assert_schema(me, "Me")
        assert me["user"] == {
            "id": str(ADMIN_A),
            "name": "Admin Alfa",
            "email": "admin@a.test",
            "role": "admin",
            "avatar_path": None,
        }
        assert me["organization"]["slug"] == "alfa"
        assert [m["key"] for m in me["modules"]] == ["aguavista"]
        assert me["modules"][0]["config"]["image_width"] == 3000

        beta = client.get("/api/v1/me", headers=auth(mint(ADMIN_B))).json()
        assert beta["organization"]["slug"] == "beta"
        assert beta["modules"] == []

    def test_brand_keys_outside_the_contract_are_not_exposed(self, client: TestClient, mint: Mint) -> None:
        branding = client.get("/api/v1/me", headers=auth(mint(AGENT_A))).json()["organization"]["branding"]
        assert "internal_note" not in branding
        assert branding["nav_style"] == "dark"

    def test_the_role_comes_from_the_membership_not_from_the_token(self, client: TestClient, mint: Mint) -> None:
        # A token issued while they were admin, after the admin made them an agent.
        token = mint(AGENT_A, overrides={"org_role": "admin"})
        assert client.get("/api/v1/me", headers=auth(token)).json()["user"]["role"] == "agent"


class TestUnauthorized:
    def test_no_token_or_a_broken_one_is_401(self, client: TestClient, mint: Mint) -> None:
        for headers in (
            {},
            {"Authorization": "Basic abc"},
            {"Authorization": "Bearer "},
            auth("no-es-un-jwt"),
            auth("a.b.c"),
        ):
            r = client.get("/api/v1/me", headers=headers)
            assert_problem(r, 401, "unauthorized")
            assert r.headers["www-authenticate"] == "Bearer"

    def test_expired_wrong_audience_issuer_or_key_is_401(self, client: TestClient, mint: Mint) -> None:
        other_key = ec.generate_private_key(ec.SECP256R1())
        for token in (
            mint(ADMIN_A, overrides={"exp": int(time.time()) - 10}),
            mint(ADMIN_A, overrides={"aud": "otra-app"}),
            mint(ADMIN_A, overrides={"iss": "https://otro.supabase.co/auth/v1"}),
            mint(ADMIN_A, key=other_key),
            mint(ADMIN_A, drop=("exp",)),
        ):
            assert_problem(client.get("/api/v1/me", headers=auth(token)), 401, "unauthorized")

    def test_legacy_hs256_keys_and_non_user_tokens_are_401(self, client: TestClient, mint: Mint) -> None:
        # The legacy anon/service keys are HS256 JWTs: never a user, even if the claims look right.
        hs256 = mint(ADMIN_A, key="a-shared-secret-long-enough-for-hs256-0123456789", algorithm="HS256")
        for token in (
            hs256,
            mint(ADMIN_A, overrides={"role": "anon"}),
            mint(ADMIN_A, overrides={"role": "service_role"}),
            mint(ADMIN_A, overrides={"sub": "no-es-un-uuid"}),
            mint(ADMIN_A, overrides={"org_id": "no-es-un-uuid"}),
            mint(ADMIN_A, overrides={"org_role": "superadmin"}),
        ):
            assert_problem(client.get("/api/v1/me", headers=auth(token)), 401, "unauthorized")


class TestNoMembership:
    def test_a_valid_token_without_an_agency_is_403_not_401(self, client: TestClient, mint: Mint) -> None:
        # The hook leaves org_id out for a user without an active membership.
        assert_problem(client.get("/api/v1/me", headers=auth(mint(NOBODY))), 403, "no_membership")

    def test_a_member_who_left_after_the_token_was_issued_sees_nothing(
        self, client: TestClient, mint: Mint, schema: str
    ) -> None:
        token = mint(LEFT_A)  # issued while active: carries org_id
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("update memberships set active = false where user_id = %s", (LEFT_A,))
            try:
                assert_problem(client.get("/api/v1/me", headers=auth(token)), 403, "no_membership")
            finally:
                conn.execute("update memberships set active = true where user_id = %s", (LEFT_A,))
        assert client.get("/api/v1/me", headers=auth(token)).status_code == 200

    def test_a_signed_org_id_of_another_agency_gives_nothing(self, client: TestClient, mint: Mint) -> None:
        other_org = client.get("/api/v1/me", headers=auth(mint(ADMIN_B))).json()["organization"]["id"]
        assert_problem(
            client.get("/api/v1/me", headers=auth(mint(AGENT_A, overrides={"org_id": other_org}))), 403, "no_membership"
        )


class TestIssuer:
    def test_by_default_the_issuer_is_the_project_auth_url_with_or_without_slash(self, settings: Settings) -> None:
        assert settings.issuer == settings.auth_url
        assert Settings(
            supabase_url="http://kong:8000/",
            database_url="postgresql://u@h/db",
            jwt_issuer="http://127.0.0.1:54321/auth/v1/",
        ).issuer == ("http://127.0.0.1:54321/auth/v1")

    def test_a_configured_issuer_accepts_its_tokens_and_rejects_the_default_one(
        self, settings: Settings, mint: Mint, schema: str
    ) -> None:
        other = settings.model_copy(update={"jwt_issuer": "http://127.0.0.1:54321/auth/v1"})
        with TestClient(create_app(settings=other, db=Database(schema))) as c:
            ok = mint(ADMIN_A, overrides={"iss": "http://127.0.0.1:54321/auth/v1"})
            assert c.get("/api/v1/me", headers=auth(ok)).status_code == 200
            assert_problem(c.get("/api/v1/me", headers=auth(mint(ADMIN_A))), 401, "unauthorized")


PHOTO_USER = uuid.UUID("00000000-0000-0000-0000-0000000000c7")  # a user of their own: names are compared elsewhere


@pytest.fixture(scope="module")
def photo_user(schema: str, crm: dict[str, str]) -> Iterator[str]:
    """An agent of A who edits their profile; yields A's id (the first folder of the photo path).

    A is shared with other test files that list its exact agents (test_organization.py), so the agent
    leaves A when this module ends: /agents lists active members only.
    """
    with psycopg.connect(schema, autocommit=True) as conn:
        org = conn.execute("select id from organizations where slug = 'alfa'").fetchone()
        assert org is not None
        conn.execute("insert into auth.users (id, email) values (%s, 'foto@a.test')", (PHOTO_USER,))
        conn.execute("select app.add_member(%s, %s, 'agent', 'Foto Prueba', 'foto@a.test')", (org[0], PHOTO_USER))
    try:
        yield str(org[0])
    finally:
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("update memberships set active = false where user_id = %s", (PHOTO_USER,))


def _upload(schema: str, path: str) -> None:
    """What the front's upload to Storage leaves: the object, at its path."""
    with psycopg.connect(schema, autocommit=True) as conn:
        conn.execute(
            "insert into storage.objects (bucket_id, name) values ('avatars', %s) on conflict do nothing", (path,)
        )


class TestUpdateMe:
    def test_the_user_edits_their_name_trimmed_and_the_email_does_not_change(
        self, client: TestClient, mint: Mint, photo_user: str
    ) -> None:
        token = mint(PHOTO_USER)
        r = client.patch("/api/v1/me", json={"name": "  Foto Editada  ", "email": "otro@a.test"}, headers=auth(token))
        assert r.status_code == 200, r.text
        assert_schema(r.json(), "Me")
        assert (r.json()["user"]["name"], r.json()["user"]["email"]) == ("Foto Editada", "foto@a.test")
        agents = client.get("/api/v1/agents", headers=auth(token)).json()
        assert {"id": str(PHOTO_USER), "name": "Foto Editada", "role": "agent", "avatar_path": None} in agents

    def test_the_photo_is_saved_only_once_uploaded_and_shows_wherever_the_agent_does(
        self, client: TestClient, mint: Mint, photo_user: str, schema: str
    ) -> None:
        token = mint(PHOTO_USER)
        own = f"{photo_user}/{PHOTO_USER}/avatar"
        missing = client.patch("/api/v1/me", json={"avatar_path": own}, headers=auth(token))
        assert assert_problem(missing, 422, "invalid")["title"] == "Subí la foto antes de guardarla"
        _upload(schema, own)
        r = client.patch("/api/v1/me", json={"avatar_path": own}, headers=auth(token))
        assert r.status_code == 200 and r.json()["user"]["avatar_path"] == own
        # The agent's photo travels with them: /agents, the lead's agent and each interaction's author.
        admin = mint(ADMIN_A)
        agent = next(a for a in client.get("/api/v1/agents", headers=auth(admin)).json() if a["id"] == str(PHOTO_USER))
        assert agent["avatar_path"] == own
        c = client.post("/api/v1/clients", json={"name": "Con foto", "phone": "+595 978 000 777"}, headers=auth(admin))
        lead = client.post(
            "/api/v1/leads",
            json={
                "client_id": c.json()["id"],
                "channel": "web",
                "operation": "compra",
                "assigned_agent_id": str(PHOTO_USER),
                "note": "Primera nota",
            },
            headers=auth(admin),
        ).json()
        assert lead["assigned_agent"]["avatar_path"] == own
        history = client.get(f"/api/v1/leads/{lead['id']}/interactions", headers=auth(token)).json()
        assert history[0]["author"]["avatar_path"] is None  # the admin wrote the note, and has no photo
        types = {t["key"]: t["id"] for t in client.get("/api/v1/interaction-types", headers=auth(token)).json()}
        mine = client.post(
            f"/api/v1/leads/{lead['id']}/interactions",
            json={"type_id": types["llamada"], "body": "Lo llamé"},
            headers=auth(token),
        )
        assert mine.status_code == 201 and mine.json()["author"]["avatar_path"] == own
        # null takes the photo away.
        cleared = client.patch("/api/v1/me", json={"avatar_path": None}, headers=auth(token))
        assert cleared.status_code == 200 and cleared.json()["user"]["avatar_path"] is None

    def test_a_path_that_is_not_the_users_own_is_422(
        self, client: TestClient, mint: Mint, photo_user: str, schema: str
    ) -> None:
        token = mint(PHOTO_USER)
        someone_else = f"{photo_user}/{AGENT_A}/avatar"
        _upload(schema, someone_else)  # even if it exists
        for path in (someone_else, f"{photo_user}/{PHOTO_USER}/otra.png", f"otra-org/{PHOTO_USER}/avatar"):
            r = client.patch("/api/v1/me", json={"avatar_path": path}, headers=auth(token))
            assert assert_problem(r, 422, "invalid")["title"] == "Foto inválida", path

    @pytest.mark.parametrize(
        ("body", "title"),
        [
            ({"name": "   "}, "Completá el nombre"),
            ({"name": None}, "Completá el nombre"),
            ({"name": "Ana\u0000"}, "Nombre: tiene un carácter inválido"),
            ({"name": "x" * 201}, "Nombre: hasta 200 caracteres"),
            ({"avatar_path": "x\u0000"}, "Foto: tiene un carácter inválido"),
            ({"avatar_path": "x" * 201}, "Foto: hasta 200 caracteres"),
        ],
    )
    def test_a_name_or_path_that_cannot_be_stored_is_422_and_nothing_changes(
        self, client: TestClient, mint: Mint, photo_user: str, body: dict[str, Any], title: str
    ) -> None:
        token = mint(PHOTO_USER)
        before = client.get("/api/v1/me", headers=auth(token)).json()["user"]
        assert (
            assert_problem(client.patch("/api/v1/me", json=body, headers=auth(token)), 422, "invalid")["title"] == title
        )
        assert client.get("/api/v1/me", headers=auth(token)).json()["user"] == before

    def test_without_an_active_membership_it_is_403(self, client: TestClient, mint: Mint) -> None:
        r = client.patch("/api/v1/me", json={"name": "Nadie"}, headers=auth(mint(NOBODY)))
        assert_problem(r, 403, "no_membership")
