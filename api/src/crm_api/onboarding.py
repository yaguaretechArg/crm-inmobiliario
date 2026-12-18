"""Onboards a real-estate agency (an organization) in one step: the organization with its seeds,
its brand and logos, the modules it uses and its first admin, invited by email.

    supabase/onboard-org.sh --slug ejemplo --name "Inmobiliaria Ejemplo" --display-name Ejemplo \\
        --primary "#2F6F5E" --primary-ink "#FFFFFF" --nav dark --country 595 \\
        --logo-on-dark logo-blanco.png --module ai_assistant \\
        --admin-email admin@example.com --admin-name "Nombre Apellido"

Every input is checked before anything is written. It can run again: an organization that exists
with the same slug and name is reused (its brand is updated with what this run sets, the modules
listed are turned on, none is turned off) and an admin who already has an account is not invited
again unless --reinvite says so (an invitation link expires in an hour). So a run that fails halfway,
say at the invitation, is finished by running the same command again.

It does not do what lives outside the database: the agency's host in Auth's return URLs and in the
API's CORS list (both in the repo, see supabase/README.md) and its subdomain in Amplify. It prints
those steps, filled in for the agency, at the end.

Environment (never in the repo; supabase/onboard-org.sh loads it):
- DATABASE_URL: Postgres as the table owner (the pooler URL of the project), bypasses RLS.
- SUPABASE_URL and SUPABASE_SECRET_KEY: to upload the logos and send the invitation.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .schemas import MAX_NAME, unstorable_text

# Subdomains: the same rule the front reads them with (web/src/lib/tenant/slug.ts), so every slug
# made here can be reached at <slug>.<root domain>.
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?\Z")
RESERVED_SLUGS = frozenset({"www", "app", "crm", "api"})
COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
COUNTRY = re.compile(r"[1-9][0-9]{0,2}\Z")  # calling code without "+": 595, 54
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+\Z")
MAX_EMAIL = 254
# Modules that have code behind them; the others in organization_modules are reserved names.
MODULES = ("aguavista", "ai_assistant")
MAX_AI_CAP = 100_000
# Logos: raster only (an SVG opened straight from the public bucket could run scripts on its host).
MAX_LOGO_BYTES = 2 * 1024 * 1024
LOGO_KINDS = {"logo_url": "logo", "logo_on_dark_url": "logo-dark"}
ROOT_DOMAIN = "yaguaretech.net"

Upload = Callable[[str, bytes, str], None]  # (object path in org-public, content, content type)
Invite = Callable[[str, str], str]  # (email, return URL) -> the new user's id


class OnboardingError(Exception):
    """The agency cannot be onboarded as asked (bad input, a conflict or a failing service)."""


@dataclass(frozen=True)
class Logo:
    path: Path
    ext: str
    content_type: str
    data: bytes

    @property
    def version(self) -> str:
        """Changes with the content, so a replaced logo is not served from a cache."""
        return hashlib.sha256(self.data).hexdigest()[:12]


@dataclass(frozen=True)
class Spec:
    slug: str
    name: str
    display_name: str
    primary: str
    primary_ink: str
    admin_email: str
    admin_name: str
    accent: str | None = None
    nav_style: str | None = None  # None: not given (light when creating, kept when completing)
    country: str | None = None
    modules: tuple[str, ...] = ()
    ai_cap: int | None = None
    logo: Path | None = None
    logo_on_dark: Path | None = None


@dataclass
class Result:
    org_id: str
    created: bool
    admin: str  # "invited", "reinvited", "pending invitation" or "had an account"
    modules: list[str] = field(default_factory=list)
    logos: list[str] = field(default_factory=list)


def _clean(value: str, label: str, problems: list[str], limit: int = MAX_NAME) -> str:
    text = value.strip()
    if not text:
        problems.append(f"{label}: falta")
    elif unstorable_text(text):
        problems.append(f"{label}: tiene un carácter inválido")
    elif len(text) > limit:
        problems.append(f"{label}: hasta {limit} caracteres")
    return text


def read_logo(path: Path, label: str) -> Logo:
    """A PNG, JPEG or WebP of at most 2 MB, recognized by its content (not its name)."""
    if not path.is_file():
        raise OnboardingError(f"{label}: no existe el archivo {path}")
    size = path.stat().st_size
    if size == 0 or size > MAX_LOGO_BYTES:
        raise OnboardingError(f"{label}: tiene que pesar hasta 2 MB (pesa {size} bytes)")
    data = path.read_bytes()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return Logo(path, "png", "image/png", data)
    if data.startswith(b"\xff\xd8\xff"):
        return Logo(path, "jpg", "image/jpeg", data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return Logo(path, "webp", "image/webp", data)
    raise OnboardingError(f"{label}: tiene que ser PNG, JPG o WebP")


def validate(spec: Spec) -> tuple[Spec, dict[str, Logo]]:
    """The spec cleaned (trimmed, lower-case slug and email) and its logos read, or every problem."""
    problems: list[str] = []
    slug = spec.slug.strip().lower()
    if not SLUG.match(slug) or slug in RESERVED_SLUGS:
        problems.append(
            "slug: letras minúsculas, números y guiones, hasta 40, sin guion al principio ni al final"
            + (f" ('{slug}' está reservado)" if slug in RESERVED_SLUGS else "")
        )
    name = _clean(spec.name, "nombre", problems)
    display = _clean(spec.display_name, "nombre visible", problems)
    for label, color in (("color principal", spec.primary), ("color del texto", spec.primary_ink)):
        if not COLOR.match(color.strip()):
            problems.append(f"{label}: en hexadecimal, como #FFD500")
    if spec.accent is not None and not COLOR.match(spec.accent.strip()):
        problems.append("color de acento: en hexadecimal, como #333333")
    if spec.nav_style is not None and spec.nav_style not in ("light", "dark"):
        problems.append("menú: light o dark")
    if spec.country is not None and not COUNTRY.match(spec.country.strip()):
        problems.append("país: el prefijo sin +, como 595")
    email = spec.admin_email.strip().lower()
    if len(email) > MAX_EMAIL or not EMAIL.match(email) or unstorable_text(email):
        problems.append("email del admin: no es un email")
    admin_name = _clean(spec.admin_name, "nombre del admin", problems)
    unknown = [m for m in spec.modules if m not in MODULES]
    if unknown:
        problems.append(f"módulos: {', '.join(unknown)} no existe (los que hay: {', '.join(MODULES)})")
    if spec.ai_cap is not None and not 0 < spec.ai_cap <= MAX_AI_CAP:
        problems.append(f"tope del asistente: entre 1 y {MAX_AI_CAP} cargas por mes")
    logos: dict[str, Logo] = {}
    for key, path, label in (("logo_url", spec.logo, "logo"), ("logo_on_dark_url", spec.logo_on_dark, "logo oscuro")):
        if path is not None:
            try:
                logos[key] = read_logo(path, label)
            except OnboardingError as e:
                problems.append(str(e))
    if problems:
        raise OnboardingError("; ".join(problems))
    clean = Spec(
        slug=slug,
        name=name,
        display_name=display,
        primary=spec.primary.strip().upper(),
        primary_ink=spec.primary_ink.strip().upper(),
        accent=spec.accent.strip().upper() if spec.accent else None,
        nav_style=spec.nav_style,
        country=spec.country.strip() if spec.country else None,
        admin_email=email,
        admin_name=admin_name,
        modules=tuple(dict.fromkeys(spec.modules)),
        ai_cap=spec.ai_cap,
        logo=spec.logo,
        logo_on_dark=spec.logo_on_dark,
    )
    return clean, logos


def branding_of(spec: Spec, *, creating: bool) -> dict[str, Any]:
    """The brand this run sets. An option left out keeps what the agency has when completing: whoever
    runs it again to finish or to resend the invitation does not retype every option."""
    out: dict[str, Any] = {
        "display_name": spec.display_name,
        "primary": spec.primary,
        "primary_ink": spec.primary_ink,
    }
    if spec.nav_style is not None or creating:
        out["nav_style"] = spec.nav_style or "light"
    if spec.accent:
        out["accent"] = spec.accent
    return out


def onboard(
    database_url: str,
    supabase_url: str,
    spec: Spec,
    upload: Upload | None,
    invite: Invite | None,
    *,
    redirect_to: str,
    reinvite: bool = False,
    dry_run: bool = False,
    say: Callable[[str], None] = print,
) -> Result:
    """Creates or completes the agency. Each step commits on its own, so a later failure keeps the
    earlier steps and the next run starts from there."""
    spec, logos = validate(spec)
    if not dry_run and ((logos and upload is None) or invite is None):
        raise OnboardingError("faltan SUPABASE_URL y SUPABASE_SECRET_KEY para subir el logo e invitar")
    with psycopg.connect(database_url, row_factory=dict_row, prepare_threshold=None) as conn:
        # The admin's account first: a user is active in one organization only, so a conflict stops
        # the run before the organization is created.
        user = conn.execute(
            "select id, email_confirmed_at from auth.users where lower(email) = %s", (spec.admin_email,)
        ).fetchone()
        org = conn.execute(
            "select id, name, phone_country from public.organizations where slug = %s", (spec.slug,)
        ).fetchone()
        if user:
            other = conn.execute(
                """
                select o.slug from public.memberships m join public.organizations o on o.id = m.org_id
                where m.user_id = %s and m.active and o.slug <> %s
                """,
                (user["id"], spec.slug),
            ).fetchone()
            if other:
                raise OnboardingError(
                    f"{spec.admin_email} ya es miembro de la inmobiliaria '{other['slug']}': "
                    "cada usuario pertenece a una sola; usá otro email para el admin"
                )
        if org:
            if org["name"] != spec.name:
                raise OnboardingError(
                    f"el slug '{spec.slug}' ya es de la inmobiliaria '{org['name']}', no de '{spec.name}'"
                )
            if spec.country and org["phone_country"] != spec.country:
                clients = conn.execute(
                    "select count(*) as n from public.clients where org_id = %s", (org["id"],)
                ).fetchone()
                if org["phone_country"] is not None or (clients and clients["n"]):
                    # With clients, the country changes how their phones compare (and may join two):
                    # that is app.set_phone_country's job, which lists what would be duplicated.
                    raise OnboardingError(
                        f"'{spec.slug}' ya tiene "
                        f"{'el país ' + org['phone_country'] if org['phone_country'] else 'clientes'}: "
                        "el país se cambia con app.set_phone_country (supabase/README.md)"
                    )
        conn.rollback()

        if dry_run:
            say(f"{'Completaría' if org else 'Crearía'} la inmobiliaria '{spec.slug}' ({spec.name})")
            for key, logo in logos.items():
                say(f"Subiría {logo.path.name} como {key}")
            if spec.modules:
                say(f"Prendería los módulos: {', '.join(spec.modules)}")
            if spec.ai_cap:
                say(f"Pondría el tope del asistente en {spec.ai_cap} cargas por mes")
            say(_admin_plan(user, reinvite, spec.admin_email, redirect_to))
            return Result(
                org_id=str(org["id"]) if org else "", created=False, admin="dry run", modules=list(spec.modules)
            )

        created = org is None
        with conn.transaction():
            if org is None:
                org_id = conn.execute(
                    "select app.create_organization(%s, %s, %s, %s) as id",
                    (spec.slug, spec.name, Jsonb(branding_of(spec, creating=True)), spec.country),
                ).fetchone()["id"]  # type: ignore[index]
            else:
                org_id = org["id"]
                conn.execute(
                    """
                    update public.organizations
                    set settings = jsonb_set(settings, '{branding}', coalesce(settings -> 'branding', '{}') || %s),
                        phone_country = coalesce(phone_country, %s)
                    where id = %s
                    """,
                    (Jsonb(branding_of(spec, creating=False)), spec.country, org_id),
                )
            if spec.ai_cap:
                conn.execute(
                    """
                    update public.organizations
                    set settings = jsonb_set(settings, '{ai}', coalesce(settings -> 'ai', '{}') || %s)
                    where id = %s
                    """,
                    (Jsonb({"monthly_cap": spec.ai_cap}), org_id),
                )
            if spec.modules:
                done = conn.execute(
                    """
                    update public.organization_modules set enabled = true
                    where org_id = %s and module_key = any(%s) returning module_key
                    """,
                    (org_id, list(spec.modules)),
                ).fetchall()
                if len(done) != len(spec.modules):
                    raise OnboardingError("faltan filas de módulos: ¿está aplicada la migración 20261218000100?")
        say(f"{'Creada' if created else 'Ya existía'} la inmobiliaria '{spec.slug}' ({org_id})")
        result = Result(org_id=str(org_id), created=created, admin="", modules=list(spec.modules))

        # Logos: upload, then point the brand at them (a failed upload leaves the brand as it was).
        public = supabase_url.rstrip("/") + "/storage/v1/object/public/org-public/"
        for key, logo in logos.items():
            path = f"{org_id}/branding/{LOGO_KINDS[key]}.{logo.ext}"
            upload(path, logo.data, logo.content_type)  # type: ignore[misc]
            url = f"{public}{quote(path)}?v={logo.version}"
            with conn.transaction():
                conn.execute(
                    "update public.organizations set settings = jsonb_set(settings, %s, %s) where id = %s",
                    (["branding", key], Jsonb(url), org_id),
                )
            result.logos.append(key)
            say(f"Logo subido: {key}")

        # The admin: invite when there is no account yet (or again with --reinvite), then the membership.
        if user is None:
            user_id = invite(spec.admin_email, redirect_to)  # type: ignore[misc]
            result.admin = "invited"
        elif reinvite and user["email_confirmed_at"] is None:
            user_id = invite(spec.admin_email, redirect_to)  # type: ignore[misc]
            result.admin = "reinvited"
        else:
            user_id = str(user["id"])
            result.admin = "had an account" if user["email_confirmed_at"] else "pending invitation"
        with conn.transaction():
            conn.execute(
                "select app.add_member(%s, %s, 'admin', %s, %s)", (org_id, user_id, spec.admin_name, spec.admin_email)
            )
        say(
            {
                "invited": f"Invitación enviada a {spec.admin_email} (vuelve a {redirect_to}); vence en una hora",
                "reinvited": f"Invitación reenviada a {spec.admin_email}",
                "had an account": f"{spec.admin_email} ya tenía cuenta: queda como admin",
                "pending invitation": (
                    f"{spec.admin_email} tiene una invitación sin aceptar: si venció, corré con --reinvite"
                ),
            }[result.admin]
        )
        return result


def _admin_plan(user: dict[str, Any] | None, reinvite: bool, email: str, redirect_to: str) -> str:
    if user is None:
        return f"Invitaría a {email} como admin (vuelve a {redirect_to})"
    if reinvite and user["email_confirmed_at"] is None:
        return f"Reenviaría la invitación a {email}"
    return f"Sumaría a {email} como admin (ya tiene cuenta, sin invitar)"


def next_steps(slug: str, root_domain: str = ROOT_DOMAIN) -> str:
    """What is left outside the database, filled in for the agency (see supabase/README.md)."""
    host = f"{slug}.{root_domain}"
    return "\n".join(
        [
            "Falta, fuera de la base (supabase/README.md → Alta de una inmobiliaria):",
            f"1. supabase/config.toml, [remotes.<entorno>.auth] additional_redirect_urls: "
            f'"https://{host}/auth/callback" y "https://{host}/restablecer-contrasena"; '
            "después supabase/push-config.sh.",
            f"2. api/samconfig.toml, CorsOriginRegex del entorno: sumar '{slug}' a la lista de hosts entre paréntesis "
            "(los hosts van exactos, sin comodín); después el deploy de la API.",
            f"3. Amplify: el subdominio {host} (lo hace Dani).",
        ]
    )


def storage_uploader(supabase_url: str, secret_key: str, timeout: float = 30) -> Upload:
    """Uploads to org-public with the service key (sb_secret keys go only in the apikey header)."""
    base = supabase_url.rstrip("/") + "/storage/v1/object/org-public/"

    def upload(path: str, data: bytes, content_type: str) -> None:
        _send(
            base + quote(path), data, {"apikey": secret_key, "x-upsert": "true", "content-type": content_type}, timeout
        )

    return upload


def auth_inviter(supabase_url: str, secret_key: str, timeout: float = 30) -> Invite:
    """Invites by email through Auth's admin API; the link returns to `redirect_to`."""
    base = supabase_url.rstrip("/") + "/auth/v1/invite"

    def invite(email: str, redirect_to: str) -> str:
        body = _send(
            f"{base}?{urlencode({'redirect_to': redirect_to})}",
            json.dumps({"email": email}).encode(),
            {"apikey": secret_key, "content-type": "application/json"},
            timeout,
        )
        try:
            user_id = json.loads(body)["id"]
        except (ValueError, KeyError, TypeError) as e:
            raise OnboardingError(
                "Auth respondió sin el id del usuario: puede que la invitación haya salido; "
                "revisá en Auth antes de reenviar"
            ) from e
        if not isinstance(user_id, str) or not user_id:
            raise OnboardingError("Auth respondió un id inválido: revisá en Auth antes de reenviar")
        return user_id

    return invite


