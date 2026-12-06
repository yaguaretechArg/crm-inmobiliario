"""The daily backup: what it dumps, that restore.sh brings it back whole, and how a failure shows."""

import datetime
import gzip
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import handler
from handler import BackupError, Connection, connection, dump, object_key, run

from .conftest import REPO, pg_bin, psql

RESTORE = REPO / "backup" / "restore.sh"

# A small organization with what the triggers would otherwise rewrite on a restore: old dates, the
# author of a stage change, and a lead still assigned to a member who left (only active members
# can be assigned, so inserting it again fires check_assignable).
SOURCE_DATA = """
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000a1', 'admin@a.test'), ('00000000-0000-0000-0000-0000000000a2', 'agent@a.test');
insert into auth.identities (user_id, provider, identity_data) values
  ('00000000-0000-0000-0000-0000000000a1', 'email', '{"email": "Admin@A.test"}');
select set_config('t.org', app.create_organization('alfa', 'Alfa', '{"display_name": "Alfa", "primary": "#000", "primary_ink": "#fff"}', '595')::text, false);
select app.add_member(current_setting('t.org')::uuid, '00000000-0000-0000-0000-0000000000a1', 'admin', 'Admin', 'admin@a.test');
select app.add_member(current_setting('t.org')::uuid, '00000000-0000-0000-0000-0000000000a2', 'agent', 'Agente', 'agent@a.test');
insert into developments (id, org_id, name, city, source_ref) values
  ('10000000-0000-0000-0000-0000000000a1', current_setting('t.org')::uuid, 'Barrio Río', 'Encarnación', 'dev-1');
insert into units (id, org_id, development_id, code, title, kind, operation, city, price) values
  ('20000000-0000-0000-0000-0000000000a1', current_setting('t.org')::uuid, '10000000-0000-0000-0000-0000000000a1', 'A-1', 'Lote 1', 'lote', 'venta', 'Encarnación', 1000);
insert into clients (id, org_id, name, phone, created_at) values
  ('30000000-0000-0000-0000-0000000000a1', current_setting('t.org')::uuid, 'Marcos', '0981 555 101', '2026-01-02T10:00:00Z');
insert into leads (id, org_id, client_id, unit_id, channel, operation, assigned_agent_id, created_at, updated_at) values
  ('40000000-0000-0000-0000-0000000000a1', current_setting('t.org')::uuid, '30000000-0000-0000-0000-0000000000a1',
   '20000000-0000-0000-0000-0000000000a1', 'whatsapp', 'compra', '00000000-0000-0000-0000-0000000000a2',
   '2026-01-03T10:00:00Z', '2026-01-03T10:00:00Z');
insert into interactions (org_id, lead_id, type_id, author_id, body, occurred_at, created_at)
select current_setting('t.org')::uuid, '40000000-0000-0000-0000-0000000000a1', id, '00000000-0000-0000-0000-0000000000a2',
       'Llamé', '2026-01-04T10:00:00Z', '2026-01-04T10:00:00Z'
from interaction_types where key = 'llamada';
update memberships set active = false where user_id = '00000000-0000-0000-0000-0000000000a2';
"""

COUNTS = """
select string_agg(t.table_schema || '.' || t.table_name || '=' ||
       (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', t.table_schema, t.table_name), false, true, '')))[1]::text,
       ' ' order by t.table_schema, t.table_name)
from information_schema.tables t
where t.table_type = 'BASE TABLE' and (t.table_schema = 'public' or (t.table_schema = 'auth' and t.table_name in ('users', 'identities')))
"""

KEPT = """
select l.created_at, l.assigned_agent_id, l.last_interaction_at, c.created_at, c.phone_normalized, i.created_at, i.author_id, id.email
from leads l join clients c on c.id = l.client_id join interactions i on i.lead_id = l.id
cross join auth.identities id
"""


def _env() -> dict[str, str]:
    return {**os.environ, "PATH": f"{pg_bin()}:{os.environ['PATH']}"}


@pytest.fixture(scope="module")
def source(migrated_db: Callable[[str], str]) -> str:
    url = migrated_db("backup_source")
    psql(url, "-c", SOURCE_DATA)
    return url


