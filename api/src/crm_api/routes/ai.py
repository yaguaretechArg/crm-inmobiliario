"""Lead assistant (module `ai_assistant`): POST /ai/lead-proposals. It proposes; it never saves.

Two transactions around the call to Claude, not one: the slot of the monthly cap is taken and
committed BEFORE the slow call (app.reserve_ai_call, under a lock per organization), so requests
arriving meanwhile see it and a burst cannot pass the cap; and no transaction stays open while
Claude answers. That is also why this route does not use require_module(): the reservation answers
"not found" (404) when the module is off.

Time budget of this route, below the Lambda timeout (template.yaml, 29 s). Each row has a test
(tests/test_ai.py::TestTimeBudget):

| Step                                        | Limit                          | Worst case |
|---------------------------------------------|--------------------------------|------------|
| Fetch the JWKS (auth.py)                    | 5 s                            | 5 s        |
| Reserve + read the catalog (one transaction) | pool wait 3 s + transaction 6 s | 9 s        |
| Claude, with the key's first read (5 s max) | what is left, at most 20 s     | -          |
| Record the usage + build the proposal       | pool wait 3 s + transaction 6 s | 9 s        |
| Margin                                      |                                | 1 s        |

Claude gets `29 - 1 - elapsed - 9` seconds (what is left after keeping the last transaction's worst
case), at most 20; with less than 3 s left the call is not started (503).
"""

import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from psycopg import sql

from ..assistant import (
    CHANNELS,
    MIN_CALL_S,
    OPERATIONS,
    AssistantFailed,
    AssistantUnavailable,
    LeadAssistant,
    TokenUsage,
    context_for,
)
from ..auth import Caller, get_caller
from ..db import POOL_WAIT_S, TRANSACTION_TIMEOUT, Conn, Database
from ..errors import ApiProblem
from ..leads_sql import digits
from ..schemas import (
    EMAIL,
    MAX_EMAIL,
    MAX_NAME,
    MAX_PHONE,
    MAX_TEXT,
    ClientSummary,
    LeadProposal,
    LeadProposalInput,
    unstorable_text,
)
from .clients import SUMMARY

router = APIRouter(tags=["ia"])

LAMBDA_TIMEOUT_S = 29
MARGIN_S = 1.0
TRANSACTION_WORST_S = POOL_WAIT_S + int(TRANSACTION_TIMEOUT.rstrip("s"))  # 9 s
CLAUDE_MAX_S = 20.0
CLAUDE_MIN_S = MIN_CALL_S  # the assistant checks it again after reading the key

LIMIT_REACHED = "Tu inmobiliaria llegó al tope de uso del asistente este mes"
UNAVAILABLE = "El asistente no responde en este momento"

# A proposed phone is kept only if its last digits are in the text: the model must not invent one
# (it may reformat it, e.g. add the country code, so the whole number is not compared).
PHONE_TAIL = 6


def claude_timeout(started: float, now: float | None = None) -> float:
    """Seconds the call to Claude may take: what is left of the request after keeping the worst case
    of the last transaction and a margin, at most CLAUDE_MAX_S."""
    elapsed = (time.monotonic() if now is None else now) - started
    return min(CLAUDE_MAX_S, LAMBDA_TIMEOUT_S - MARGIN_S - elapsed - TRANSACTION_WORST_S)


def _text(value: Any, limit: int, *, cut: bool = False) -> str | None:
    """A value from the model as stored text: stripped and without what Postgres cannot keep. Longer
    than `limit`: dropped (a name or a phone that long is not one), or cut when `cut` (the summary)."""
    if not isinstance(value, str):
        return None
    clean = "".join(ch for ch in value if not unstorable_text(ch)).strip()
    if not clean:
        return None
    if len(clean) <= limit:
        return clean
    return clean[:limit].rstrip() if cut else None


