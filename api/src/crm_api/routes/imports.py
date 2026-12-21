"""Importing leads from a spreadsheet: POST /imports/leads, admin only.

The rows are checked here (crm_api/lead_import.py); the valid ones go, in one call, to
app.import_leads, which resolves stages, agents, units and developments, joins clients by phone and
writes each row on its own (an error undoes only that row). With dry_run nothing stays written and the
answer says what would happen, row by row.
"""

from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, Request
from psycopg.types.json import Jsonb

from ..auth import Caller, get_caller
from ..db import Database
from ..errors import ApiProblem
from ..lead_import import check_row
from ..schemas import ImportLeadsInput, ImportLeadsResult, ImportRowResult, ImportSummary

router = APIRouter(tags=["importación"])


@router.post("/imports/leads", response_model=ImportLeadsResult, operation_id="importLeads")
def import_leads(body: ImportLeadsInput, request: Request, caller: Caller = Depends(get_caller)) -> ImportLeadsResult:
    """Importa leads desde las filas de una planilla. Con dry_run no guarda nada y dice qué pasaría."""
    if caller.org_role != "admin":
        raise ApiProblem(403, "Solo un admin puede importar", "forbidden")

    # One answer per row, in the order sent. The database gets each valid row with its position (the
    # sheet's row numbers may repeat or be missing) and the answer goes back to that position.
    answers: list[dict[str, Any]] = []
    valid: list[dict[str, Any]] = []
    for i, raw in enumerate(body.rows):
        sheet_row = raw.row or i + 1
        clean, problems = check_row(raw.model_dump(exclude={"row"}), i)
        # A valid row the database did not answer (it always does) still reads as an error, never as done.
        messages = problems or ["No se pudo importar esta fila"]
        answers.append({"row": sheet_row, "status": "error", "messages": messages, "client_id": None, "lead_id": None})
        if clean is not None:
            valid.append(clean)
    if valid:
        db: Database = request.app.state.db
        with db.member_tx(caller) as conn:
            got = conn.execute("select app.import_leads(%s, %s) as r", (Jsonb(valid), body.dry_run)).fetchone()
        for item in got["r"] if got else []:
            i = int(item["row"])
            answers[i] = {**item, "row": answers[i]["row"]}

    rows = [ImportRowResult(**a) for a in answers]
    count = Counter(r.status for r in rows)
    summary = ImportSummary(
        total=len(rows),
        created=count["created"],
        client_existed=count["client_existed"],
        skipped=count["skipped"],
        errors=count["error"],
    )
    return ImportLeadsResult(dry_run=body.dry_run, summary=summary, rows=rows)
