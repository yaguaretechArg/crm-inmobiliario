"""Imports a surveyed catalog (developments and units) into an organization, with its photos.

    cd api && uv run python -m crm_api.catalog_import --org solari \\
        --catalog ../web/src/mocks/fixtures/solari.json --photos ../web/public

The data is a JSON file, not code: {"developments": [...], "units": [...]} as in the mock fixture
(other keys are ignored; Aguavista lots come with the module). It can run again:
- developments are matched by `source_ref` (their id on the surveyed website), units by `code`;
- what the file describes is updated (name, texts, price, area...), but a unit's `status` is only set
  when the unit is created: once agents use the CRM, reservations and sales are theirs.

Photos (`cover_url` relative to --photos) go to the public bucket `org-public/<org_id>/...` first;
the rows are then written in one transaction, so a failure leaves the database as it was (photos
already uploaded are simply replaced next time).

Environment (never in the repo; see supabase/README.md → Catálogo):
- DATABASE_URL: Postgres as the table owner (the pooler URL of the project), bypasses RLS.
- SUPABASE_URL and SUPABASE_SECRET_KEY: only to upload photos (not needed with --skip-photos).
"""

import argparse
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args
from urllib.parse import quote

import psycopg
from psycopg.rows import dict_row

from .schemas import Currency, UnitKind, UnitOperation, UnitStatus

Upload = Callable[[str, Path], None]  # (object path in org-public, local file)


class CatalogImportError(Exception):
    """The catalog cannot be imported (bad input or missing configuration): nothing was written."""


@dataclass
class Result:
    developments: int
    units: int
    photos: int


