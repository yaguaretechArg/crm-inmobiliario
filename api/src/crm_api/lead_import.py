"""Checks each row of a lead spreadsheet before it reaches the database (POST /imports/leads).

The front reads the file (CSV or Excel, the columns of the import template) and sends its rows; here
each value is trimmed, bounded and checked for its format. A row with problems is reported with all of
them and never reaches the database; the valid ones go to app.import_leads, which resolves what lives
in the database (stage, agent, unit, development, the client by phone) and writes.

Values come as typed in the sheet: text, or a number where Excel stores one (a phone typed as
981555101, a date cell, which Excel keeps as the number of days since 1899-12-30).
"""

import re
from datetime import date, timedelta
from typing import Any, get_args

from .schemas import (
    EMAIL,
    MAX_EMAIL,
    MAX_LOST_REASON,
    MAX_NAME,
    MAX_PHONE,
    MAX_TEXT,
    Channel,
    Operation,
    unstorable_text,
)

MAX_ROWS = 1000
MAX_CODE = 50
CHANNELS = get_args(Channel)
OPERATIONS = get_args(Operation)
DAY = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})\Z")
EXCEL_EPOCH = date(1899, 12, 30)
# Excel day numbers this importer takes: 1900-03-01 (61, past Excel's made-up 1900-02-29) to 9999-12-31.
EXCEL_DAYS = (61, 2958465)

Value = str | int | float | None


def _text(value: Value, label: str, limit: int, problems: list[str], required: bool = False) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            problems.append(f"{label}: falta")
        return None
    if not isinstance(value, str):
        problems.append(f"{label}: tiene que ser texto")
        return None
    text = value.strip()
    if unstorable_text(text):
        problems.append(f"{label}: tiene un carácter inválido")
        return None
    if len(text) > limit:
        problems.append(f"{label}: hasta {limit} caracteres")
        return None
    return text


def _phone(value: Value, problems: list[str]) -> str | None:
    # Excel keeps a phone typed without spaces as a number (981555101, or 981555101.0 from a float cell).
    if isinstance(value, bool):
        problems.append("Teléfono: tiene que ser texto o número")
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int):
        value = str(value)
    phone = _text(value, "Teléfono", MAX_PHONE, problems, required=True)
    if phone is not None and sum(ch.isdigit() for ch in phone) < 6:
        problems.append("Teléfono: con característica, al menos 6 dígitos")
        return None
    return phone


def _email(value: Value, label: str, problems: list[str]) -> str | None:
    email = _text(value, label, MAX_EMAIL, problems)
    if email is not None and not EMAIL.match(email):
        problems.append(f"{label}: no es un email")
        return None
    return email.lower() if email else None


def _choice(value: Value, label: str, allowed: tuple[str, ...], problems: list[str]) -> str | None:
    text = _text(value, label, 50, problems, required=True)
    if text is None:
        return None
    if text.lower() not in allowed:
        problems.append(f"{label}: {', '.join(allowed)}")
        return None
    return text.lower()


def _day(value: Value, label: str, problems: list[str]) -> str | None:
    """A day as YYYY-MM-DD, from dd/mm/aaaa text or an Excel date cell (a day number)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        problems.append(f"{label}: dd/mm/aaaa")
        return None
    if isinstance(value, int | float):
        if not (float(value).is_integer() and EXCEL_DAYS[0] <= value <= EXCEL_DAYS[1]):
            problems.append(f"{label}: dd/mm/aaaa")
            return None
        return (EXCEL_EPOCH + timedelta(days=int(value))).isoformat()
    m = DAY.match(value.strip())
    if not m:
        problems.append(f"{label}: dd/mm/aaaa")
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
    except ValueError:
        problems.append(f"{label}: esa fecha no existe")
        return None


def check_row(raw: dict[str, Value], row: int) -> tuple[dict[str, Any] | None, list[str]]:
    """The row cleaned for app.import_leads, or None with every problem found."""
    problems: list[str] = []
    clean: dict[str, Any] = {
        "row": row,
        "name": _text(raw.get("name"), "Nombre", MAX_NAME, problems, required=True),
        "phone": _phone(raw.get("phone"), problems),
        "email": _email(raw.get("email"), "Email", problems),
        "client_notes": _text(raw.get("client_notes"), "Notas del cliente", MAX_TEXT, problems),
        "operation": _choice(raw.get("operation"), "Operación", OPERATIONS, problems),
        "channel": _choice(raw.get("channel"), "Canal", CHANNELS, problems),
        "stage": _text(raw.get("stage"), "Etapa", MAX_NAME, problems),
        "lost_reason": _text(raw.get("lost_reason"), "Motivo de pérdida", MAX_LOST_REASON, problems),
        "agent_email": _email(raw.get("agent_email"), "Asesor (email)", problems),
        "unit_code": _text(raw.get("unit_code"), "Código de unidad", MAX_CODE, problems),
        "development": _text(raw.get("development"), "Desarrollo", MAX_NAME, problems),
        "created_on": _day(raw.get("created_on"), "Fecha de consulta", problems),
        "note": _text(raw.get("note"), "Última nota", MAX_TEXT, problems),
        "note_on": _day(raw.get("note_on"), "Fecha de la última nota", problems),
    }
    return (None, problems) if problems else (clean, [])
