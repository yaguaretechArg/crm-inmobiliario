"""Catalog: developments and units (read only; the catalog is imported, see supabase/seed)."""

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from psycopg import sql

from ..auth import Caller, get_caller
from ..db import Database
from ..errors import not_found
from ..leads_sql import as_uuid, like_pattern, query_text
from ..schemas import MAX_SEARCH, Development, DevelopmentDetail, Unit, UnitKind, UnitOperation, UnitStatus
from ..settings import Settings

router = APIRouter(tags=["catálogo"])

DEVELOPMENTS = sql.SQL("""
select d.id, d.name, d.city, d.address, d.status, d.cover_path, d.description, d.financing,
       count(u.id) as unit_count,
       count(u.id) filter (where u.status = 'disponible') as available_count
from public.developments d
left join public.units u on u.development_id = d.id
""")

# Open leads on the development or on any of its units (same rule as the leads filter).
OPEN_LEADS = sql.SQL("""
select count(*) as n
from public.leads l
join public.stages s on s.id = l.stage_id and s.kind = 'open'
left join public.units u on u.id = l.unit_id
where l.development_id = %s or u.development_id = %s
""")

UNITS = sql.SQL("""
select u.id, u.code, u.title, u.kind, u.operation, u.status, u.city, u.area_m2, u.price, u.currency,
       u.development_id, u.cover_path
from public.units u
""")


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _cover_url(request: Request, path: str | None) -> str | None:
    """Public URL of a photo in the bucket `org-public` (the column keeps `<org_id>/...`)."""
    if not path:
        return None
    settings: Settings = request.app.state.settings
    return f"{settings.public_files_url}/{quote(path)}"


def _development(request: Request, row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "cover_url": _cover_url(request, row["cover_path"])}


def _unit(request: Request, row: dict[str, Any]) -> Unit:
    return Unit.model_validate({**row, "cover_url": _cover_url(request, row["cover_path"])})


def _where(conds: list[sql.Composable]) -> sql.Composable:
    return sql.SQL("where {}").format(sql.SQL(" and ").join(conds)) if conds else sql.SQL("")


@router.get("/developments", response_model=list[Development], operation_id="listDevelopments")
def list_developments(
    request: Request, q: str | None = None, city: str | None = None, caller: Caller = Depends(get_caller)
) -> list[Development]:
    """Desarrollos de la organización, con cuántas unidades tiene y cuántas están disponibles."""
    text = query_text(q, "q", "Búsqueda", MAX_SEARCH)
    city_text = query_text(city, "city", "Ciudad", MAX_SEARCH)
    conds: list[sql.Composable] = []
    params: list[Any] = []
    if text:
        conds.append(sql.SQL("(d.name ilike %s or d.city ilike %s)"))
        params += [like_pattern(text), like_pattern(text)]
    if city_text:
        conds.append(sql.SQL("d.city = %s"))
        params.append(city_text)
    query = sql.SQL("{} {} group by d.id order by lower(d.name), d.id").format(DEVELOPMENTS, _where(conds))
    with _db(request).member_tx(caller) as conn:
        rows = conn.execute(query, params).fetchall()
    return [Development.model_validate(_development(request, r)) for r in rows]


@router.get("/developments/{development_id}", response_model=DevelopmentDetail, operation_id="getDevelopment")
def get_development(development_id: str, request: Request, caller: Caller = Depends(get_caller)) -> DevelopmentDetail:
    did = as_uuid(development_id)
    if did is None:
        raise not_found()
    with _db(request).member_tx(caller) as conn:
        row = conn.execute(sql.SQL("{} where d.id = %s group by d.id").format(DEVELOPMENTS), (did,)).fetchone()
        if row is None:
            raise not_found()
        open_leads = conn.execute(OPEN_LEADS, (did, did)).fetchone()
    return DevelopmentDetail.model_validate(
        {**_development(request, row), "open_lead_count": open_leads["n"] if open_leads else 0}
    )


@router.get("/units", response_model=list[Unit], operation_id="listUnits")
def list_units(
    request: Request,
    development_id: str | None = None,
    kind: UnitKind | None = None,
    status: UnitStatus | None = None,
    operation: UnitOperation | None = None,
    q: str | None = None,
    caller: Caller = Depends(get_caller),
) -> list[Unit]:
    """Unidades de un desarrollo (`development_id`), reventas sueltas (`none`) o todas."""
    text = query_text(q, "q", "Búsqueda", MAX_SEARCH)
    conds: list[sql.Composable] = []
    params: list[Any] = []
    if development_id is not None:
        if development_id == "none":
            conds.append(sql.SQL("u.development_id is null"))
        else:
            did = as_uuid(development_id)
            if did is None:  # not an id: it cannot match anything
                return []
            conds.append(sql.SQL("u.development_id = %s"))
            params.append(did)
    for column, value in (("kind", kind), ("status", status), ("operation", operation)):
        if value is not None:
            conds.append(sql.SQL("{} = %s").format(sql.Identifier("u", column)))
            params.append(value)
    if text:
        conds.append(sql.SQL("(u.title ilike %s or u.code ilike %s or u.city ilike %s)"))
        params += [like_pattern(text)] * 3
    query = sql.SQL("{} {} order by u.code, u.id").format(UNITS, _where(conds))
    with _db(request).member_tx(caller) as conn:
        rows = conn.execute(query, params).fetchall()
    return [_unit(request, r) for r in rows]


@router.get("/units/{unit_id}", response_model=Unit, operation_id="getUnit")
def get_unit(unit_id: str, request: Request, caller: Caller = Depends(get_caller)) -> Unit:
    uid = as_uuid(unit_id)
    if uid is None:
        raise not_found()
    with _db(request).member_tx(caller) as conn:
        row = conn.execute(sql.SQL("{} where u.id = %s").format(UNITS), (uid,)).fetchone()
    if row is None:
        raise not_found()
    return _unit(request, row)