def _local(url: str) -> Connection:
    """Tests talk to Postgres directly (a socket URL has no host for connection() to parse)."""
    return Connection(url=url, password=None)


class TestRoundTrip:
    def test_restore_brings_every_table_back_with_the_values_triggers_would_rewrite(
        self, source: str, migrated_db: Callable[[str], str], tmp_path: Path
    ) -> None:
        out = tmp_path / "crm-data.sql.gz"
        size = dump(_local(source), out, pg_dump=str(pg_bin() / "pg_dump"))
        assert size == out.stat().st_size > 0
        text = gzip.decompress(out.read_bytes()).decode()
        assert (
            'COPY "public"."clients"' in text and 'COPY "auth"."users"' in text and 'COPY "auth"."identities"' in text
        )
        assert "CREATE TABLE" not in text  # data only: the schema comes from the migrations

        target = migrated_db("backup_target")
        restored = subprocess.run([str(RESTORE), target, str(out)], capture_output=True, text=True, env=_env())
        assert restored.returncode == 0, restored.stderr
        assert "restored: 2 1 1 1" in restored.stdout  # users, organizations, clients, leads

        assert psql(target, "-tA", "-c", COUNTS) == psql(source, "-tA", "-c", COUNTS)
        assert psql(target, "-tA", "-c", KEPT) == psql(source, "-tA", "-c", KEPT)

    def test_a_target_that_already_has_data_is_refused(
        self, source: str, migrated_db: Callable[[str], str], tmp_path: Path
    ) -> None:
        out = tmp_path / "crm-data.sql.gz"
        dump(_local(source), out, pg_dump=str(pg_bin() / "pg_dump"))
        before = psql(source, "-tA", "-c", COUNTS)
        refused = subprocess.run([str(RESTORE), source, str(out)], capture_output=True, text=True, env=_env())
        assert refused.returncode == 1
        assert "already has clients or users" in refused.stderr
        assert psql(source, "-tA", "-c", COUNTS) == before


class TestDumpFailures:
    def test_a_database_without_the_crm_fails_and_leaves_no_file(self, server: str, tmp_path: Path) -> None:
        out = tmp_path / "crm-data.sql.gz"
        with pytest.raises(BackupError, match="pg_dump failed"):
            dump(_local(server), out, pg_dump=str(pg_bin() / "pg_dump"))  # the server's default db: no auth.users
        assert not out.exists()

    def test_a_dump_that_hangs_times_out_and_leaves_no_file(self, tmp_path: Path) -> None:
        slow = tmp_path / "pg_dump"
        slow.write_text("#!/bin/sh\nsleep 30\n")
        slow.chmod(0o755)
        out = tmp_path / "crm-data.sql.gz"
        with pytest.raises(BackupError, match="took more than"):
            dump(Connection(url="postgresql://x@h/db", password="secreta"), out, pg_dump=str(slow), timeout=0.5)
        assert not out.exists()

    def test_the_password_goes_by_environment_never_in_the_command_line(self, tmp_path: Path) -> None:
        spy = tmp_path / "pg_dump"
        seen = tmp_path / "seen"
        spy.write_text(f'#!/bin/sh\necho "$@" > {seen}\necho "PGPASSWORD=$PGPASSWORD" >> {seen}\nexit 1\n')
        spy.chmod(0o755)
        conn = connection("postgresql://postgres.ref:p%40ss@aws-0-sa-east-1.pooler.supabase.com:6543/postgres")
        with pytest.raises(BackupError):
            dump(conn, tmp_path / "out.sql.gz", pg_dump=str(spy))
        args, env = seen.read_text().splitlines()
        assert "p@ss" not in args and "p%40ss" not in args
        assert env == "PGPASSWORD=p@ss"


