"""Modules per organization (organization_modules): mounting them in the API and their public config.

A module's routes take their connection from `require_module(key)`: it opens the request's
transaction, answers 404 when the organization does not have the module on (the contract: a module
that is off does not exist), and hands the same connection to the route. One transaction per request,
so the time budget of db.py holds. Turning a module off never deletes its data.
"""

from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import quote

from fastapi import Depends, Request

from .auth import Caller, get_caller
from .db import Conn, Database
from .errors import not_found
from .settings import Settings


def public_url(settings: Settings, path: str | None) -> str | None:
    """Public URL of a file in the bucket `org-public` (columns and configs keep `<org_id>/...`)."""
    return f"{settings.public_files_url}/{quote(path)}" if path else None


def public_config(settings: Settings, config: dict[str, Any]) -> dict[str, Any]:
    """The config a module shows the front (/me, its own routes): stored paths become public URLs."""
    out = {k: v for k, v in config.items() if k != "image_path"}
    if "image_path" in config:
        out["image_url"] = public_url(settings, config["image_path"])
    return out


def require_module(key: str) -> Callable[..., Iterator[Conn]]:
    """Dependency for the routes of module `key`: the request's connection, or 404 if it is off.

    Declare it with `Depends(..., scope="function")`: the transaction then commits when the route
    returns, before the response goes out, so a failure at commit reaches the client.
    """

    def dependency(request: Request, caller: Caller = Depends(get_caller)) -> Iterator[Conn]:
        db: Database = request.app.state.db
        with db.member_tx(caller) as conn:
            enabled = conn.execute(
                """
                select 1 from public.organization_modules
                where org_id = app.org_id() and module_key = %s and enabled
                """,
                (key,),
            ).fetchone()
            if enabled is None:
                raise not_found()
            yield conn

    dependency.module_key = key  # type: ignore[attr-defined]  # read by the test that every module route is guarded
    return dependency