def _send(url: str, data: bytes, headers: dict[str, str], timeout: float) -> bytes:
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)  # noqa: S310 (project URL)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            body: bytes = resp.read()
            return body
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode(errors="replace")
        e.close()
        if e.code >= 500:
            raise OnboardingError(
                f"{url.split('?')[0]} respondió {e.code}: puede que se haya hecho igual; revisá antes de reintentar"
            ) from None
        raise OnboardingError(f"{url.split('?')[0]} respondió {e.code}: {detail}") from None
    except TimeoutError:
        raise OnboardingError(
            f"{url.split('?')[0]} no respondió a tiempo: puede que se haya hecho igual; revisá antes de reintentar"
        ) from None
    except urllib.error.URLError as e:
        raise OnboardingError(f"no se pudo conectar con {url.split('?')[0]}: {e.reason}") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Da de alta una inmobiliaria (organización) con su primer admin.")
    parser.add_argument("--slug", required=True, help="subdominio: <slug>.yaguaretech.net")
    parser.add_argument("--name", required=True, help="nombre de la inmobiliaria")
    parser.add_argument("--display-name", required=True, help="nombre que se ve en la pantalla")
    parser.add_argument("--primary", required=True, help="color principal, #RRGGBB")
    parser.add_argument("--primary-ink", required=True, help="color del texto sobre el principal, #RRGGBB")
    parser.add_argument("--accent", help="color de acento, #RRGGBB")
    parser.add_argument("--nav", choices=("light", "dark"), help="menú claro u oscuro (al crear, claro si no se pasa)")
    parser.add_argument("--country", help="prefijo del país sin +, como 595 (los teléfonos se comparan con él)")
    parser.add_argument("--logo", type=Path, help="logo para fondo claro (PNG, JPG o WebP)")
    parser.add_argument("--logo-on-dark", type=Path, help="logo para fondo oscuro (PNG, JPG o WebP)")
    parser.add_argument("--module", action="append", default=[], choices=MODULES, help="módulo a prender (repetible)")
    parser.add_argument("--ai-cap", type=int, help="tope del asistente, cargas por mes (sin esto, 1000)")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-name", required=True)
    parser.add_argument("--redirect-to", help="a dónde vuelve el link de la invitación (por defecto el subdominio)")
    parser.add_argument("--root-domain", default=ROOT_DOMAIN)
    parser.add_argument("--reinvite", action="store_true", help="reenviar la invitación a un admin que no la aceptó")
    parser.add_argument("--dry-run", action="store_true", help="mostrar qué haría, sin escribir nada")
    args = parser.parse_args(argv)

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        print("Falta DATABASE_URL (supabase/onboard-org.sh la carga)", file=sys.stderr)
        return 2
    url, key = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    if not args.dry_run and (not (url.startswith("https://") or url.startswith("http://127.0.0.1")) or not key):
        print("Faltan SUPABASE_URL (https) y SUPABASE_SECRET_KEY (supabase/onboard-org.sh las carga)", file=sys.stderr)
        return 2
    spec = Spec(
        slug=args.slug,
        name=args.name,
        display_name=args.display_name,
        primary=args.primary,
        primary_ink=args.primary_ink,
        accent=args.accent,
        nav_style=args.nav,
        country=args.country,
        modules=tuple(args.module),
        ai_cap=args.ai_cap,
        logo=args.logo,
        logo_on_dark=args.logo_on_dark,
        admin_email=args.admin_email,
        admin_name=args.admin_name,
    )
    slug = args.slug.strip().lower()
    redirect_to = args.redirect_to or f"https://{slug}.{args.root_domain}/auth/callback"
    try:
        onboard(
            database_url,
            url,
            spec,
            storage_uploader(url, key) if key else None,
            auth_inviter(url, key) if key else None,
            redirect_to=redirect_to,
            reinvite=args.reinvite,
            dry_run=args.dry_run,
        )
    except OnboardingError as e:
        print(f"No se completó el alta: {e}", file=sys.stderr)
        print("Lo que ya se hizo queda; corré el mismo comando de nuevo para seguir.", file=sys.stderr)
        return 1
    print(next_steps(slug, args.root_domain))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
