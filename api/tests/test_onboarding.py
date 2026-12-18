"""Onboarding an agency: one step that checks everything first, can run again to finish, and touches
no other organization."""

import itertools
import json
import socket
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import psycopg
import pytest

from crm_api.onboarding import (
    MAX_LOGO_BYTES,
    OnboardingError,
    Spec,
    auth_inviter,
    main,
    next_steps,
    onboard,
    storage_uploader,
    validate,
)

SUPABASE = "https://ref.supabase.co"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 16
_slugs = itertools.count(1)


class Uploads:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str, int]] = []
        self.fail = fail

    def __call__(self, path: str, data: bytes, content_type: str) -> None:
        if self.fail:
            raise OnboardingError(f"Storage respondió 500 para {path}")
        self.calls.append((path, content_type, len(data)))


class Invites:
    """Auth's invite as far as the database sees it: a user row with no confirmation yet."""

    def __init__(self, schema: str, fail: bool = False) -> None:
        self.schema = schema
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    def __call__(self, email: str, redirect_to: str) -> str:
        if self.fail:
            raise OnboardingError("Auth respondió 500: puede que se haya hecho igual")
        self.calls.append((email, redirect_to))
        with psycopg.connect(self.schema, autocommit=True) as conn:
            row = conn.execute(
                "insert into auth.users (email) values (%s) on conflict (email) do update set email = excluded.email returning id",
                (email,),
            ).fetchone()
        assert row is not None
        return str(row[0])


def _spec(**changes: Any) -> Spec:
    n = next(_slugs)
    base: dict[str, Any] = {
        "slug": f"alta-{n}",
        "name": f"Inmobiliaria Alta {n}",
        "display_name": f"Alta {n}",
        "primary": "#2f6f5e",
        "primary_ink": "#ffffff",
        "country": "595",
        "modules": ("ai_assistant",),
        "admin_email": f"Admin{n}@Alta.test",
        "admin_name": "  Admin Alta  ",
    }
    base.update(changes)
    return Spec(**base)


def _run(schema: str, spec: Spec, uploads: Uploads | None = None, invites: Invites | None = None, **kw: Any) -> Any:
    return onboard(
        schema,
        SUPABASE,
        spec,
        uploads if uploads is not None else Uploads(),
        invites if invites is not None else Invites(schema),
        redirect_to=f"https://{spec.slug.strip().lower()}.example.test/auth/callback",
        say=lambda _: None,
        **kw,
    )


def _org(schema: str, slug: str) -> dict[str, Any] | None:
    with psycopg.connect(schema) as conn:
        row = conn.execute(
            "select id, name, settings, phone_country from organizations where slug = %s", (slug,)
        ).fetchone()
        if row is None:
            return None
        modules = dict(
            conn.execute("select module_key, enabled from organization_modules where org_id = %s", (row[0],)).fetchall()
        )
        members = conn.execute(
            """
            select u.email, m.role, m.active, p.full_name from memberships m
            join auth.users u on u.id = m.user_id join profiles p on p.id = m.user_id
            where m.org_id = %s order by u.email
            """,
            (row[0],),
        ).fetchall()
        stages = conn.execute("select count(*) from stages where org_id = %s", (row[0],)).fetchone()
        types = conn.execute("select count(*) from interaction_types where org_id = %s", (row[0],)).fetchone()
    return {
        "id": str(row[0]),
        "name": row[1],
        "settings": row[2],
        "country": row[3],
        "modules": modules,
        "members": members,
        "stages": stages[0] if stages else 0,
        "types": types[0] if types else 0,
    }


