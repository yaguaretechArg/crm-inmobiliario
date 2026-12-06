from fastapi import APIRouter, Depends, Request

from ..auth import Caller, get_caller
from ..db import Database
from ..errors import no_membership
from ..modules import public_config
from ..schemas import Me
from ..settings import Settings

router = APIRouter(tags=["sesión"])


@router.get("/me", response_model=Me, operation_id="getMe")
def get_me(request: Request, caller: Caller = Depends(get_caller)) -> Me:
    """Usuario actual, su organización, su marca y los módulos activos."""
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    with db.member_tx(caller) as conn:
        # RLS limits every table to the caller's organization; the role comes from the membership,
        # not from the token, so a role changed after the token was issued shows right away.
        row = conn.execute(
            """
            select p.id as user_id, p.full_name, p.email, m.role,
                   o.id as org_id, o.slug, o.name, coalesce(o.settings -> 'branding', '{}'::jsonb) as branding
            from public.memberships m
            join public.profiles p on p.id = m.user_id
            join public.organizations o on o.id = m.org_id
            where m.user_id = auth.uid() and m.org_id = app.org_id() and m.active
            """
        ).fetchone()
        if row is None:
            raise no_membership()
        modules = conn.execute(
            """
            select module_key as key, config from public.organization_modules
            where org_id = app.org_id() and enabled
            order by module_key
            """
        ).fetchall()
    return Me.model_validate(
        {
            "user": {"id": row["user_id"], "name": row["full_name"], "email": row["email"], "role": row["role"]},
            "organization": {
                "id": row["org_id"],
                "slug": row["slug"],
                "name": row["name"],
                "branding": row["branding"],
            },
            # The public config: stored file paths become URLs (modules.public_config).
            "modules": [{"key": m["key"], "config": public_config(settings, m["config"])} for m in modules],
        }
    )
