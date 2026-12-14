from fastapi import APIRouter, Depends, Request

from ..auth import Caller, get_caller
from ..db import Database
from ..errors import not_found
from ..schemas import Agent, PublicBranding, Stage

router = APIRouter(tags=["organización"])


@router.get("/public/organizations/{slug}/branding", response_model=PublicBranding, operation_id="getPublicBranding")
def get_public_branding(slug: str, request: Request) -> PublicBranding:
    """Marca de la organización para la pantalla de login (por subdominio). No requiere sesión."""
    db: Database = request.app.state.db
    with db.anon_tx() as conn:
        # SECURITY DEFINER function granted to anon: returns only slug and branding, nothing else.
        row = conn.execute("select slug, branding from public.organization_branding(%s)", (slug,)).fetchone()
    if row is None:
        raise not_found()
    return PublicBranding.model_validate(row)


@router.get("/stages", response_model=list[Stage], operation_id="listStages")
def list_stages(request: Request, caller: Caller = Depends(get_caller)) -> list[Stage]:
    """Etapas del pipeline de la organización, en orden."""
    db: Database = request.app.state.db
    with db.member_tx(caller) as conn:
        rows = conn.execute("select id, name, position, kind from public.stages order by position").fetchall()
    return [Stage.model_validate(r) for r in rows]


@router.get("/agents", response_model=list[Agent], operation_id="listAgents")
def list_agents(request: Request, caller: Caller = Depends(get_caller)) -> list[Agent]:
    """Asesores y admins activos de la organización (para asignar y filtrar)."""
    db: Database = request.app.state.db
    with db.member_tx(caller) as conn:
        # Members who left (active = false) are not offered: they cannot get new leads.
        rows = conn.execute(
            """
            select p.id, p.full_name as name, m.role, p.avatar_path
            from public.memberships m join public.profiles p on p.id = m.user_id
            where m.org_id = app.org_id() and m.active
            order by p.full_name
            """
        ).fetchall()
    return [Agent.model_validate(r) for r in rows]