def build_proposal(
    data: dict[str, Any],
    text: str,
    types: list[dict[str, Any]],
    developments: list[dict[str, Any]],
    units: list[dict[str, Any]],
) -> dict[str, Any]:
    """The proposal from the model's answer, every value checked against the text and the organization."""
    name = _text(data.get("client_name"), MAX_NAME)

    phone = _text(data.get("client_phone"), MAX_PHONE)
    phone_digits = digits(phone or "")
    if phone and not (6 <= len(phone_digits) <= 15 and phone_digits[-PHONE_TAIL:] in digits(text)):
        phone = None

    email = _text(data.get("client_email"), MAX_EMAIL)
    if email and not (EMAIL.match(email) and email.lower() in text.lower()):
        email = None

    channel = data.get("channel") if data.get("channel") in CHANNELS else None
    operation = data.get("operation") if data.get("operation") in OPERATIONS else None

    unit_id = development_id = None
    ref = data.get("property_id")
    unit = next((u for u in units if str(u["id"]) == ref), None)
    if unit is not None:
        unit_id, development_id = unit["id"], unit["development_id"]
    else:
        development = next((d for d in developments if str(d["id"]) == ref), None)
        if development is not None:
            development_id = development["id"]

    by_key = {t["key"]: t for t in types}
    chosen = by_key.get(data.get("interaction_type")) or by_key.get("nota") or types[0]

    missing = [
        field
        for field, value in (
            ("client.name", name),
            ("client.phone", phone),
            ("lead.channel", channel),
            ("lead.operation", operation),
            ("lead.property", unit_id or development_id),
        )
        if value is None
    ]
    return {
        "client": {"name": name, "phone": phone, "email": email},
        "lead": {"channel": channel, "operation": operation, "unit_id": unit_id, "development_id": development_id},
        "interaction": {"type_id": chosen["id"], "body": _text(data.get("summary"), MAX_TEXT, cut=True)},
        "missing": missing,
    }


def _finish(conn: Conn, call_id: uuid.UUID, status: str, usage: TokenUsage, model: str) -> None:
    conn.execute(
        "select app.finish_ai_call(%s, %s, %s, %s, %s, %s, %s)",
        (call_id, status, usage.input, usage.output, usage.cache_read, usage.cache_write, usage.cost_usd(model)),
    )


@router.post("/ai/lead-proposals", response_model=LeadProposal, operation_id="createLeadProposal")
def create_lead_proposal(
    body: LeadProposalInput, request: Request, caller: Caller = Depends(get_caller)
) -> LeadProposal:
    """Lee una conversación pegada o un resumen dictado y propone cliente, lead e interacción. Nunca guarda."""
    started: float = getattr(request.state, "started", time.monotonic())
    db: Database = request.app.state.db
    assistant: LeadAssistant = request.app.state.assistant

    with db.member_tx(caller) as conn:
        reserved = conn.execute("select app.reserve_ai_call(%s) as id", (assistant.model,)).fetchone()
        call_id = reserved["id"] if reserved else None
        if call_id is None:
            raise ApiProblem(429, LIMIT_REACHED, "ai_limit_reached")
        types = conn.execute(
            """
            select id, key, name from public.interaction_types
            where fields = 'none' and not system order by position, key
            """
        ).fetchall()
        developments = conn.execute("select id, name, city from public.developments order by name, id").fetchall()
        units = conn.execute("select id, code, title, development_id from public.units order by code, id").fetchall()
    # Committed: the slot is taken and visible to every other request.

    try:
        timeout = claude_timeout(started)
        if timeout < CLAUDE_MIN_S:
            raise AssistantUnavailable(f"only {timeout:.1f} s left for the call")
        reply = assistant.propose(context_for(types, developments, units), body.text, timeout)
    except AssistantUnavailable as e:
        usage = e.usage if isinstance(e, AssistantFailed) else TokenUsage()
        with db.member_tx(caller) as conn:
            _finish(conn, call_id, "failed", usage, assistant.model)  # a failure frees its slot
        raise ApiProblem(503, UNAVAILABLE, "ai_unavailable") from None

    with db.member_tx(caller) as conn:
        _finish(conn, call_id, "ok", reply.usage, assistant.model)
        proposal = build_proposal(reply.data, body.text, types, developments, units)
        existing = None
        if proposal["client"]["phone"]:
            # Compared like GET /clients?phone=: normalized with the organization's country.
            existing = conn.execute(
                sql.SQL("{} where c.phone_normalized = app.normalize_org_phone(%s) group by c.id limit 1").format(
                    SUMMARY
                ),
                (proposal["client"]["phone"],),
            ).fetchone()
    return LeadProposal.model_validate(
        {**proposal, "existing_client": ClientSummary.model_validate(existing) if existing else None}
    )
