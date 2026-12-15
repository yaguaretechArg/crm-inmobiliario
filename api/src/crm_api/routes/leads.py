import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from psycopg import sql

from ..auth import Caller, get_caller
from ..db import Conn, Database
from ..errors import ApiProblem, not_found
from ..leads_sql import (
    SELECT,
    as_uuid,
    folded_match,
    get_lead,
    like_pattern,
    phone_fragment,
    query_moment,
    query_text,
    to_lead,
)
from ..schemas import MAX_SEARCH, Channel, Lead, LeadInput, LeadPatch
from .clients import client_exists

router = APIRouter(tags=["leads"])


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


@router.get("/leads", response_model=list[Lead], operation_id="listLeads")
def list_leads(
    request: Request,
    stage_id: str | None = None,
    agent_id: str | None = None,
    channel: Channel | None = None,
    development_id: str | None = None,
    unit_id: str | None = None,
    q: str | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
    caller: Caller = Depends(get_caller),
) -> list[Lead]:
    """Leads de la organización con filtros. Todos los asesores ven todos los leads."""
    text = query_text(q, "q", "Búsqueda", MAX_SEARCH)
    since = query_moment(created_from, "created_from", "Desde")
    until = query_moment(created_to, "created_to", "Hasta")
    if since is not None and until is not None and since > until:
        raise ApiProblem(422, "El período termina antes de empezar", "invalid", detail="created_to")
    where: list[sql.Composable] = []
    params: list[Any] = []
    # An id filter that is not a UUID cannot match anything.
    for column, value in (("stage_id", stage_id), ("unit_id", unit_id)):
        if value is not None:
            parsed = as_uuid(value)
            if parsed is None:
                return []
            where.append(sql.SQL("{} = %s").format(sql.Identifier("l", column)))
            params.append(parsed)
    if agent_id is not None:
        if agent_id == "none":
            where.append(sql.SQL("l.assigned_agent_id is null"))
        else:
            parsed = as_uuid(agent_id)
            if parsed is None:
                return []
            where.append(sql.SQL("l.assigned_agent_id = %s"))
            params.append(parsed)
    if channel is not None:
        where.append(sql.SQL("l.channel = %s"))
        params.append(channel)
    if development_id is not None:
        parsed = as_uuid(development_id)
        if parsed is None:
            return []
        # Leads on a unit of the development count as leads of the development.
        where.append(sql.SQL("(l.development_id = %s or u.development_id = %s)"))
        params += [parsed, parsed]
    # The period: from inclusive, to exclusive (contract), so consecutive periods do not overlap.
    if since is not None:
        where.append(sql.SQL("l.created_at >= %s"))
        params.append(since)
    if until is not None:
        where.append(sql.SQL("l.created_at < %s"))
        params.append(until)
    if text:
        cond = [folded_match("c.name")]
        params.append(text)
        if phone_fragment(text):
            cond.append(sql.SQL("c.phone_normalized like %s"))
            params.append(like_pattern(phone_fragment(text)))
        where.append(sql.SQL("({})").format(sql.SQL(" or ").join(cond)))
    query = sql.SQL("{} {} order by l.updated_at desc").format(
        SELECT, sql.SQL("where {}").format(sql.SQL(" and ").join(where)) if where else sql.SQL("")
    )
    with _db(request).member_tx(caller) as conn:
        rows = conn.execute(query, params).fetchall()
    return [to_lead(r) for r in rows]


def _unit(conn: Conn, raw: str) -> tuple[uuid.UUID, uuid.UUID | None]:
    """The unit and its development. Malformed or of another organization: 404 (contract)."""
    unit = as_uuid(raw)
    row = conn.execute("select development_id from public.units where id = %s", (unit,)).fetchone() if unit else None
    if unit is None or row is None:
        raise not_found()
    return unit, row["development_id"]


def _development(conn: Conn, raw: str) -> uuid.UUID:
    dev = as_uuid(raw)
    if dev is None or not conn.execute("select 1 from public.developments where id = %s", (dev,)).fetchone():
        raise not_found()
    return dev


def _stage(conn: Conn, raw: str) -> uuid.UUID:
    stage = as_uuid(raw)
    if stage is None or not conn.execute("select 1 from public.stages where id = %s", (stage,)).fetchone():
        raise ApiProblem(422, "Etapa inválida", "invalid")
    return stage


def _is_lost(conn: Conn, stage: uuid.UUID) -> bool:
    row = conn.execute("select kind from public.stages where id = %s", (stage,)).fetchone()
    return row is not None and row["kind"] == "lost"


def _check_property(unit_development: uuid.UUID | None, development: uuid.UUID | None) -> None:
    """A lead with a unit and a development: the unit must be one of the development's (contract),
    or the lead would show the unit and still be listed under another development."""
    if development is not None and unit_development != development:
        raise ApiProblem(422, "La unidad no es de ese desarrollo", "invalid")


