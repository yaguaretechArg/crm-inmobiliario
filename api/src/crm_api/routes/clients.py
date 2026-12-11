import uuid
from collections.abc import Callable
from typing import Any

import psycopg
from fastapi import APIRouter, Depends, Request, status
from psycopg import sql

from ..auth import Caller, get_caller
from ..db import Conn, Database
from ..errors import ApiProblem, not_found
from ..leads_sql import SELECT as LEAD_SELECT
from ..leads_sql import as_uuid, digits, folded_match, like_pattern, phone_fragment, query_text, to_lead
from ..schemas import MAX_PHONE, MAX_SEARCH, Client, ClientDetail, ClientInput, ClientPatch, ClientSummary

router = APIRouter(tags=["clientes"])

# Queries are composed with psycopg.sql: fixed fragments, values always as parameters.
CLIENT_COLUMNS = sql.SQL("c.id, c.name, c.phone, c.email, c.notes, c.created_at")
SELECT_CLIENT = sql.SQL("select {} from public.clients c where c.id = %s").format(CLIENT_COLUMNS)

SUMMARY = sql.SQL("""
select {},
       count(l.id) as lead_count,
       count(l.id) filter (where s.kind = 'open') as open_lead_count,
       max(coalesce(l.last_interaction_at, l.created_at)) as last_activity_at
from public.clients c
left join public.leads l on l.client_id = c.id
left join public.stages s on s.id = l.stage_id
""").format(CLIENT_COLUMNS)


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _write_or_duplicate(
    conn: Conn, phone: str | None, write: Callable[[], dict[str, Any] | None], client_id: uuid.UUID | None = None
) -> dict[str, Any] | None:
    """Runs the write in a savepoint; the phone unique per organization becomes 409 with the existing client's id.

    `phone` is the one sent; None on an edit that does not send it, where the trigger still recomputes
    the stored phone (a client left with its old number by app.set_phone_country): then the stored one
    is compared. `client_id` (an edit) is never its own duplicate.
    """
    try:
        with conn.transaction():
            return write()
    except psycopg.errors.UniqueViolation as e:
        if e.diag.constraint_name != "clients_org_phone_key":
            raise
    if phone is None and client_id is not None:
        stored = conn.execute("select phone from public.clients where id = %s", (client_id,)).fetchone()
        phone = stored["phone"] if stored else None
    # The same rule as the column (app.normalize_phone with the agency's country).
    dup = conn.execute(
        """
        select id, name from public.clients
        where phone_normalized = app.normalize_org_phone(%s) and id is distinct from %s
        """,
        (phone, client_id),
    ).fetchone()
    name = f": {dup['name']}" if dup else ""
    raise ApiProblem(
        409, f"Ya existe un cliente con ese teléfono{name}", "duplicate_phone", detail=str(dup["id"]) if dup else None
    )


@router.get("/clients", response_model=list[ClientSummary], operation_id="listClients")
def list_clients(
    request: Request, q: str | None = None, phone: str | None = None, caller: Caller = Depends(get_caller)
) -> list[ClientSummary]:
    """Clientes de la organización. `q` busca por nombre, teléfono o email; `phone`, duplicados exactos."""
    text = query_text(q, "q", "Búsqueda", MAX_SEARCH)  # blank: no search
    # An exact lookup: absent is no filter, but present without digits (blank included)
    # matches nothing; the new-lead form takes the first row as the existing client.
    exact = None if phone is None else query_text(phone, "phone", "Teléfono", MAX_PHONE) or ""
    where: list[sql.Composable] = []
    params: list[Any] = []
    if exact is not None:
        if not digits(exact):
            return []
        # Normalized like the column: "0982 000 222" finds "+595 982 000 222" in a Paraguayan agency.
        where.append(sql.SQL("c.phone_normalized = app.normalize_org_phone(%s)"))
        params.append(exact)
    if text:
        cond = [folded_match("c.name"), folded_match("c.email")]
        params += [like_pattern(text), like_pattern(text)]
        if phone_fragment(text):
            cond.append(sql.SQL("c.phone_normalized like %s"))
            params.append(like_pattern(phone_fragment(text)))
        where.append(sql.SQL("({})").format(sql.SQL(" or ").join(cond)))
    query = sql.SQL("{} {} group by c.id order by last_activity_at desc nulls last, c.created_at desc").format(
        SUMMARY, sql.SQL("where {}").format(sql.SQL(" and ").join(where)) if where else sql.SQL("")
    )
    with _db(request).member_tx(caller) as conn:
        rows = conn.execute(query, params).fetchall()
    return [ClientSummary.model_validate(r) for r in rows]


@router.post("/clients", response_model=Client, status_code=status.HTTP_201_CREATED, operation_id="createClient")
def create_client(body: ClientInput, request: Request, caller: Caller = Depends(get_caller)) -> Client:
    with _db(request).member_tx(caller) as conn:
        row = _write_or_duplicate(
            conn,
            body.phone,
            lambda: conn.execute(
                sql.SQL(
                    "insert into public.clients as c (name, phone, email, notes) values (%s, %s, %s, %s) returning {}"
                ).format(CLIENT_COLUMNS),
                (body.name, body.phone, body.email, body.notes),
            ).fetchone(),
        )
    return Client.model_validate(row)


@router.get("/clients/{client_id}", response_model=ClientDetail, operation_id="getClient")
def get_client(client_id: str, request: Request, caller: Caller = Depends(get_caller)) -> ClientDetail:
    """Ficha del cliente con todos sus leads."""
    cid = as_uuid(client_id)
    if cid is None:
        raise not_found()
    with _db(request).member_tx(caller) as conn:
        row = conn.execute(SELECT_CLIENT, (cid,)).fetchone()
        if row is None:
            raise not_found()
        leads = conn.execute(
            sql.SQL("{} where l.client_id = %s order by l.updated_at desc").format(LEAD_SELECT), (cid,)
        ).fetchall()
    return ClientDetail.model_validate({**row, "leads": [to_lead(r) for r in leads]})


@router.patch("/clients/{client_id}", response_model=Client, operation_id="updateClient")
def update_client(client_id: str, body: ClientPatch, request: Request, caller: Caller = Depends(get_caller)) -> Client:
    cid = as_uuid(client_id)
    if cid is None:
        raise not_found()
    changes = body.model_dump(exclude_unset=True)  # only name, phone, email, notes exist on ClientPatch
    with _db(request).member_tx(caller) as conn:
        if not changes:
            row = conn.execute(SELECT_CLIENT, (cid,)).fetchone()
        else:
            assignments = sql.SQL(", ").join(
                sql.SQL("{} = {}").format(sql.Identifier(col), sql.Placeholder(col)) for col in changes
            )
            query = sql.SQL("update public.clients as c set {} where c.id = {} returning {}").format(
                assignments, sql.Placeholder("id"), CLIENT_COLUMNS
            )
            row = _write_or_duplicate(
                conn, changes.get("phone"), lambda: conn.execute(query, {**changes, "id": cid}).fetchone(), cid
            )
        if row is None:
            raise not_found()
    return Client.model_validate(row)


def client_exists(conn: Conn, client_id: uuid.UUID) -> bool:
    return conn.execute("select 1 from public.clients where id = %s", (client_id,)).fetchone() is not None
