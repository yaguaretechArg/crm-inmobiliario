"""A Postgres to test against: TEST_DATABASE_URL (CI) or a throwaway local cluster (PG_BIN or the newest
installed). Databases get the Supabase stub and the migrations, as a migrated project would have."""

import glob
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest

REPO = Path(__file__).resolve().parents[2]
SUPABASE = REPO / "supabase"


def pg_bin() -> Path:
    if os.environ.get("PG_BIN"):
        return Path(os.environ["PG_BIN"])
    found = shutil.which("pg_dump")
    if found:
        return Path(found).parent
    candidates = sorted(glob.glob("/usr/lib/postgresql/*/bin/pg_dump"), key=lambda p: int(p.split("/")[4]))
    if not candidates:
        pytest.exit("No Postgres client to test with: set PG_BIN", returncode=2)
    return Path(candidates[-1]).parent


def with_db(url: str, name: str) -> str:
    """The same server URL pointing at database `name`."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{name}", parts.query, ""))


def psql(url: str, *args: str) -> str:
    out = subprocess.run(
        [str(pg_bin() / "psql"), url, "-X", "-q", "-v", "ON_ERROR_STOP=1", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if os.environ.get("TEST_DATABASE_URL"):
        yield os.environ["TEST_DATABASE_URL"]
        return
    bin_dir = pg_bin()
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


@pytest.fixture(scope="session")
def migrated_db(server: str) -> Callable[[str], str]:
    """Creates database `name` with the Supabase stub and every migration; returns its URL."""

    def make(name: str) -> str:
        psql(server, "-c", f'drop database if exists "{name}"', "-c", f'create database "{name}"')
        url = with_db(server, name)
        psql(url, "-f", str(SUPABASE / "tests" / "supabase_stub.sql"))
        for migration in sorted((SUPABASE / "migrations").glob("*.sql")):
            psql(url, "-f", str(migration))
        return url

    return make