class TestValidate:
    def test_cleans_the_input(self) -> None:
        spec, logos = validate(
            _spec(slug=" Ejemplo-1 ", admin_email=" ADMIN@Ejemplo.TEST ", modules=("ai_assistant", "ai_assistant"))
        )
        assert (spec.slug, spec.admin_email, spec.admin_name, spec.primary, spec.modules) == (
            "ejemplo-1",
            "admin@ejemplo.test",
            "Admin Alta",
            "#2F6F5E",
            ("ai_assistant",),
        )
        assert logos == {}

    @pytest.mark.parametrize(
        ("change", "problem"),
        [
            ({"slug": "-ejemplo"}, "slug"),
            ({"slug": "ejemplo-"}, "slug"),
            ({"slug": "eje mplo"}, "slug"),
            ({"slug": "ejemplo.net"}, "slug"),
            ({"slug": "a" * 41}, "slug"),
            ({"slug": "api"}, "reservado"),
            ({"slug": "eje\nmplo"}, "slug"),
            ({"name": "   "}, "nombre: falta"),
            ({"name": "a\u0000b"}, "nombre: tiene un carácter inválido"),
            ({"name": "n" * 201}, "nombre: hasta 200"),
            ({"display_name": "\ud800"}, "nombre visible: tiene un carácter inválido"),
            ({"primary": "FFD500"}, "color principal"),
            ({"primary_ink": "#fff"}, "color del texto"),
            ({"accent": "#12345"}, "color de acento"),
            ({"nav_style": "blue"}, "menú"),
            ({"country": "+595"}, "país"),
            ({"country": "5" * 5000}, "país"),
            ({"admin_email": "no es mail"}, "email del admin"),
            ({"admin_email": "a@b\n.c"}, "email del admin"),
            ({"admin_email": ("x" * 250) + "@a.test"}, "email del admin"),
            ({"admin_name": ""}, "nombre del admin: falta"),
            ({"modules": ("chatbot",)}, "módulos: chatbot no existe"),
            ({"ai_cap": 0}, "tope del asistente"),
            ({"ai_cap": 100_001}, "tope del asistente"),
        ],
    )
    def test_rejects_bad_input(self, change: dict[str, Any], problem: str) -> None:
        with pytest.raises(OnboardingError, match=problem):
            validate(_spec(**change))

    def test_reports_every_problem_at_once(self) -> None:
        with pytest.raises(OnboardingError) as e:
            validate(_spec(slug="API", primary="red", admin_email="x"))
        assert all(p in str(e.value) for p in ("slug", "color principal", "email del admin"))

    def test_logos_are_recognized_by_their_content(self, tmp_path: Path) -> None:
        png, webp, svg, big, empty = (tmp_path / n for n in ("a.png", "b.webp", "c.png", "d.png", "e.png"))
        png.write_bytes(PNG)
        webp.write_bytes(WEBP)
        svg.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        big.write_bytes(PNG + b"\x00" * MAX_LOGO_BYTES)
        empty.write_bytes(b"")
        _, logos = validate(_spec(logo=png, logo_on_dark=webp))
        assert (logos["logo_url"].content_type, logos["logo_on_dark_url"].ext) == ("image/png", "webp")
        for bad, problem in (
            (svg, "PNG, JPG o WebP"),
            (big, "hasta 2 MB"),
            (empty, "hasta 2 MB"),
            (tmp_path / "no.png", "no existe"),
        ):
            with pytest.raises(OnboardingError, match=problem):
                validate(_spec(logo=bad))