def storage_uploader(supabase_url: str, secret_key: str, timeout: float = 30) -> Upload:
    """Uploads to org-public with the service key (sb_secret keys go only in the apikey header)."""
    base = supabase_url.rstrip("/") + "/storage/v1/object/org-public/"

    def upload(path: str, file: Path) -> None:
        req = urllib.request.Request(  # noqa: S310 (the URL is the project's, from the environment)
            base + quote(path),
            data=file.read_bytes(),
            method="POST",
            headers={
                "apikey": secret_key,
                "x-upsert": "true",
                "content-type": mimetypes.guess_type(file.name)[0] or "application/octet-stream",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                status = resp.status
        except urllib.error.HTTPError as e:
            status = e.code
            e.close()  # the error carries the open response
        except (urllib.error.URLError, TimeoutError) as e:
            raise CatalogImportError(f"cannot reach Storage for {path}: {e}") from e
        if status >= 300:
            raise CatalogImportError(f"Storage answered {status} for {path}")

    return upload


def _text(row: dict[str, Any], key: str, where: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CatalogImportError(f"{where}: `{key}` must be a non-empty text")
    return value.strip()


def _optional(row: dict[str, Any], key: str, where: str) -> str | None:
    return None if row.get(key) is None else _text(row, key, where)


def _choice(row: dict[str, Any], key: str, where: str, allowed: tuple[str, ...], default: str | None = None) -> str:
    value = row.get(key, default)
    if value not in allowed:
        raise CatalogImportError(f"{where}: `{key}` must be one of {', '.join(allowed)} (got {value!r})")
    return str(value)


def _number(row: dict[str, Any], key: str, where: str) -> float | None:
    value = row.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CatalogImportError(f"{where}: `{key}` must be a number or null")
    return float(value)


def _photo(row: dict[str, Any], photos: Path | None, where: str) -> Path | None:
    url = row.get("cover_url")
    if url is None or photos is None:
        return None
    if not isinstance(url, str) or not url.startswith("/") or ".." in url:
        raise CatalogImportError(f"{where}: `cover_url` must be a path like /mock-storage/...")
    file = photos / url.lstrip("/")
    if not file.is_file():
        raise CatalogImportError(f"{where}: photo not found: {file}")
    return file


def load(path: Path) -> dict[str, list[dict[str, Any]]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CatalogImportError(f"cannot read {path}: {e}") from e
    if not isinstance(data, dict):
        raise CatalogImportError("the catalog must be an object with `developments` and `units`")
    out: dict[str, list[dict[str, Any]]] = {}
    for key in ("developments", "units"):
        rows = data.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise CatalogImportError(f"`{key}` must be a list of objects")
        out[key] = rows
    return out


def import_catalog(
    database_url: str,
    org_slug: str,
    catalog: dict[str, list[dict[str, Any]]],
    photos: Path | None,
    upload: Upload | None,
) -> Result:
    """Validates everything, uploads the photos, then writes all rows in one transaction."""
    # Autocommit: no transaction stays open while the photos upload; the rows are written in an
    # explicit one below. No prepared statements: the Supabase pooler (transaction mode) has none.
    with psycopg.connect(database_url, row_factory=dict_row, autocommit=True, prepare_threshold=None) as conn:
        org = conn.execute("select id from public.organizations where slug = %s", (org_slug.lower(),)).fetchone()
        if org is None:
            raise CatalogImportError(f"no organization with slug {org_slug!r} (create it first: supabase/README.md)")
        org_id = str(org["id"])

        devs: list[dict[str, Any]] = []
        refs: set[str] = set()
        for i, row in enumerate(catalog["developments"]):
            where = f"developments[{i}]"
            ref = _text(row, "id", where)
            if ref in refs:
                raise CatalogImportError(f"{where}: repeated id {ref!r}")
            refs.add(ref)
            photo = _photo(row, photos, where)
            devs.append(
                {
                    "ref": ref,
                    "name": _text(row, "name", where),
                    "city": _text(row, "city", where),
                    "address": _optional(row, "address", where),
                    "status": _optional(row, "status", where),
                    "description": row.get("description") if isinstance(row.get("description"), str) else "",
                    "financing": _optional(row, "financing", where),
                    "photo": photo,
                    "cover_path": f"{org_id}/developments/{ref}{photo.suffix}" if photo else None,
                }
            )

        units: list[dict[str, Any]] = []
        codes: set[str] = set()
        for i, row in enumerate(catalog["units"]):
            where = f"units[{i}]"
            code = _text(row, "code", where)
            if code in codes:
                raise CatalogImportError(f"{where}: repeated code {code!r}")
            codes.add(code)
            dev_ref = row.get("development_id")
            if dev_ref is not None and dev_ref not in refs:
                raise CatalogImportError(f"{where}: development {dev_ref!r} is not in the file")
            photo = _photo(row, photos, where)
            name = _optional(row, "id", where) or code.lstrip("#")
            units.append(
                {
                    "code": code,
                    "dev_ref": dev_ref,
                    "title": _text(row, "title", where),
                    "kind": _choice(row, "kind", where, get_args(UnitKind)),
                    "operation": _choice(row, "operation", where, get_args(UnitOperation)),
                    "status": _choice(row, "status", where, get_args(UnitStatus), "disponible"),
                    "city": _text(row, "city", where),
                    "area_m2": _number(row, "area_m2", where),
                    "price": _number(row, "price", where),
                    "currency": _choice(row, "currency", where, get_args(Currency), "USD"),
                    "photo": photo,
                    "cover_path": f"{org_id}/units/{name}{photo.suffix}" if photo else None,
                }
            )

        uploaded = 0
        pending = [r for r in devs + units if r["photo"] is not None]
        if pending and upload is None:
            raise CatalogImportError("photos need SUPABASE_URL and SUPABASE_SECRET_KEY (or run with --skip-photos)")
        for r in pending:
            try:
                upload(r["cover_path"], r["photo"])  # type: ignore[misc]
            except CatalogImportError as e:
                # The database is untouched; the photos already up are replaced by the next run.
                raise CatalogImportError(f"{e} ({uploaded} photos were already uploaded, none of the rows)") from e
            uploaded += 1

        with conn.transaction():
            dev_ids: dict[str, Any] = {}
            for d in devs:
                saved = conn.execute(
                    """
                    insert into public.developments
                      (org_id, source_ref, name, city, address, status, description, financing, cover_path)
                    values (%(org)s, %(ref)s, %(name)s, %(city)s, %(address)s, %(status)s, %(description)s,
                            %(financing)s, %(cover_path)s)
                    on conflict (org_id, source_ref) do update set
                      name = excluded.name, city = excluded.city, address = excluded.address,
                      status = excluded.status, description = excluded.description,
                      financing = excluded.financing,
                      cover_path = coalesce(excluded.cover_path, public.developments.cover_path),
                      updated_at = now()
                    returning id
                    """,
                    {**d, "org": org_id},
                ).fetchone()
                if saved is None:  # insert ... on conflict do update always returns the row
                    raise RuntimeError("developments upsert returned nothing")
                dev_ids[d["ref"]] = saved["id"]
            for u in units:
                conn.execute(
                    """
                    insert into public.units
                      (org_id, development_id, code, title, kind, operation, status, city, area_m2, price,
                       currency, cover_path)
                    values (%(org)s, %(dev)s, %(code)s, %(title)s, %(kind)s, %(operation)s, %(status)s, %(city)s,
                            %(area_m2)s, %(price)s, %(currency)s, %(cover_path)s)
                    on conflict (org_id, code) do update set
                      development_id = excluded.development_id, title = excluded.title, kind = excluded.kind,
                      operation = excluded.operation, city = excluded.city, area_m2 = excluded.area_m2,
                      price = excluded.price, currency = excluded.currency,
                      cover_path = coalesce(excluded.cover_path, public.units.cover_path),
                      updated_at = now()
                    """,
                    {**u, "org": org_id, "dev": dev_ids.get(u["dev_ref"])},
                )
            # Checked before committing: a mismatch rolls everything back.
            counted = conn.execute(
                """
            select
              (select count(*) from public.developments
               where org_id = %(org)s and source_ref = any(%(refs)s)) as devs,
              (select count(*) from public.units where org_id = %(org)s and code = any(%(codes)s)) as units
            """,
                {"org": org_id, "refs": list(refs), "codes": list(codes)},
            ).fetchone()
            if counted is None or (counted["devs"], counted["units"]) != (len(devs), len(units)):
                raise CatalogImportError(f"the counts do not match the file after writing: {counted}")
    return Result(developments=len(devs), units=len(units), photos=uploaded)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import a surveyed catalog into an organization.")
    parser.add_argument("--org", required=True, help="organization slug")
    parser.add_argument("--catalog", required=True, type=Path, help="JSON with developments and units")
    parser.add_argument("--photos", type=Path, help="folder the photos' cover_url are relative to")
    parser.add_argument("--skip-photos", action="store_true", help="import the rows without photos")
    args = parser.parse_args(argv)

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        print("DATABASE_URL is missing (see supabase/README.md → Catálogo)", file=sys.stderr)
        return 2
    upload: Upload | None = None
    photos = None if args.skip_photos else args.photos
    if photos is not None:
        url, key = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_SECRET_KEY", "").strip()
        if not url.startswith("https://") and not url.startswith("http://127.0.0.1"):
            print("SUPABASE_URL is missing or not https", file=sys.stderr)
            return 2
        if not key:
            print("SUPABASE_SECRET_KEY is missing", file=sys.stderr)
            return 2
        upload = storage_uploader(url, key)
    try:
        result = import_catalog(database_url, args.org, load(args.catalog), photos, upload)
    except CatalogImportError as e:
        print(f"Nothing imported: {e}", file=sys.stderr)
        return 1
    print(f"Imported {result.developments} developments and {result.units} units ({result.photos} photos).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
