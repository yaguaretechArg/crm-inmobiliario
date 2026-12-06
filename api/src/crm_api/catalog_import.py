"""Imports a surveyed catalog (developments, units and the Aguavista plan) into an organization.

    cd api && uv run python -m crm_api.catalog_import --org solari \\
        --catalog ../web/src/mocks/fixtures/solari.json --photos ../web/public

The data is a JSON file, not code, as in the mock fixture: {"developments": [...], "units": [...],
"aguavista_lots": [...], "aguavista_plan": {...}} (the last two optional; other keys are ignored).
It can run again:
- developments are matched by `source_ref` (their id on the surveyed website), units by `code`,
  lots by their unit;
- what the file describes is updated (name, texts, price, area, polygon...), but a unit's `status` is
  only set when the unit is created: once agents use the CRM, reservations and sales are theirs.
- Lots marked `"sample": true` were made up for the demo: neither they nor their units are imported.
- The plan goes to the module's config (organization_modules); the import never turns the module on.

Photos (`cover_url`, and the plan's `image_url`, relative to --photos) go to the public bucket
`org-public/<org_id>/...` first; the rows are then written in one transaction, so a failure leaves
the database as it was (photos already uploaded are simply replaced next time).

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
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter, ValidationError

from .schemas import Currency, FinancingPlan, Sector, UnitKind, UnitOperation, UnitStatus

Upload = Callable[[str, Path], None]  # (object path in org-public, local file)


class CatalogImportError(Exception):
    """The catalog cannot be imported (bad input or missing configuration): nothing was written."""


@dataclass
class Result:
    developments: int
    units: int
    photos: int
    lots: int = 0
    plan: bool = False
    skipped_samples: int = 0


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


def load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CatalogImportError(f"cannot read {path}: {e}") from e
    if not isinstance(data, dict):
        raise CatalogImportError("the catalog must be an object with `developments` and `units`")
    out: dict[str, Any] = {}
    for key in ("developments", "units", "aguavista_lots"):
        rows = data.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise CatalogImportError(f"`{key}` must be a list of objects")
        out[key] = rows
    plan = data.get("aguavista_plan")
    if plan is not None and not isinstance(plan, dict):
        raise CatalogImportError("`aguavista_plan` must be an object")
    out["aguavista_plan"] = plan
    return out


def _polygon(value: Any, where: str) -> list[list[float]] | None:
    """[[x, y], ...] normalized 0 to 1 over the plan image, at least 3 points; null = not drawn yet."""
    if value is None:
        return None
    if not isinstance(value, list) or len(value) < 3:
        raise CatalogImportError(f"{where}: `polygon` must be null or a list of at least 3 [x, y] points")
    points: list[list[float]] = []
    for point in value:
        if (
            not isinstance(point, list)
            or len(point) != 2
            or not all(isinstance(c, int | float) and not isinstance(c, bool) and 0 <= c <= 1 for c in point)
        ):
            raise CatalogImportError(f"{where}: every polygon point must be [x, y] between 0 and 1")
        points.append([float(point[0]), float(point[1])])
    return points


def import_catalog(
    database_url: str,
    org_slug: str,
    catalog: dict[str, Any],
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

        lots_in: list[dict[str, Any]] = catalog.get("aguavista_lots", [])
        samples = {lot.get("unit_id") for lot in lots_in if lot.get("sample") is True}

        units: list[dict[str, Any]] = []
        codes: set[str] = set()
        skipped = 0
        for i, row in enumerate(catalog["units"]):
            where = f"units[{i}]"
            code = _text(row, "code", where)
            # The unit's reference in the file, computed once: lots point to it, samples are skipped by it,
            # and it names the photo.
            ref = _optional(row, "id", where) or code.lstrip("#")
            if ref in samples:  # made up for the demo
                skipped += 1
                continue
            if code in codes:
                raise CatalogImportError(f"{where}: repeated code {code!r}")
            codes.add(code)
            dev_ref = row.get("development_id")
            if dev_ref is not None and dev_ref not in refs:
                raise CatalogImportError(f"{where}: development {dev_ref!r} is not in the file")
            photo = _photo(row, photos, where)
            units.append(
                {
                    "ref": ref,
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
                    "cover_path": f"{org_id}/units/{ref}{photo.suffix}" if photo else None,
                }
            )

        unit_refs = {u["ref"] for u in units}
        lots: list[dict[str, Any]] = []
        for i, row in enumerate(lots_in):
            where = f"aguavista_lots[{i}]"
            if row.get("sample") is True:
                continue
            unit_ref = row.get("unit_id")
            if unit_ref not in unit_refs or any(lot["ref"] == unit_ref for lot in lots):
                raise CatalogImportError(f"{where}: unit {unit_ref!r} is not in the file or has two lots")
            features = row.get("features", [])
            if not isinstance(features, list) or not all(isinstance(f, str) for f in features):
                raise CatalogImportError(f"{where}: `features` must be a list of texts")
            approximate = row.get("approximate", False)
            if not isinstance(approximate, bool):
                raise CatalogImportError(f"{where}: `approximate` must be true or false")
            lots.append(
                {
                    "ref": unit_ref,
                    "number": _text(row, "number", where),
                    "block": _text(row, "block", where),
                    "sector": _text(row, "sector", where),
                    "front_m": _number(row, "front_m", where),
                    "features": features,
                    "polygon": _polygon(row.get("polygon"), where),
                    "approximate": approximate,
                }
            )

        plan: dict[str, Any] | None = None
        plan_in = catalog.get("aguavista_plan")
        if plan_in is not None:
            where = "aguavista_plan"
            if plan_in.get("development_id") not in refs:
                raise CatalogImportError(f"{where}: development {plan_in.get('development_id')!r} is not in the file")
            size = (plan_in.get("image_width"), plan_in.get("image_height"))
            if not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in size):
                raise CatalogImportError(f"{where}: `image_width` and `image_height` must be positive integers")
            try:
                sectors = TypeAdapter(list[Sector]).validate_python(plan_in.get("sectors"))
                financing = TypeAdapter(list[FinancingPlan]).validate_python(plan_in.get("financing_plans"))
            except ValidationError as e:
                raise CatalogImportError(f"{where}: invalid sectors or financing_plans: {e.errors()[0]['msg']}") from e
            image = _photo({"cover_url": plan_in.get("image_url")}, photos, f"{where}.image_url")
            image_path = f"{org_id}/aguavista/plan{image.suffix}" if image else None
            if image_path is None:  # --skip-photos: keep the image already uploaded, if any
                stored = conn.execute(
                    "select config ->> 'image_path' as path from public.organization_modules"
                    " where org_id = %s and module_key = 'aguavista'",
                    (org_id,),
                ).fetchone()
                image_path = stored["path"] if stored else None
                if not image_path:
                    raise CatalogImportError(f"{where}: the plan needs its image (run without --skip-photos)")
            plan = {
                "dev_ref": plan_in["development_id"],
                "photo": image,
                "cover_path": image_path,
                "config": {
                    "image_path": image_path,
                    "image_width": size[0],
                    "image_height": size[1],
                    "sectors": [x.model_dump() for x in sectors],
                    "financing_plans": [x.model_dump() for x in financing],
                },
            }

        uploaded = 0
        pending = [r for r in [*devs, *units, plan] if r is not None and r["photo"] is not None]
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
            unit_ids: dict[str, Any] = {}
            for u in units:
                saved = conn.execute(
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
                    returning id
                    """,
                    {**u, "org": org_id, "dev": dev_ids.get(u["dev_ref"])},
                ).fetchone()
                if saved is None:
                    raise RuntimeError("units upsert returned nothing")
                unit_ids[u["ref"]] = saved["id"]
            for lot in lots:
                conn.execute(
                    """
                    insert into public.aguavista_lots
                      (unit_id, org_id, number, block, sector, front_m, features, polygon, approximate)
                    values (%(unit)s, %(org)s, %(number)s, %(block)s, %(sector)s, %(front_m)s, %(features)s,
                            %(polygon)s, %(approximate)s)
                    on conflict (unit_id) do update set
                      number = excluded.number, block = excluded.block, sector = excluded.sector,
                      front_m = excluded.front_m, features = excluded.features, polygon = excluded.polygon,
                      approximate = excluded.approximate
                    """,
                    {
                        **lot,
                        "unit": unit_ids[lot["ref"]],
                        "org": org_id,
                        "polygon": Jsonb(lot["polygon"]) if lot["polygon"] is not None else None,
                    },
                )
            if plan is not None:
                # The config only; whether the module is on stays as it was (a step of the onboarding).
                conn.execute(
                    """
                    insert into public.organization_modules (org_id, module_key, enabled, config)
                    values (%s, 'aguavista', false, %s)
                    on conflict (org_id, module_key) do update set config = excluded.config
                    """,
                    (org_id, Jsonb({"development_id": str(dev_ids[plan["dev_ref"]]), **plan["config"]})),
                )
            # Checked before committing: a mismatch rolls everything back.
            counted = conn.execute(
                """
            select
              (select count(*) from public.developments
               where org_id = %(org)s and source_ref = any(%(refs)s)) as devs,
              (select count(*) from public.units where org_id = %(org)s and code = any(%(codes)s)) as units,
              (select count(*) from public.aguavista_lots where org_id = %(org)s and unit_id = any(%(lots)s)) as lots
            """,
                {
                    "org": org_id,
                    "refs": list(refs),
                    "codes": [u["code"] for u in units],
                    "lots": [unit_ids[lot["ref"]] for lot in lots],
                },
            ).fetchone()
            expected = (len(devs), len(units), len(lots))
            if counted is None or (counted["devs"], counted["units"], counted["lots"]) != expected:
                raise CatalogImportError(f"the counts do not match the file after writing: {counted}")
    return Result(
        developments=len(devs),
        units=len(units),
        photos=uploaded,
        lots=len(lots),
        plan=plan is not None,
        skipped_samples=skipped,
    )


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
    print(
        f"Imported {result.developments} developments and {result.units} units ({result.photos} photos), "
        f"{result.lots} Aguavista lots{' and the plan' if result.plan else ''}; "
        f"skipped {result.skipped_samples} sample units of the demo."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