class TestOnboard:
    def test_creates_the_agency_with_seeds_brand_logo_modules_and_its_admin(self, schema: str, tmp_path: Path) -> None:
        logo = tmp_path / "logo-blanco.png"
        logo.write_bytes(PNG)
        uploads, invites = Uploads(), Invites(schema)
        spec = _spec(nav_style="dark", accent="#333333", logo_on_dark=logo, ai_cap=500)
        result = _run(schema, spec, uploads, invites)
        org = _org(schema, spec.slug)
        assert org is not None and result.created and result.org_id == org["id"]
        assert (org["stages"], org["types"], org["country"]) == (7, 9, "595")
        # Every module has its row, the assistant included, and only the one asked for is on.
        assert org["modules"] == {
            "aguavista": False,
            "chatbot": False,
            "meta_inbox": False,
            "public_lots": False,
            "ai_assistant": True,
        }
        branding = org["settings"]["branding"]
        assert {k: branding[k] for k in ("display_name", "primary", "primary_ink", "nav_style", "accent")} == {
            "display_name": spec.display_name,
            "primary": "#2F6F5E",
            "primary_ink": "#FFFFFF",
            "nav_style": "dark",
            "accent": "#333333",
        }
        assert org["settings"]["ai"] == {"monthly_cap": 500}
        assert uploads.calls == [(f"{org['id']}/branding/logo-dark.png", "image/png", len(PNG))]
        assert branding["logo_on_dark_url"].startswith(
            f"{SUPABASE}/storage/v1/object/public/org-public/{org['id']}/branding/logo-dark.png?v="
        )
        assert "logo_url" not in branding
        email = spec.admin_email.lower()
        assert invites.calls == [(email, f"https://{spec.slug}.example.test/auth/callback")]
        assert org["members"] == [(email, "admin", True, "Admin Alta")]
        assert result.admin == "invited"

    def test_a_second_run_reuses_the_agency_updates_the_brand_and_does_not_invite_again(self, schema: str) -> None:
        spec = _spec(modules=("aguavista",))
        _run(schema, spec)
        invites = Invites(schema)
        again = _run(
            schema, Spec(**{**spec.__dict__, "primary": "#111111", "modules": ("ai_assistant",)}), invites=invites
        )
        org = _org(schema, spec.slug)
        assert org is not None and not again.created and again.admin == "pending invitation"
        assert invites.calls == []
        assert org["settings"]["branding"]["primary"] == "#111111"
        # The modules listed are turned on; the run never turns one off.
        assert (org["modules"]["aguavista"], org["modules"]["ai_assistant"]) == (True, True)
        assert len(org["members"]) == 1 and org["stages"] == 7

    def test_an_option_left_out_on_a_later_run_keeps_what_the_agency_has(self, schema: str, tmp_path: Path) -> None:
        logo = tmp_path / "logo-blanco.png"
        logo.write_bytes(PNG)
        first = _spec(nav_style="dark", accent="#333333", logo_on_dark=logo, ai_cap=500)
        _run(schema, first)
        # Typed again to resend the invitation, without --nav, --accent, the logo or the cap.
        _run(
            schema,
            Spec(**{**first.__dict__, "nav_style": None, "accent": None, "logo_on_dark": None, "ai_cap": None}),
            reinvite=True,
        )
        org = _org(schema, first.slug)
        assert org is not None
        branding = org["settings"]["branding"]
        assert (branding["nav_style"], branding["accent"], org["settings"]["ai"]) == (
            "dark",
            "#333333",
            {"monthly_cap": 500},
        )
        assert branding["logo_on_dark_url"].split("?")[0].endswith("/branding/logo-dark.png")

    def test_a_new_agency_without_the_menu_option_gets_the_light_one(self, schema: str) -> None:
        spec = _spec()
        _run(schema, spec)
        org = _org(schema, spec.slug)
        assert org is not None and org["settings"]["branding"]["nav_style"] == "light"

    def test_reinvite_sends_again_only_to_an_admin_who_did_not_accept(self, schema: str) -> None:
        spec = _spec()
        _run(schema, spec)
        invites = Invites(schema)
        assert _run(schema, spec, invites=invites, reinvite=True).admin == "reinvited"
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute(
                "update auth.users set email_confirmed_at = now() where email = %s", (spec.admin_email.lower(),)
            )
        assert _run(schema, spec, invites=invites, reinvite=True).admin == "had an account"
        assert len(invites.calls) == 1

    def test_a_failed_invitation_keeps_the_agency_and_the_next_run_finishes(self, schema: str) -> None:
        spec = _spec()
        with pytest.raises(OnboardingError, match="Auth respondió 500"):
            _run(schema, spec, invites=Invites(schema, fail=True))
        org = _org(schema, spec.slug)
        assert org is not None and org["members"] == []
        invites = Invites(schema)
        assert _run(schema, spec, invites=invites).admin == "invited"
        org = _org(schema, spec.slug)
        assert org is not None and len(org["members"]) == 1 and len(invites.calls) == 1

    def test_a_failed_logo_upload_leaves_the_brand_as_it_was_and_the_next_run_finishes(
        self, schema: str, tmp_path: Path
    ) -> None:
        logo = tmp_path / "logo.png"
        logo.write_bytes(PNG)
        spec = _spec(logo=logo)
        with pytest.raises(OnboardingError, match="Storage respondió 500"):
            _run(schema, spec, uploads=Uploads(fail=True))
        org = _org(schema, spec.slug)
        assert org is not None and "logo_url" not in org["settings"]["branding"] and org["members"] == []
        _run(schema, spec)
        org = _org(schema, spec.slug)
        assert org is not None
        url, version = org["settings"]["branding"]["logo_url"].split("?v=")
        assert url.endswith(f"/org-public/{org['id']}/branding/logo.png") and len(version) == 12
        assert len(org["members"]) == 1

    def test_an_admin_active_in_another_agency_stops_before_creating_anything(self, schema: str) -> None:
        first = _spec()
        _run(schema, first)
        other = _spec(admin_email=first.admin_email)
        invites = Invites(schema)
        with pytest.raises(OnboardingError, match=f"ya es miembro de la inmobiliaria '{first.slug}'"):
            _run(schema, other, invites=invites)
        assert _org(schema, other.slug) is None and invites.calls == []

    def test_a_slug_of_another_agency_or_a_new_country_with_clients_is_refused(self, schema: str) -> None:
        spec = _spec(country=None)
        _run(schema, spec)
        with pytest.raises(OnboardingError, match="ya es de la inmobiliaria"):
            _run(schema, Spec(**{**spec.__dict__, "name": "Otra"}))
        org = _org(schema, spec.slug)
        assert org is not None
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute(
                "insert into clients (org_id, name, phone) values (%s, 'Cliente', '0981 000 111')", (org["id"],)
            )
        with pytest.raises(OnboardingError, match=r"app\.set_phone_country"):
            _run(schema, Spec(**{**spec.__dict__, "country": "595"}))
        org = _org(schema, spec.slug)
        assert org is not None and org["country"] is None

    def test_an_agency_without_clients_gets_its_country_on_a_second_run(self, schema: str) -> None:
        spec = _spec(country=None)
        _run(schema, spec)
        _run(schema, Spec(**{**spec.__dict__, "country": "54"}))
        org = _org(schema, spec.slug)
        assert org is not None and org["country"] == "54"

    def test_a_dry_run_writes_nothing_and_calls_no_service(self, schema: str, tmp_path: Path) -> None:
        logo = tmp_path / "logo.png"
        logo.write_bytes(PNG)
        spec = _spec(logo=logo)
        uploads, invites, said = Uploads(), Invites(schema), []
        onboard(
            schema,
            SUPABASE,
            spec,
            uploads,
            invites,
            redirect_to="https://x.test/auth/callback",
            dry_run=True,
            say=said.append,
        )
        assert _org(schema, spec.slug) is None and uploads.calls == [] and invites.calls == []
        assert any("Crearía" in s for s in said) and any("Invitaría" in s for s in said)

    def test_does_not_touch_other_agencies(self, schema: str) -> None:
        bystander = _spec(modules=())
        _run(schema, bystander)
        before = _org(schema, bystander.slug)
        _run(schema, _spec(modules=("aguavista", "ai_assistant"), primary="#000000"))
        assert _org(schema, bystander.slug) == before


