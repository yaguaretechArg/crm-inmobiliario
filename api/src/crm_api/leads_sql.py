"""The `Lead` of the contract, built in one place for every route that returns leads.

Runs inside db.member_tx: RLS already limits every table to the caller's organization.
"""

import re
import uuid
from datetime import datetime
from typing import Any

from psycopg import sql

from .db import Conn
from .errors import ApiProblem
from .schemas import Agent, Lead, LeadClient, PropertyRef, UserInputError, clean_text

# The property of interest: the unit if there is one, else the development (same as the mock).
SELECT = sql.SQL("""
select l.id, l.channel, l.operation, l.stage_id, l.created_via, l.created_at, l.updated_at, l.last_interaction_at,
       l.lost_reason,
       c.id as client_id, c.name as client_name, c.phone as client_phone,
       u.id as unit_id, u.title as unit_title,
       d.id as development_id, d.name as development_name,
       p.id as agent_id, p.full_name as agent_name, m.role as agent_role, p.avatar_path as agent_avatar
from public.leads l
join public.clients c on c.id = l.client_id
left join public.units u on u.id = l.unit_id
left join public.developments d on d.id = l.development_id
left join public.profiles p on p.id = l.assigned_agent_id
left join public.memberships m on m.org_id = l.org_id and m.user_id = l.assigned_agent_id
""")


def to_lead(row: dict[str, Any]) -> Lead:
    prop: PropertyRef | None = None
    if row["unit_id"] is not None:
        prop = PropertyRef(kind="unit", id=row["unit_id"], label=row["unit_title"])
    elif row["development_id"] is not None:
        prop = PropertyRef(kind="development", id=row["development_id"], label=row["development_name"])
    agent = None
    if row["agent_id"] is not None:
        agent = Agent(
            id=row["agent_id"], name=row["agent_name"], role=row["agent_role"], avatar_path=row["agent_avatar"]
        )
    return Lead(
        id=row["id"],
        client=LeadClient(id=row["client_id"], name=row["client_name"], phone=row["client_phone"]),
        property=prop,
        channel=row["channel"],
        operation=row["operation"],
        stage_id=row["stage_id"],
        assigned_agent=agent,
        created_via=row["created_via"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_interaction_at=row["last_interaction_at"],
        lost_reason=row["lost_reason"],
    )


def get_lead(conn: Conn, lead_id: uuid.UUID) -> Lead | None:
    row = conn.execute(sql.SQL("{} where l.id = %s").format(SELECT), (lead_id,)).fetchone()
    return to_lead(row) if row else None


def as_uuid(value: str | None) -> uuid.UUID | None:
    """An id from a path or a filter. Not a UUID means it cannot exist: callers answer 404 or no rows."""
    if value is None:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def like_pattern(text: str) -> str:
    """`%text%` for LIKE, with the wildcards the user typed taken literally (escape character: backslash)."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def phone_fragment(text: str) -> str:
    """The digits of a free-text search, for a substring match on phone_normalized (E.164 without
    "+"). Leading zeros are dropped: a local "0982 000" is stored as 595982000…. Empty: no match."""
    return digits(text).lstrip("0")


def folded_match(column: str) -> sql.Composable:
    """`column` contains the search text, ignoring case and accents (migration 20261210000100).
    The parameter is the user's text as typed: app.fold_pattern folds it and only then escapes the
    wildcards (folding turns the full-width percent sign U+FF05 into "%")."""
    table, name = column.split(".")
    return sql.SQL("app.fold({}) like app.fold_pattern(%s)").format(sql.Identifier(table, name))


def query_text(value: str | None, name: str, label: str, limit: int) -> str | None:
    """A text query parameter, stripped; blank is None. NUL or longer than `limit` is 422."""
    if value is None:
        return None
    try:
        return clean_text(value, label, limit) or None
    except UserInputError as e:
        raise ApiProblem(422, str(e), "invalid", detail=name) from None


# A moment with its time zone (RFC 3339): 2026-12-01T00:00:00-03:00, seconds and fractions optional,
# Z or an offset required (fromisoformat alone takes +03:60). The mock (web/src/mocks/handlers.ts)
# checks the same pattern. A date without zone would be counted in the server's zone (UTC), and from
# 21:00 in Paraguay that is the next day: the front sends the period's limits in the browser's zone.
MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]([01]\d|2[0-3]):[0-5]\d)\Z")
MOMENT_EXAMPLE = "2026-12-01T00:00:00-03:00"


def query_moment(value: str | None, name: str, label: str) -> datetime | None:
    """A date-and-time query parameter with its zone; anything else (also empty) is 422."""
    if value is None:
        return None
    try:
        if not MOMENT.match(value):
            raise ValueError(value)
        return datetime.fromisoformat(value)
    except ValueError:  # the pattern, or a day or hour out of range (2026-02-30, 25:00)
        raise ApiProblem(
            422, f"{label}: usá fecha, hora y zona (por ejemplo {MOMENT_EXAMPLE})", "invalid", detail=name
        ) from None
