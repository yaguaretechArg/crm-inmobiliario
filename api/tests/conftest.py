"""Test harness: a throwaway Postgres with the Supabase stub and the real migrations, two
organizations, and Supabase-shaped tokens signed with a test key.

- Locally a temporary cluster is started with initdb/pg_ctl (PG_BIN, or the newest
  /usr/lib/postgresql/*/bin). In CI, TEST_DATABASE_URL points to an empty database.
- Tokens are signed ES256 and checked by the real JwksVerifier, which reads the public key
  from a JWKS served on a local port, so the same code path as production is exercised.
"""

import functools
import glob
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from crm_api.assistant import AssistantReply, AssistantUnavailable
from crm_api.db import Database
from crm_api.main import create_app
from crm_api.settings import Settings

from .helpers import ADMIN_A, ADMIN_B, AGENT_A, KID, LEFT_A, NOBODY, Mint

REPO = Path(__file__).resolve().parents[2]
SUPABASE = REPO / "supabase"


def _pg_bin() -> Path:
    if os.environ.get("PG_BIN"):
        return Path(os.environ["PG_BIN"])
    found = shutil.which("pg_ctl")
    if found:
        return Path(found).parent
    candidates = sorted(glob.glob("/usr/lib/postgresql/*/bin/pg_ctl"), key=lambda p: int(p.split("/")[4]))
    if not candidates:
        pytest.exit("No Postgres to test against: set TEST_DATABASE_URL or PG_BIN", returncode=2)
    return Path(candidates[-1]).parent


@pytest.fixture(scope="session")
def dsn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if os.environ.get("TEST_DATABASE_URL"):
        yield os.environ["TEST_DATABASE_URL"]
        return
    bin_dir = _pg_bin()
    base = tmp_path_factory.mktemp("pg")
    data = base / "data"
    subprocess.run(
        [str(bin_dir / "initdb"), "-D", str(data), "-U", "postgres", "-A", "trust"], check=True, capture_output=True
    )
    subprocess.run(
        [
            str(bin_dir / "pg_ctl"),
            "-D",
            str(data),
            "-o",
            f"-k {base} -c listen_addresses=''",
            "-l",
            str(base / "log"),
            "-w",
            "start",
        ],
        check=True,
        capture_output=True,
    )
    try:
        yield f"postgresql://postgres@/postgres?host={base}"
    finally:
        subprocess.run([str(bin_dir / "pg_ctl"), "-D", str(data), "-m", "immediate", "stop"], capture_output=True)


SEED = """
insert into auth.users (id, email) values
  ('{ADMIN_A}', 'admin@a.test'), ('{AGENT_A}', 'agent@a.test'), ('{LEFT_A}', 'left@a.test'),
  ('{ADMIN_B}', 'admin@b.test'), ('{NOBODY}', 'nobody@c.test');
select set_config('t.org_a', app.create_organization('alfa', 'Inmobiliaria Alfa',
  '{{"display_name": "Alfa", "primary": "#FFD500", "primary_ink": "#000000",
     "nav_style": "dark", "internal_note": "x"}}', '595')::text, false);  -- phones normalized as in Paraguay
select set_config('t.org_b', app.create_organization('beta', 'Inmobiliaria Beta',
  '{{"display_name": "Beta", "primary": "#2F6F5E", "primary_ink": "#FFFFFF"}}')::text, false);  -- no country: digits only
select app.add_member(current_setting('t.org_a')::uuid, '{ADMIN_A}', 'admin', 'Admin Alfa', 'admin@a.test');
select app.add_member(current_setting('t.org_a')::uuid, '{AGENT_A}', 'agent', 'Agente Alfa', 'agent@a.test');
select app.add_member(current_setting('t.org_a')::uuid, '{LEFT_A}', 'agent', 'Ya No Está', 'left@a.test');
select app.add_member(current_setting('t.org_b')::uuid, '{ADMIN_B}', 'admin', 'Admin Beta', 'admin@b.test');
update organization_modules
set enabled = true, config = '{{"image_width": 3000, "sectors": [{{"key": "marina", "label": "Marina"}}]}}'
where org_id = current_setting('t.org_a')::uuid and module_key = 'aguavista';
"""