class TestCommandLine:
    ARGS = ("--slug", "linea", "--name", "Línea", "--display-name", "Línea", "--primary", "#000000",
            "--primary-ink", "#FFFFFF", "--admin-email", "admin@linea.test", "--admin-name", "Admin")  # fmt: skip

    def test_refuses_without_the_database_or_the_services(self, monkeypatch: pytest.MonkeyPatch, schema: str) -> None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        assert main(self.ARGS) == 2
        monkeypatch.setenv("DATABASE_URL", schema)
        monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
        monkeypatch.setenv("SUPABASE_URL", SUPABASE)
        assert main(self.ARGS) == 2

    def test_a_dry_run_needs_only_the_database_and_prints_the_steps_left(
        self, monkeypatch: pytest.MonkeyPatch, schema: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("DATABASE_URL", schema)
        monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
        assert main([*self.ARGS, "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "Crearía la inmobiliaria 'linea'" in out and "https://linea.yaguaretech.net/auth/callback" in out
        assert _org(schema, "linea") is None

    def test_bad_input_exits_with_the_problems(
        self, monkeypatch: pytest.MonkeyPatch, schema: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("DATABASE_URL", schema)
        assert main([*self.ARGS[:-4], "--admin-email", "x", "--admin-name", "Admin", "--dry-run"]) == 1
        assert "email del admin" in capsys.readouterr().err


def test_next_steps_name_the_agency_host() -> None:
    text = next_steps("ejemplo", "yaguaretech.net")
    assert (
        "https://ejemplo.yaguaretech.net/auth/callback" in text
        and "push-config.sh" in text
        and "CorsOriginRegex" in text
    )


class _Server:
    """A local HTTP server answering with the status and body each path asks for."""

    def __init__(self, answers: dict[str, tuple[int, bytes]]) -> None:
        self.seen: list[dict[str, Any]] = []
        seen, outer = self.seen, self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"]))
                seen.append(
                    {"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}
                )
                status, out = next((v for k, v in answers.items() if k in self.path), (200, b"{}"))
                self.send_response(status)
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        _ = outer

    def __enter__(self) -> "_Server":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


class TestServices:
    def test_the_upload_sends_the_key_only_as_apikey_and_upserts_the_encoded_path(self) -> None:
        with _Server({}) as srv:
            storage_uploader(srv.url, "sb_secret_test")("org/branding/logo dark.png", PNG, "image/png")
        first = srv.seen[0]
        assert first["path"] == "/storage/v1/object/org-public/org/branding/logo%20dark.png"
        assert first["headers"]["apikey"] == "sb_secret_test" and "authorization" not in first["headers"]
        assert (first["headers"]["x-upsert"], first["headers"]["content-type"], first["body"]) == (
            "true",
            "image/png",
            PNG,
        )

    def test_the_invitation_asks_auth_with_the_return_url_and_returns_the_user(self) -> None:
        user = str(uuid.uuid4())
        with _Server({"/auth/v1/invite": (200, json.dumps({"id": user}).encode())}) as srv:
            got = auth_inviter(srv.url, "sb_secret_test")("admin@x.test", "https://x.test/auth/callback?a=1")
        assert got == user
        seen = srv.seen[0]
        assert seen["path"] == "/auth/v1/invite?redirect_to=https%3A%2F%2Fx.test%2Fauth%2Fcallback%3Fa%3D1"
        assert json.loads(seen["body"]) == {"email": "admin@x.test"}
        assert seen["headers"]["apikey"] == "sb_secret_test" and "authorization" not in seen["headers"]

    @pytest.mark.parametrize(
        ("answer", "message"),
        [
            ((200, b"{}"), "puede que la invitación haya salido"),
            ((200, b'{"id": 5}'), "revisá en Auth antes de reenviar"),
            ((502, b"bad gateway"), "puede que se haya hecho igual"),
            ((422, b'{"msg": "email_exists"}'), "respondió 422"),
        ],
    )
    def test_an_ambiguous_or_failed_invitation_says_whether_it_may_have_gone(
        self, answer: tuple[int, bytes], message: str
    ) -> None:
        with _Server({"/auth/v1/invite": answer}) as srv, pytest.raises(OnboardingError, match=message):
            auth_inviter(srv.url, "k")("admin@x.test", "https://x.test/auth/callback")

    def test_an_unreachable_service_is_an_onboarding_error(self) -> None:
        with socket.socket() as s:  # a port nobody listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with pytest.raises(OnboardingError, match="no se pudo conectar"):
            storage_uploader(f"http://127.0.0.1:{port}", "k", timeout=2)("org/a.png", PNG, "image/png")
