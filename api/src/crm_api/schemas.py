"""Response models: the schemas of docs/api/openapi-v1.yaml (the tests validate every answer against it)."""

import json
import math
import re
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
)


class Branding(BaseModel):
    # organizations.settings.branding is jsonb: keys outside the contract are dropped.
    model_config = ConfigDict(extra="ignore")

    display_name: str
    logo_url: str | None = None
    logo_on_dark_url: str | None = None
    nav_style: Literal["light", "dark"] = "light"
    primary: str
    primary_ink: str
    accent: str | None = None


class PublicBranding(BaseModel):
    slug: str
    branding: Branding


class MeUser(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: Literal["admin", "agent"]
    avatar_path: str | None


class Organization(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    branding: Branding


ModuleKey = Literal["aguavista", "chatbot", "meta_inbox", "public_lots", "ai_assistant"]


class ActiveModule(BaseModel):
    key: ModuleKey
    config: dict[str, Any]


class Me(BaseModel):
    user: MeUser
    organization: Organization
    modules: list[ActiveModule]


# ───────── input validation ─────────


class UserInputError(ValueError):
    """A validation message written for the user (Spanish): the 422 handler shows it as the title."""


# Longest text accepted per field (contract maxLength). Postgres takes any length, but an
# unbounded phone breaks the btree index of clients_org_phone_key (program_limit_exceeded).
MAX_NAME = 200
MAX_PHONE = 30
MAX_EMAIL = 254
MAX_TEXT = 5000
MAX_SEARCH = 200
MAX_LOST_REASON = 500
MAX_AVATAR_PATH = 200

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+\Z")


def unstorable_text(value: str) -> bool:
    """What Postgres cannot store in a text (a 500 otherwise): NUL, or a lone surrogate (JSON accepts
    "\\ud800", but psycopg cannot encode it to UTF-8)."""
    if "\x00" in value:
        return True
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def clean_text(value: str, label: str, limit: int) -> str:
    """Stripped text that Postgres can store (see `unstorable_text`), at most `limit` characters."""
    value = value.strip()
    if unstorable_text(value):
        raise UserInputError(f"{label}: tiene un carácter inválido")
    if len(value) > limit:
        raise UserInputError(f"{label}: hasta {limit} caracteres")
    return value


def _clean_name(value: str) -> str:
    value = clean_text(value, "Nombre", MAX_NAME)
    if not value:
        raise UserInputError("Completá el nombre")
    return value


def _clean_phone(value: str) -> str:
    value = clean_text(value, "Teléfono", MAX_PHONE)
    if sum(ch.isdigit() for ch in value) < 6:
        raise UserInputError("Cargá un teléfono con característica (al menos 6 dígitos)")
    return value


def _clean_email(value: str | None) -> str | None:
    if value is None:
        return None
    value = clean_text(value, "Email", MAX_EMAIL)
    if not value:
        return None
    if not EMAIL.match(value):
        raise UserInputError("Revisá el email")
    return value


def _optional_id(value: str | None) -> str | None:
    """An id that may be blank (a form's empty select). The routes parse it: not a UUID is 404 or 422."""
    if value is None:
        return None
    return value.strip() or None


def _optional_text(label: str) -> Callable[[str | None], str | None]:
    def clean(value: str | None) -> str | None:
        if value is None:
            return None
        return clean_text(value, label, MAX_TEXT) or None

    return clean


# ───────── organization ─────────


class Stage(BaseModel):
    id: uuid.UUID
    name: str
    position: int
    kind: Literal["open", "won", "lost"]


Role = Literal["admin", "agent"]


class Agent(BaseModel):
    id: uuid.UUID
    name: str
    role: Role
    avatar_path: str | None


# ───────── clients ─────────


class ClientInput(BaseModel):
    name: str
    phone: str
    email: str | None = None
    notes: str | None = None

    _name = field_validator("name")(_clean_name)
    _phone = field_validator("phone")(_clean_phone)
    _email = field_validator("email")(_clean_email)
    _notes = field_validator("notes")(_optional_text("Notas"))


class ClientPatch(BaseModel):
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    notes: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            raise UserInputError("Completá el nombre")
        return _clean_name(value)

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        if value is None:
            raise UserInputError("Cargá un teléfono con característica (al menos 6 dígitos)")
        return _clean_phone(value)

    _email = field_validator("email")(_clean_email)
    _notes = field_validator("notes")(_optional_text("Notas"))


class Client(BaseModel):
    id: uuid.UUID
    name: str
    phone: str
    email: str | None
    notes: str | None
    created_at: datetime


class ClientSummary(Client):
    lead_count: int
    open_lead_count: int
    last_activity_at: datetime | None


# ───────── leads ─────────

Channel = Literal["whatsapp", "instagram", "facebook", "web", "referido", "otro"]
Operation = Literal["compra", "alquiler"]
CreatedVia = Literal["formulario", "ia", "import"]


class PropertyRef(BaseModel):
    kind: Literal["unit", "development"]
    id: uuid.UUID
    label: str


class LeadClient(BaseModel):
    id: uuid.UUID
    name: str
    phone: str


class Lead(BaseModel):
    id: uuid.UUID
    client: LeadClient
    property: PropertyRef | None
    channel: Channel
    operation: Operation
    stage_id: uuid.UUID
    assigned_agent: Agent | None
    created_via: CreatedVia
    created_at: datetime
    updated_at: datetime
    last_interaction_at: datetime | None
    lost_reason: str | None


class ClientDetail(Client):
    leads: list[Lead]


class LeadInput(BaseModel):
    client_id: uuid.UUID
    unit_id: str | None = None
    development_id: str | None = None
    channel: Channel
    operation: Operation
    stage_id: str | None = None
    assigned_agent_id: str | None = None
    created_via: CreatedVia = "formulario"
    note: str | None = None

    _ids = field_validator("unit_id", "development_id", "stage_id", "assigned_agent_id")(_optional_id)
    _note = field_validator("note")(_optional_text("Nota"))


class MePatch(BaseModel):
    """Only the fields sent change (exclude_unset). The email is not edited here."""

    name: str | None = None
    avatar_path: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str:
        if value is None:
            raise UserInputError("Completá el nombre")
        return _clean_name(value)

    @field_validator("avatar_path")
    @classmethod
    def _avatar(cls, value: str | None) -> str | None:
        # Its exact shape (<org>/<user>/avatar) is checked in the route, which knows both ids.
        return None if value is None else clean_text(value, "Foto", MAX_AVATAR_PATH) or None


class LeadPatch(BaseModel):
    """Only the fields sent change (exclude_unset). `stage_id`, `channel` and `operation` cannot be null."""

    stage_id: str | None = None
    assigned_agent_id: str | None = None
    unit_id: str | None = None
    development_id: str | None = None
    channel: Channel | None = None
    operation: Operation | None = None
    lost_reason: str | None = None

    _ids = field_validator("assigned_agent_id", "unit_id", "development_id")(_optional_id)

    @field_validator("lost_reason")
    @classmethod
    def _lost_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return clean_text(value, "Motivo", MAX_LOST_REASON) or None

    @field_validator("stage_id")
    @classmethod
    def _stage(cls, value: str | None) -> str:
        if value is None or not value.strip():
            raise UserInputError("Elegí una etapa")
        return value.strip()

    @field_validator("channel", "operation")
    @classmethod
    def _required(cls, value: str | None) -> str:
        if value is None:
            raise UserInputError("Elegí el canal y la operación")
        return value


# ───────── catalog ─────────

UnitKind = Literal["lote", "casa", "departamento", "duplex", "monoambiente", "local", "oficina", "deposito"]
UnitStatus = Literal["disponible", "reservado", "vendido"]
UnitOperation = Literal["venta", "alquiler"]
Currency = Literal["USD", "PYG", "ARS"]


class Development(BaseModel):
    id: uuid.UUID
    name: str
    city: str
    address: str | None
    status: str | None
    cover_url: str | None
    unit_count: int
    available_count: int


class DevelopmentDetail(Development):
    description: str
    financing: str | None
    open_lead_count: int


class Unit(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    kind: UnitKind
    operation: UnitOperation
    status: UnitStatus
    city: str
    area_m2: float | None
    price: float | None
    currency: Currency
    development_id: uuid.UUID | None
    cover_url: str | None


# ───────── module: aguavista ─────────


class PersonRef(BaseModel):
    id: uuid.UUID
    name: str


class StatusChange(BaseModel):
    from_status: UnitStatus
    to_status: UnitStatus
    at: datetime
    by: PersonRef | None


class AguavistaLot(BaseModel):
    unit_id: uuid.UUID
    number: str
    block: str
    sector: str
    kind: Literal["lote", "casa"]
    area_m2: float | None
    front_m: float | None
    price: float | None
    currency: Currency
    status: UnitStatus
    features: list[str]
    polygon: list[list[float]] | None
    approximate: bool
    open_lead_count: int
    cover_url: str | None
    last_status_change: StatusChange | None


class LotStatusInput(BaseModel):
    status: UnitStatus


class Sector(BaseModel):
    key: str
    label: str


class FinancingPlan(BaseModel):
    id: str
    name: str
    down_payment_pct: float
    installments: int
    discount_pct: float
    annual_rate_pct: float


class AguavistaPlan(BaseModel):
    development_id: uuid.UUID
    image_url: str
    image_width: int
    image_height: int
    sectors: list[Sector]
    financing_plans: list[FinancingPlan]


# ───────── interactions ─────────

InteractionFields = Literal["none", "amount", "financing", "stage_change", "assignment"]
MAX_DETAILS_BYTES = 4096


class InteractionType(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    position: int
    fields: InteractionFields
    system: bool


class InteractionTypeRef(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    fields: InteractionFields


class Interaction(BaseModel):
    id: uuid.UUID
    lead_id: uuid.UUID
    lead_label: str | None = None
    type: InteractionTypeRef
    body: str | None
    details: dict[str, Any]
    author: Agent | None
    occurred_at: datetime
    created_at: datetime


def _unstorable(value: Any) -> bool:
    """What Postgres jsonb rejects (a 500 otherwise): an unstorable text, NaN or Infinity (JSON parsers accept them)."""
    if isinstance(value, str):
        return unstorable_text(value)
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_unstorable(k) or _unstorable(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_unstorable(v) for v in value)
    return False


class InteractionInput(BaseModel):
    type_id: str
    body: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    # With a time zone (the contract's date-time): a naive time would be read in the server's zone.
    occurred_at: AwareDatetime | None = None

    _body = field_validator("body")(_optional_text("Texto"))

    @field_validator("type_id")
    @classmethod
    def _type_id(cls, value: str) -> str:
        return value.strip()

    @field_validator("details", mode="before")
    @classmethod
    def _details(cls, value: Any) -> Any:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise UserInputError("Revisá los datos de la interacción")
        # The details of a type are a few short fields.
        if _unstorable(value):
            raise UserInputError("Los datos tienen un carácter inválido")
        # Compact separators, like JSON.stringify in the mock: the same object measures the same.
        if len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_DETAILS_BYTES:
            raise UserInputError("Los datos de la interacción son demasiado largos")
        return value


# ───────── lead assistant (module ai_assistant) ─────────

MAX_ASSISTANT_TEXT = 20000


class LeadProposalInput(BaseModel):
    text: str
    source: Literal["pegado", "dictado"]

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        if not value.strip():
            raise UserInputError("Pegá o dictá la conversación primero")
        return clean_text(value, "Texto", MAX_ASSISTANT_TEXT)


class ProposedClient(BaseModel):
    name: str | None
    phone: str | None
    email: str | None


class ProposedLead(BaseModel):
    channel: Channel | None
    operation: Operation | None
    unit_id: uuid.UUID | None
    development_id: uuid.UUID | None


class ProposedInteraction(BaseModel):
    type_id: uuid.UUID
    body: str | None


ProposalMissing = Literal["client.name", "client.phone", "lead.channel", "lead.operation", "lead.property"]


class LeadProposal(BaseModel):
    client: ProposedClient
    existing_client: ClientSummary | None
    lead: ProposedLead
    interaction: ProposedInteraction
    missing: list[ProposalMissing]


# ───────── importing leads from a spreadsheet ─────────

# A cell as the front read it: text, a number (a phone or a date that Excel keeps as a number), a
# boolean (a TRUE/FALSE cell) or empty. Strict, so nothing is converted on the way: the importer
# checks each value and reports it on its row (crm_api/lead_import.py).
Cell = StrictStr | StrictInt | StrictFloat | StrictBool | None


class ImportLeadRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int | None = Field(default=None, ge=1, le=1_000_000)
    name: Cell = None
    phone: Cell = None
    email: Cell = None
    client_notes: Cell = None
    operation: Cell = None
    channel: Cell = None
    stage: Cell = None
    lost_reason: Cell = None
    agent_email: Cell = None
    unit_code: Cell = None
    development: Cell = None
    created_on: Cell = None
    note: Cell = None
    note_on: Cell = None


class ImportLeadsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool
    rows: list[ImportLeadRow] = Field(min_length=1, max_length=1000)


ImportStatus = Literal["created", "client_existed", "skipped", "error"]


class ImportRowResult(BaseModel):
    row: int
    status: ImportStatus
    messages: list[str]
    client_id: uuid.UUID | None
    lead_id: uuid.UUID | None


class ImportSummary(BaseModel):
    total: int
    created: int
    client_existed: int
    skipped: int
    errors: int


class ImportLeadsResult(BaseModel):
    dry_run: bool
    summary: ImportSummary
    rows: list[ImportRowResult]