@pytest.fixture(scope="session")
def schema(dsn: str) -> str:
    """Stub of what a Supabase project has, the migrations in order, and the seed."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute((SUPABASE / "tests" / "supabase_stub.sql").read_text())
        for migration in sorted((SUPABASE / "migrations").glob("*.sql")):
            conn.execute(migration.read_text())
        conn.execute(SEED.format(ADMIN_A=ADMIN_A, AGENT_A=AGENT_A, LEFT_A=LEFT_A, ADMIN_B=ADMIN_B, NOBODY=NOBODY))
    return dsn


@pytest.fixture(scope="session")
def signing_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


@pytest.fixture(scope="session")
def supabase_url(tmp_path_factory: pytest.TempPathFactory, signing_key: ec.EllipticCurvePrivateKey) -> Iterator[str]:
    """A fake project on a local port: /auth/v1/.well-known/jwks.json serves the test public key."""
    root = tmp_path_factory.mktemp("supabase")
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(signing_key.public_key()))
    jwk.update({"kid": KID, "alg": "ES256", "use": "sig"})
    path = root / "auth" / "v1" / ".well-known"
    path.mkdir(parents=True)
    (path / "jwks.json").write_text(json.dumps({"keys": [jwk]}))

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"  # trailing slash on purpose: the settings strip it
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="session")
def settings(schema: str, supabase_url: str) -> Settings:
    return Settings(supabase_url=supabase_url, database_url=schema)


class NoAssistant:
    """The shared app never calls Claude (it costs money): the lead assistant's tests bring their own."""

    model = "claude-haiku-5-5"

    def propose(self, context: str, text: str, timeout_s: float) -> AssistantReply:
        raise AssistantUnavailable("tests never call the real assistant")


@pytest.fixture(scope="session")
def app_client(settings: Settings) -> Iterator[TestClient]:
    db = Database(settings.database_url)
    with TestClient(create_app(settings=settings, db=db, assistant=NoAssistant())) as client:
        yield client
    db.close()


@pytest.fixture
def client(app_client: TestClient) -> TestClient:
    return app_client


@pytest.fixture(scope="session")
def mint(settings: Settings, signing_key: ec.EllipticCurvePrivateKey, schema: str) -> Mint:
    """A token for `user` as Supabase would issue it: base claims plus what the real access token hook adds."""

    def _mint(
        user: uuid.UUID,
        *,
        overrides: dict[str, Any] | None = None,
        drop: tuple[str, ...] = (),
        key: Any = None,
        algorithm: str = "ES256",
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "sub": str(user),
            "role": "authenticated",
            "aud": settings.jwt_audience,
            "iss": settings.auth_url,
            "iat": now,
            "exp": now + 3600,
        }
        with psycopg.connect(schema) as conn:
            row = conn.execute("select email from auth.users where id = %s", (user,)).fetchone()
            if row:
                claims["email"] = row[0]
            event = {"user_id": str(user), "claims": claims}
            hooked = conn.execute("select public.custom_access_token_hook(%s::jsonb)", (json.dumps(event),)).fetchone()
        assert hooked is not None
        claims = hooked[0]["claims"]
        claims.update(overrides or {})
        for k in drop:
            claims.pop(k, None)
        return jwt.encode(claims, key if key is not None else signing_key, algorithm=algorithm, headers={"kid": KID})

    return _mint


