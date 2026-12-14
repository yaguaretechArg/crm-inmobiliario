"""Module `aguavista`: the master plan of a development, its lots and their status (Solari only)."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from psycopg import sql
from pydantic import ValidationError

from ..db import Conn
from ..errors import not_found
from ..leads_sql import as_uuid
from ..modules import public_config, public_url, require_module
from ..schemas import AguavistaLot, AguavistaPlan, LotStatusInput
from ..settings import Settings

log = logging.getLogger("crm_api")

router = APIRouter(prefix="/modules/aguavista", tags=["catálogo"])
aguavista = Depends(require_module("aguavista"), scope="function")

LOTS = sql.SQL("""
select u.id as unit_id, l.number, l.block, l.sector,
       case when u.kind = 'lote' then 'lote' else 'casa' end as kind,
       u.area_m2, l.front_m, u.price, u.currency, u.status, l.features, l.polygon, l.approximate, u.cover_path,
       sc.from_status as change_from, sc.to_status as change_to, sc.changed_at as change_at, sc.by_id, sc.by_name,
       (select count(*) from public.leads le
        join public.stages s on s.id = le.stage_id and s.kind = 'open'
        where le.unit_id = u.id) as open_lead_count
from public.aguavista_lots l
join public.units u on u.id = l.unit_id
left join lateral (
  select c.from_status, c.to_status, c.changed_at, p.id as by_id, p.full_name as by_name
  from public.unit_status_changes c
  left join public.profiles p on p.id = c.changed_by
  where c.unit_id = u.id
  order by c.changed_at desc, c.id desc
  limit 1
) sc on true
""")


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _lot(request: Request, row: dict[str, Any]) -> AguavistaLot:
    # The last status change (unit_status_changes, written by a trigger); `by` is null for an
    # import or once the user is deleted.
    change = None
    if row["change_at"] is not None:
        by = {"id": row["by_id"], "name": row["by_name"]} if row["by_id"] is not None else None
        change = {"from_status": row["change_from"], "to_status": row["change_to"], "at": row["change_at"], "by": by}
    return AguavistaLot.model_validate(
        {**row, "cover_url": public_url(_settings(request), row["cover_path"]), "last_status_change": change}
    )


@router.get("/lots", response_model=list[AguavistaLot], operation_id="listAguavistaLots")
def list_lots(request: Request, conn: Conn = aguavista) -> list[AguavistaLot]:
    """Lotes y casas del master plan, con polígono, estado y leads abiertos."""
    rows = conn.execute(sql.SQL("{} order by l.sector, l.block, l.number, u.id").format(LOTS)).fetchall()
    return [_lot(request, r) for r in rows]


@router.patch("/lots/{unit_id}", response_model=AguavistaLot, operation_id="updateAguavistaLot")
def update_lot(unit_id: str, body: LotStatusInput, request: Request, conn: Conn = aguavista) -> AguavistaLot:
    """Cambia el estado del lote. Lo puede hacer cualquier miembro (supuesto a validar con Solari)."""
    uid = as_uuid(unit_id)
    if uid is None:
        raise not_found()
    # Not a lot of this organization: P0002 from the function, 404 (errors.from_database).
    conn.execute("select public.aguavista_set_lot_status(%s, %s)", (uid, body.status))
    row = conn.execute(sql.SQL("{} where u.id = %s").format(LOTS), (uid,)).fetchone()
    if row is None:  # just updated in this transaction
        raise RuntimeError("the updated lot is not visible")
    return _lot(request, row)


@router.get("/plan", response_model=AguavistaPlan, operation_id="getAguavistaPlan")
def get_plan(request: Request, conn: Conn = aguavista) -> AguavistaPlan:
    """El plano del master plan: imagen, sectores y planes de financiación."""
    row = conn.execute(
        "select config from public.organization_modules where org_id = app.org_id() and module_key = 'aguavista'"
    ).fetchone()
    try:
        return AguavistaPlan.model_validate(public_config(_settings(request), row["config"] if row else {}))
    except ValidationError:
        # On but not configured yet (the import loads the plan): nothing to show, as if it were off.
        log.warning("aguavista module is on but its plan config is incomplete")
        raise not_found() from None