class TestConnection:
    def test_the_transaction_pooler_becomes_the_session_pooler(self) -> None:
        conn = connection("postgresql://postgres.ref:se%2Fcret@aws-0-sa-east-1.pooler.supabase.com:6543/postgres")
        assert conn.url == "postgresql://postgres.ref@aws-0-sa-east-1.pooler.supabase.com:5432/postgres"
        assert conn.password == "se/cret"

    def test_other_hosts_and_ports_are_kept(self) -> None:
        assert connection("postgres://u:p@db.example.com:6543/x").url == "postgres://u@db.example.com:6543/x"
        assert connection("postgresql://u@localhost/x").password is None

    @pytest.mark.parametrize("bad", ["", "not a url", "mysql://u:p@h/db", "postgresql:///only-a-path"])
    def test_a_secret_that_is_not_a_postgres_url_is_refused(self, bad: str) -> None:
        with pytest.raises(BackupError, match="not a Postgres URL"):
            connection(bad)

    def test_the_object_key_is_dated_in_utc(self) -> None:
        paraguay = datetime.timezone(datetime.timedelta(hours=-3))
        assert (
            object_key(datetime.datetime(2026, 12, 5, 23, 30, tzinfo=paraguay)) == "2026/12/06/crm-data-023000Z.sql.gz"
        )


class Fake:
    def __init__(self, secret: str = "postgresql://u:p@h/db") -> None:
        self.secret = secret
        self.uploads: list[tuple[str, str, str, dict[str, Any]]] = []
        self.metrics: list[dict[str, Any]] = []

    def get_secret_value(self, SecretId: str) -> dict[str, str]:
        assert SecretId == "crm-inmobiliario/database-url"
        return {"SecretString": self.secret}

    def upload_file(self, path: str, bucket: str, key: str, ExtraArgs: dict[str, Any]) -> None:
        assert Path(path).exists()
        self.uploads.append((path, bucket, key, ExtraArgs))

    def put_metric_data(self, **kwargs: Any) -> None:
        self.metrics.append(kwargs)


class TestRun:
    NOW = datetime.datetime(2026, 12, 6, 6, 0, tzinfo=datetime.UTC)

    def test_uploads_encrypted_and_reports_success(
        self, source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = Fake()
        monkeypatch.setattr(handler, "connection", lambda _secret: _local(source))
        result = run(fake, fake, fake, secret_id="crm-inmobiliario/database-url", bucket="b", now=self.NOW,
                     workdir=tmp_path, pg_dump=str(pg_bin() / "pg_dump"))  # fmt: skip
        [(_, bucket, key, extra)] = fake.uploads
        assert (bucket, key, extra) == ("b", "2026/12/06/crm-data-060000Z.sql.gz", {"ServerSideEncryption": "AES256"})
        [metric] = fake.metrics
        assert metric["Namespace"] == "CrmInmobiliario/Backup"
        assert metric["MetricData"][0] == {"MetricName": "BackupSucceeded", "Value": 1, "Unit": "Count"}
        assert result["bytes"] > 0
        assert list(tmp_path.iterdir()) == []  # the local copy is removed

    def test_a_failed_dump_uploads_nothing_and_reports_no_success(
        self, server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = Fake()
        monkeypatch.setattr(handler, "connection", lambda _secret: _local(server))
        with pytest.raises(BackupError):
            run(fake, fake, fake, secret_id="crm-inmobiliario/database-url", bucket="b", now=self.NOW,
                workdir=tmp_path, pg_dump=str(pg_bin() / "pg_dump"))  # fmt: skip
        assert fake.uploads == [] and fake.metrics == []
        assert list(tmp_path.iterdir()) == []

    def test_a_failed_upload_reports_no_success_and_removes_the_copy(
        self, source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class FailingS3(Fake):
            def upload_file(self, path: str, bucket: str, key: str, ExtraArgs: dict[str, Any]) -> None:
                raise RuntimeError("S3 is down")

        fake, s3 = Fake(), FailingS3()
        monkeypatch.setattr(handler, "connection", lambda _secret: _local(source))
        with pytest.raises(RuntimeError, match="S3 is down"):
            run(fake, s3, fake, secret_id="crm-inmobiliario/database-url", bucket="b", now=self.NOW,
                workdir=tmp_path, pg_dump=str(pg_bin() / "pg_dump"))  # fmt: skip
        assert fake.metrics == []
        assert list(tmp_path.iterdir()) == []
