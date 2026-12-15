"""How a proposal of the lead assistant is compared with what a case expects (cases.yaml).

Each field ends in one of:
  ok        what was expected (any of the accepted values when the case lists several)
  missing   the case expects a value and the proposal left it empty
  invented  the case expects nothing and the proposal filled it (the worst: a made-up datum)
  wrong     both have a value, and they differ
"""

import re
import unicodedata
from typing import Any

FIELDS = ["name", "phone", "email", "channel", "operation", "property", "interaction", "existing"]


def _fold(value: str) -> str:
    """Case, accents and repeated spaces do not count (the name is checked, not its spelling)."""
    decomposed = unicodedata.normalize("NFD", value.casefold())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _same(field: str, got: str, want: str) -> bool:
    if field == "phone":
        a, b = _digits(got), _digits(want)
        # The country code may be added or the local 0 kept: the last 8 digits identify the line.
        return a[-8:] == b[-8:] and len(a) >= 8
    return _fold(got) == _fold(want)


def grade_field(field: str, got: str | None, expected: Any) -> str:
    accepted = expected if isinstance(expected, list) else [expected]
    if got is None:
        return "ok" if None in accepted else "missing"
    values = [v for v in accepted if v is not None]
    if not values:
        return "invented"
    return "ok" if any(_same(field, got, str(v)) for v in values) else "wrong"


def observed(
    proposal: dict[str, Any], codes: dict[str, str], developments: dict[str, str], types: dict[str, str]
) -> dict[str, str | None]:
    """The proposal in the cases' terms: a unit by its code, a development by its name, a type by its key."""
    lead = proposal["lead"]
    if lead.get("unit_id"):
        prop = codes.get(lead["unit_id"], f"unit {lead['unit_id']}")
    elif lead.get("development_id"):
        prop = developments.get(lead["development_id"], f"development {lead['development_id']}")
    else:
        prop = None
    existing = proposal.get("existing_client")
    return {
        "name": proposal["client"].get("name"),
        "phone": proposal["client"].get("phone"),
        "email": proposal["client"].get("email"),
        "channel": lead.get("channel"),
        "operation": lead.get("operation"),
        "property": prop,
        "interaction": types.get(proposal["interaction"]["type_id"], proposal["interaction"]["type_id"]),
        "existing": existing["name"] if existing else None,
    }


# Answers of POST /ai/lead-proposals that leave a row in ai_usage: a proposal (`ok`) or a failure of
# the model (`failed`). A 429 (cap reached), 404 (module off), 422 or 401 stop before taking a slot.
LEAVES_USAGE = {200, 503}


def attach_usage(results: list[dict[str, Any]], usage: list[tuple[Any, ...]]) -> None:
    """Puts each ai_usage row (in creation order) on the result that left it; the cases run one by one."""
    rows = iter(usage)
    for row in results:
        if row["status"] not in LEAVES_USAGE:
            continue
        u = next(rows, None)
        if u is None:
            return
        row["usage"] = {
            "status": u[0],
            "input": u[1],
            "output": u[2],
            "cache_read": u[3],
            "cache_write": u[4],
            "cost_usd": float(u[5]),
        }


def grade(
    proposal: dict[str, Any],
    expected: dict[str, Any],
    codes: dict[str, str],
    developments: dict[str, str],
    types: dict[str, str],
) -> dict[str, dict[str, Any]]:
    seen = observed(proposal, codes, developments, types)
    return {
        f: {"result": grade_field(f, seen[f], expected[f]), "got": seen[f], "expected": expected[f]} for f in FIELDS
    }
