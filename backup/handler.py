"""Daily backup of the CRM's data to S3 (a Lambda that EventBridge runs once a day). See backup/README.md.

What it saves is the data, not the schema (the schema is supabase/migrations): every table of `public`,
plus `auth.users` and `auth.identities` so people can sign in again with their email. One gzipped SQL
file per run, `s3://<bucket>/YYYY/MM/DD/crm-data-HHMMSSZ.sql.gz`, restored with backup/restore.sh.

The database URL is read from Secrets Manager when it runs (not from the Lambda's configuration, where
it would sit in plain text). Supabase's transaction pooler (port 6543) cannot run pg_dump, so the same
pooler is used in session mode (port 5432).

On success it publishes the metric CrmInmobiliario/Backup BackupSucceeded = 1; an alarm fires when
26 hours go by without one, and another when the function fails (backup/template.yaml).
"""

import datetime
import gzip
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)

TABLES = ("public.*", "auth.users", "auth.identities")
METRIC_NAMESPACE = "CrmInmobiliario/Backup"
DUMP_TIMEOUT = 240  # seconds; the function's timeout is 300 (template.yaml)
SESSION_POOLER_PORT = 5432
TRANSACTION_POOLER_PORT = 6543


class BackupError(Exception):
    """The backup could not be made; nothing was uploaded."""


@dataclass
class Connection:
    """libpq connection data with the password apart, so it never shows in a command line."""

    url: str  # without the password
    password: str | None


def connection(database_url: str) -> Connection:
    """The URL from the secret, in session mode when it is Supabase's transaction pooler."""
    parts = urlsplit(database_url.strip())
    if parts.scheme not in ("postgres", "postgresql") or not parts.hostname:
        raise BackupError("the database secret is not a Postgres URL")
    port = parts.port
    if parts.hostname.endswith(".pooler.supabase.com") and port == TRANSACTION_POOLER_PORT:
        port = SESSION_POOLER_PORT
    user = parts.username or ""
    netloc = f"{user}@{parts.hostname}" if user else parts.hostname
    if port:
        netloc += f":{port}"
    password = unquote(parts.password) if parts.password is not None else None
    return Connection(url=urlunsplit((parts.scheme, netloc, parts.path, parts.query, "")), password=password)


def object_key(now: datetime.datetime) -> str:
    return now.astimezone(datetime.UTC).strftime("%Y/%m/%d/crm-data-%H%M%SZ.sql.gz")


def dump(conn: Connection, out: Path, pg_dump: str = "pg_dump", timeout: float = DUMP_TIMEOUT) -> int:
    """Writes the data as gzipped SQL to `out`; returns its size. Raises BackupError (and leaves no file)."""
    cmd = [pg_dump, "--data-only", "--no-owner", "--no-privileges", "--quote-all-identifiers", "--strict-names"]
    for table in TABLES:
        cmd += ["--table", table]
    cmd += ["--dbname", conn.url]
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PGCONNECT_TIMEOUT": "15", "PGAPPNAME": "crm-backup"}
    if conn.password is not None:
        env["PGPASSWORD"] = conn.password
    try:
        with gzip.open(out, "wb") as gz:
            proc = subprocess.run(  # noqa: S603 (fixed command; the URL comes from our own secret)
                cmd, capture_output=True, env=env, timeout=timeout, check=False
            )
            if proc.returncode != 0:
                raise BackupError(f"pg_dump failed: {proc.stderr.decode(errors='replace').strip()[-500:]}")
            if b'COPY "public"."clients"' not in proc.stdout:
                raise BackupError("the dump has no public.clients: wrong database?")
            gz.write(proc.stdout)
    except subprocess.TimeoutExpired as e:
        out.unlink(missing_ok=True)
        raise BackupError(f"pg_dump took more than {timeout:.0f} s") from e
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return out.stat().st_size


def run(
    secrets: Any,
    s3: Any,
    cloudwatch: Any,
    *,
    secret_id: str,
    bucket: str,
    now: datetime.datetime,
    workdir: Path,
    pg_dump: str = "pg_dump",
) -> dict[str, Any]:
    """One backup: dump, upload, success metric. Any failure raises (the function then fails and alarms)."""
    secret = secrets.get_secret_value(SecretId=secret_id)["SecretString"]
    key = object_key(now)
    out = workdir / "crm-data.sql.gz"
    try:
        size = dump(connection(secret), out, pg_dump=pg_dump)
        s3.upload_file(str(out), bucket, key, ExtraArgs={"ServerSideEncryption": "AES256"})
    finally:
        out.unlink(missing_ok=True)
    cloudwatch.put_metric_data(
        Namespace=METRIC_NAMESPACE,
        MetricData=[
            {"MetricName": "BackupSucceeded", "Value": 1, "Unit": "Count"},
            {"MetricName": "BackupBytes", "Value": size, "Unit": "Bytes"},
        ],
    )
    log.info("backup uploaded to s3://%s/%s (%d bytes)", bucket, key, size)
    return {"bucket": bucket, "key": key, "bytes": size}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    workdir = Path("/tmp/backup")  # noqa: S108 (Lambda's only writable folder)
    shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True)
    return run(
        boto3.client("secretsmanager"),
        boto3.client("s3"),
        boto3.client("cloudwatch"),
        secret_id=os.environ["DATABASE_SECRET_ID"],
        bucket=os.environ["BACKUP_BUCKET"],
        now=datetime.datetime.now(datetime.UTC),
        workdir=workdir,
    )