CRM_SEED = """
with o as (select (select id from organizations where slug = 'alfa') as a, (select id from organizations where slug = 'beta') as b)
insert into developments (id, org_id, name, city)
select '10000000-0000-0000-0000-0000000000d1'::uuid, a, 'Barrio Río', 'Encarnación' from o
union all select '10000000-0000-0000-0000-0000000000d2'::uuid, b, 'Loteo Sur', 'Posadas' from o;

insert into units (id, org_id, development_id, code, title, kind, operation, city, price)
select '20000000-0000-0000-0000-0000000000a1'::uuid, id, '10000000-0000-0000-0000-0000000000d1'::uuid, 'A-1', 'Lote 1', 'lote', 'venta', 'Encarnación', 25000
from organizations where slug = 'alfa'
union all select '20000000-0000-0000-0000-0000000000a2'::uuid, id, null, 'R-9', 'Casa reventa', 'casa', 'venta', 'Encarnación', 90000
from organizations where slug = 'alfa'
union all select '20000000-0000-0000-0000-0000000000b1'::uuid, id, '10000000-0000-0000-0000-0000000000d2'::uuid, 'B-1', 'Lote B', 'lote', 'venta', 'Posadas', 18000
from organizations where slug = 'beta';

insert into clients (id, org_id, name, phone, email)
select '30000000-0000-0000-0000-0000000000a1'::uuid, id, 'Marcos Benítez', '+595 981 555 101', null from organizations where slug = 'alfa'
union all select '30000000-0000-0000-0000-0000000000a2'::uuid, id, 'Lucía Paz', '+595 982 000 222', 'lucia@paz.test' from organizations where slug = 'alfa'
union all select '30000000-0000-0000-0000-0000000000a3'::uuid, id, 'Sin Consultas', '0983 111 333', null from organizations where slug = 'alfa'
-- Same phone as Marcos in the other organization: duplicates are per organization.
union all select '30000000-0000-0000-0000-0000000000b1'::uuid, id, 'Marcos B.', '595981555101', null from organizations where slug = 'beta';

insert into leads (id, org_id, client_id, unit_id, development_id, channel, operation, stage_id, assigned_agent_id,
                   created_at, updated_at, last_interaction_at)
select '40000000-0000-0000-0000-0000000000a1'::uuid, o.id, '30000000-0000-0000-0000-0000000000a1'::uuid, '20000000-0000-0000-0000-0000000000a1'::uuid, null,
       'whatsapp', 'compra', (select id from stages where org_id = o.id and position = 1), '{AGENT_A}'::uuid,
       now() - interval '9 days', now() - interval '2 days', now() - interval '2 days'
from organizations o where o.slug = 'alfa'
union all
select '40000000-0000-0000-0000-0000000000a2'::uuid, o.id, '30000000-0000-0000-0000-0000000000a2'::uuid, null, '10000000-0000-0000-0000-0000000000d1'::uuid,
       'web', 'compra', (select id from stages where org_id = o.id and position = 0), null,
       now() - interval '1 day', now() - interval '1 day', null
from organizations o where o.slug = 'alfa'
union all
select '40000000-0000-0000-0000-0000000000a3'::uuid, o.id, '30000000-0000-0000-0000-0000000000a1'::uuid, '20000000-0000-0000-0000-0000000000a2'::uuid, null,
       'instagram', 'alquiler', (select id from stages where org_id = o.id and kind = 'won'), '{ADMIN_A}'::uuid,
       now() - interval '30 days', now() - interval '20 days', now() - interval '20 days'
from organizations o where o.slug = 'alfa'
union all
select '40000000-0000-0000-0000-0000000000b1'::uuid, o.id, '30000000-0000-0000-0000-0000000000b1'::uuid, null, null,
       'web', 'compra', (select id from stages where org_id = o.id and position = 0), '{ADMIN_B}'::uuid,
       now() - interval '3 days', now() - interval '3 days', null
from organizations o where o.slug = 'beta';
"""


@pytest.fixture(scope="session")
def crm(schema: str) -> dict[str, str]:
    """Catalog, clients and leads in both organizations (ids below), loaded once as the table owner."""
    with psycopg.connect(schema, autocommit=True) as conn:
        conn.execute(CRM_SEED.format(AGENT_A=AGENT_A, ADMIN_A=ADMIN_A, ADMIN_B=ADMIN_B))
    return {
        "dev_a": "10000000-0000-0000-0000-0000000000d1",
        "dev_b": "10000000-0000-0000-0000-0000000000d2",
        "unit_a_lot": "20000000-0000-0000-0000-0000000000a1",
        "unit_a_resale": "20000000-0000-0000-0000-0000000000a2",
        "unit_b": "20000000-0000-0000-0000-0000000000b1",
        "marcos": "30000000-0000-0000-0000-0000000000a1",
        "lucia": "30000000-0000-0000-0000-0000000000a2",
        "no_leads": "30000000-0000-0000-0000-0000000000a3",
        "marcos_b": "30000000-0000-0000-0000-0000000000b1",
        "lead_marcos_lot": "40000000-0000-0000-0000-0000000000a1",
        "lead_lucia_dev": "40000000-0000-0000-0000-0000000000a2",
        "lead_marcos_won": "40000000-0000-0000-0000-0000000000a3",
        "lead_b": "40000000-0000-0000-0000-0000000000b1",
    }
