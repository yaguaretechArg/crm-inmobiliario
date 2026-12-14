from fastapi import APIRouter, Depends, Request
from psycopg import sql

from ..auth import Caller, get_caller
from ..db import Conn, Database
from ..errors import ApiProblem, no_membership
from ..modules import public_config
from ..schemas import Me, MePatch
from ..settings import Settings

router = APIRouter(tags=["sesión"])


def _me(conn: Conn, settings: Settings) -> Me:
    # RLS limits every table to the caller's organization; the role comes from the membership,
    # not from the token, so a role changed after the token was issued shows right away.
    row = conn.execute(
        """
        select p.id as user_id, p.full_name, p.email, p.avatar_path, m.role,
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
            "user": {
                "id": row["user_id"],
                "name": row["full_name"],
                "email": row["email"],
                "role": row["role"],
                "avatar_path": row["avatar_path"],
            },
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


@router.get("/me", response_model=Me, operation_id="getMe")
def get_me(request: Request, caller: Caller = Depends(get_caller)) -> Me:
    """Usuario actual, su organización, su marca y los módulos activos."""
    db: Database = request.app.state.db
    with db.member_tx(caller) as conn:
        return _me(conn, request.app.state.settings)


@router.patch("/me", response_model=Me, operation_id="updateMe")
def update_me(body: MePatch, request: Request, caller: Caller = Depends(get_caller)) -> Me:
    """El usuario edita su propio nombre y su foto. El email no se edita desde acá."""
    changes = body.model_dump(exclude_unset=True)
    db: Database = request.app.state.db
    with db.member_tx(caller) as conn:
        me = _me(conn, request.app.state.settings)  # 403 without an active membership
        if "avatar_path" in changes and changes["avatar_path"] is not None:
            # The front uploads to Storage first; only the user's own fixed path, already there.
            own = f"{me.organization.id}/{me.user.id}/avatar"
            if changes["avatar_path"] != own:
                raise ApiProblem(422, "Foto inválida", "invalid", detail="avatar_path")
            uploaded = conn.execute(
                "select 1 from storage.objects where bucket_id = 'avatars' and name = %s", (own,)
            ).fetchone()
            if uploaded is None:
                raise ApiProblem(422, "Subí la foto antes de guardarla", "invalid", detail="avatar_path")
        if "name" in changes:
            changes["full_name"] = changes.pop("name")
        if changes:
            assignments = sql.SQL(", ").join(
                sql.SQL("{} = {}").format(sql.Identifier(col), sql.Placeholder(col)) for col in changes
            )
            conn.execute(sql.SQL("update public.profiles set {} where id = auth.uid()").format(assignments), changes)
        return _me(conn, request.app.state.settings)