@router.post("/leads", response_model=Lead, status_code=status.HTTP_201_CREATED, operation_id="createLead")
def create_lead(body: LeadInput, request: Request, caller: Caller = Depends(get_caller)) -> Lead:
    with _db(request).member_tx(caller) as conn:
        # Another organization's client or property is "not found", not a validation error (contract: 404).
        if not client_exists(conn, body.client_id):
            raise not_found()
        unit, unit_dev = _unit(conn, body.unit_id) if body.unit_id else (None, None)
        dev = _development(conn, body.development_id) if body.development_id else None
        if unit is not None:
            _check_property(unit_dev, dev)
        stage = _stage(conn, body.stage_id) if body.stage_id else None
        # An agent's lead is always theirs (the database ignores what they send), so only
        # an admin's choice is checked here.
        agent = as_uuid(body.assigned_agent_id) if body.assigned_agent_id else None
        if body.assigned_agent_id and agent is None and caller.org_role != "agent":
            raise ApiProblem(422, "Asesor inválido", "invalid")
        # The database sets the first stage when none is given, assigns an agent to their own lead
        # and rejects assigning someone who is not an active member (check_assignable).
        row = conn.execute(
            """
            insert into public.leads
              (client_id, unit_id, development_id, channel, operation, stage_id, assigned_agent_id, created_via)
            values (%s, %s, %s, %s, %s, %s, %s, %s)
            returning id
            """,
            (body.client_id, unit, dev, body.channel, body.operation, stage, agent, body.created_via),
        ).fetchone()
        if row is None:  # an insert ... returning always gives the row
            raise RuntimeError("insert into leads returned nothing")
        lead_id = row["id"]
        if body.note:
            # The first note is an interaction, in the same transaction as the lead.
            conn.execute(
                """
                insert into public.interactions (lead_id, type_id, author_id, body)
                select %s, t.id, auth.uid(), %s from public.interaction_types t where t.key = 'nota'
                """,
                (lead_id, body.note),
            )
        lead = get_lead(conn, lead_id)
    if lead is None:  # just inserted in this transaction: visible to its author
        raise RuntimeError("the new lead is not visible")
    return lead


NOT_YOURS = "Solo podés editar los leads que tenés asignados"


@router.patch("/leads/{lead_id}", response_model=Lead, operation_id="updateLead")
def update_lead(lead_id: str, body: LeadPatch, request: Request, caller: Caller = Depends(get_caller)) -> Lead:
    """Etapa, operación, canal, inmueble o asesor. El asesor edita solo sus leads; reasignar es de admin."""
    lid = as_uuid(lead_id)
    if lid is None:
        raise not_found()
    changes = body.model_dump(exclude_unset=True)
    admin = caller.org_role == "admin"  # anything else is treated as an agent (fails closed)
    with _db(request).member_tx(caller) as conn:
        # Every member reads every lead (RLS), so "not visible" is another organization: 404.
        current = conn.execute(
            "select unit_id, development_id, assigned_agent_id, stage_id from public.leads where id = %s", (lid,)
        ).fetchone()
        if current is None:
            raise not_found()
        if not admin and current["assigned_agent_id"] != caller.user_id:
            raise ApiProblem(403, NOT_YOURS, "forbidden")

        values: dict[str, Any] = {}
        if "assigned_agent_id" in changes:
            raw = changes["assigned_agent_id"]
            agent = as_uuid(raw) if raw is not None else None
            if not admin:
                # An agent may send their own lead's assignee unchanged (a whole form), never another.
                if raw is None or agent != current["assigned_agent_id"]:
                    raise ApiProblem(403, "Solo un admin puede reasignar leads", "forbidden")
            elif raw is not None and agent is None:
                raise ApiProblem(422, "Asesor inválido", "invalid")
            values["assigned_agent_id"] = agent  # the database checks it is an active member (422)
        if "stage_id" in changes:
            values["stage_id"] = _stage(conn, changes["stage_id"])
        for key in ("channel", "operation"):
            if key in changes:
                values[key] = changes[key]
        if "lost_reason" in changes:
            # Only for a lead that ends up lost (also to edit it there); leaving a lost stage clears it
            # in the database (app.lead_lost_reason), so an old reason never shows on a reopened lead.
            reason = changes["lost_reason"]
            if reason is not None and not _is_lost(conn, values.get("stage_id", current["stage_id"])):
                raise ApiProblem(422, "El motivo es solo para leads perdidos", "invalid")
            values["lost_reason"] = reason

        # The property: check the values the lead ends up with, not only the ones sent.
        unit, dev = current["unit_id"], current["development_id"]
        unit_dev: uuid.UUID | None = None
        if "unit_id" in changes:
            unit, unit_dev = _unit(conn, changes["unit_id"]) if changes["unit_id"] is not None else (None, None)
            values["unit_id"] = unit
            if unit is not None and "development_id" not in changes:
                dev = values["development_id"] = None  # the unit says where it is, as in the new-lead form
        if "development_id" in changes:
            dev = _development(conn, changes["development_id"]) if changes["development_id"] is not None else None
            values["development_id"] = dev
        if unit is not None and dev is not None:
            if "unit_id" not in changes:
                unit_dev = _unit(conn, str(unit))[1]
            _check_property(unit_dev, dev)

        if values:
            assignments = sql.SQL(", ").join(
                sql.SQL("{} = {}").format(sql.Identifier(col), sql.Placeholder(col)) for col in values
            )
            query = sql.SQL("update public.leads set {} where id = {} returning id").format(
                assignments, sql.Placeholder("id")
            )
            if conn.execute(query, {**values, "id": lid}).fetchone() is None:
                # Visible a moment ago, not editable now: reassigned to someone else meanwhile.
                raise ApiProblem(403, NOT_YOURS, "forbidden")
        lead = get_lead(conn, lid)
    if lead is None:  # read in this same transaction
        raise RuntimeError("the lead is not visible")
    return lead


@router.get("/leads/{lead_id}", response_model=Lead, operation_id="getLead")
def get_lead_route(lead_id: str, request: Request, caller: Caller = Depends(get_caller)) -> Lead:
    lid = as_uuid(lead_id)
    if lid is None:
        raise not_found()
    with _db(request).member_tx(caller) as conn:
        lead = get_lead(conn, lid)
    if lead is None:
        raise not_found()
    return lead
