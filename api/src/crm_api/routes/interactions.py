"""Interactions: the history of each lead (and of each client), and logging what happened.

The database does the rules (supabase/migrations/20261202000200_crm.sql and later):
- RLS: everyone in the organization reads the history; logging takes the same permission as editing
  the lead (an admin, or the assigned agent), the author is the caller, system types only come from
  triggers;
- interactions_before_insert validates `details` against the type's `fields`, the body of free-text
  types and that occurred_at is not in the future (23514 with a Spanish message: errors.from_database
  answers 422 with it);
- the triggers keep leads.last_interaction_at current and log stage changes and reassignments.
The API checks first what would otherwise surface as the wrong status: a lead of another
organization (404), an agent on a lead that is not theirs (403) and a system or unknown type (422;
RLS would reject it as 42501, a 403).
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from psycopg import sql
from psycopg.types.json import Jsonb

from ..auth import Caller, get_caller
from ..db import Conn, Database
from ..errors import ApiProblem, not_found
from ..leads_sql import as_uuid
from ..schemas import Agent, Interaction, InteractionInput, InteractionType, InteractionTypeRef

router = APIRouter(tags=["interacciones"])

NOT_YOURS = "Solo podés registrar interacciones en los leads que tenés asignados"

INTERACTIONS = sql.SQL("""
select i.id, i.lead_id, i.body, i.details, i.occurred_at, i.created_at,
       t.id as type_id, t.key as type_key, t.name as type_name, t.fields as type_fields,
       p.id as author_id, p.full_name as author_name, m.role as author_role, p.avatar_path as author_avatar,
       coalesce(u.title, d.name) as lead_label
from public.interactions i
join public.interaction_types t on t.id = i.type_id
join public.leads l on l.id = i.lead_id
left join public.units u on u.id = l.unit_id
left join public.developments d on d.id = l.development_id
left join public.profiles p on p.id = i.author_id
left join public.memberships m on m.org_id = i.org_id and m.user_id = i.author_id
""")
# Newest first; at the same time, the one logged last (as the mock).
NEWEST_FIRST = sql.SQL("order by i.occurred_at desc, i.created_at desc, i.id desc")


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _interaction(row: dict[str, Any], with_lead_label: bool) -> Interaction:
    # The author's name is kept while their profile exists; without a membership there is no role
    # to show (the contract's Agent needs one), so the author shows as unknown.
    author = None
    if row["author_id"] is not None and row["author_role"] is not None:
        author = Agent(
            id=row["author_id"], name=row["author_name"], role=row["author_role"], avatar_path=row["author_avatar"]
        )
    return Interaction(
        id=row["id"],
        lead_id=row["lead_id"],
        lead_label=row["lead_label"] if with_lead_label else None,
        type=InteractionTypeRef(
            id=row["type_id"], key=row["type_key"], name=row["type_name"], fields=row["type_fields"]
        ),
        body=row["body"],
        details=row["details"],
        author=author,
        occurred_at=row["occurred_at"],
        created_at=row["created_at"],
    )


def _exists(conn: Conn, table: str, row_id: uuid.UUID) -> bool:
    query = sql.SQL("select 1 from {} where id = %s").format(sql.Identifier("public", table))
    return conn.execute(query, (row_id,)).fetchone() is not None


@router.get("/interaction-types", response_model=list[InteractionType], operation_id="listInteractionTypes")
def list_interaction_types(request: Request, caller: Caller = Depends(get_caller)) -> list[InteractionType]:
    """Tipos de interacción de la organización, en orden (datos, no un enum)."""
    with _db(request).member_tx(caller) as conn:
        rows = conn.execute(
            "select id, key, name, position, fields, system from public.interaction_types order by position, key"
        ).fetchall()
    return [InteractionType.model_validate(r) for r in rows]


@router.get("/leads/{lead_id}/interactions", response_model=list[Interaction], operation_id="listLeadInteractions")
def list_lead_interactions(lead_id: str, request: Request, caller: Caller = Depends(get_caller)) -> list[Interaction]:
    """Interacciones del lead, la más reciente primero. Todos los de la organización las ven."""
    lid = as_uuid(lead_id)
    if lid is None:
        raise not_found()
    with _db(request).member_tx(caller) as conn:
        if not _exists(conn, "leads", lid):
            raise not_found()
        rows = conn.execute(sql.SQL("{} where i.lead_id = %s {}").format(INTERACTIONS, NEWEST_FIRST), (lid,)).fetchall()
    return [_interaction(r, with_lead_label=False) for r in rows]


@router.post(
    "/leads/{lead_id}/interactions",
    response_model=Interaction,
    status_code=status.HTTP_201_CREATED,
    operation_id="createInteraction",
)
def create_interaction(
    lead_id: str, body: InteractionInput, request: Request, caller: Caller = Depends(get_caller)
) -> Interaction:
    """Registra lo que pasó con el lead. El autor sale del token."""
    lid = as_uuid(lead_id)
    if lid is None:
        raise not_found()
    with _db(request).member_tx(caller) as conn:
        lead = conn.execute("select assigned_agent_id from public.leads where id = %s", (lid,)).fetchone()
        if lead is None:
            raise not_found()
        if caller.org_role != "admin" and lead["assigned_agent_id"] != caller.user_id:
            raise ApiProblem(403, NOT_YOURS, "forbidden")
        tid = as_uuid(body.type_id)
        kind = (
            conn.execute("select system from public.interaction_types where id = %s", (tid,)).fetchone()
            if tid
            else None
        )
        if kind is None or kind["system"]:
            raise ApiProblem(422, "Tipo de interacción inválido", "invalid")
        # If the lead was reassigned since the check above, RLS rejects the insert (42501: 403).
        row = conn.execute(
            """
            insert into public.interactions (lead_id, type_id, author_id, body, details, occurred_at)
            values (%s, %s, auth.uid(), %s, %s, %s)
            returning id
            """,
            (lid, tid, body.body, Jsonb(body.details), body.occurred_at),
        ).fetchone()
        if row is None:  # insert ... returning always gives the row
            raise RuntimeError("insert into interactions returned nothing")
        saved = conn.execute(sql.SQL("{} where i.id = %s").format(INTERACTIONS), (row["id"],)).fetchone()
    if saved is None:  # just inserted in this transaction
        raise RuntimeError("the new interaction is not visible")
    return _interaction(saved, with_lead_label=False)


@router.get(
    "/clients/{client_id}/interactions", response_model=list[Interaction], operation_id="listClientInteractions"
)
def list_client_interactions(
    client_id: str, request: Request, caller: Caller = Depends(get_caller)
) -> list[Interaction]:
    """Historial del cliente: las interacciones de todos sus leads, la más reciente primero."""
    cid = as_uuid(client_id)
    if cid is None:
        raise not_found()
    with _db(request).member_tx(caller) as conn:
        if not _exists(conn, "clients", cid):
            raise not_found()
        rows = conn.execute(
            sql.SQL("{} where l.client_id = %s {}").format(INTERACTIONS, NEWEST_FIRST), (cid,)
        ).fetchall()
    return [_interaction(r, with_lead_label=True) for r in rows]
