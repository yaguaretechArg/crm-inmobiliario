"""Runs the lead assistant's cases (cases.yaml) against the TEST environment and reports, per field,
how often the proposal is right, missing, invented or wrong, plus the time and cost of each load.

    cd api && AWS_PROFILE=yaguaretech uv run python evals/lead_proposals/run.py [--only id,id] [--cases file.yaml]
    cd api && AWS_PROFILE=yaguaretech uv run python evals/lead_proposals/run.py --local [--model claude-…]

Only the «Pruebas» organization of the test environment: never production. Every load is a real
call to the model (with Claude Haiku 5.5, about USD 0.001 each). It signs in as a throwaway agent
created for the run and deleted at the end (also when the run fails); the usage rows stay in
ai_usage, without author, as the record of what was spent. Needs the Supabase CLI (logged in) for
the project's secret key and AWS access to the test database's secret. The report goes to
evals/lead_proposals/results/ (not committed).

--local measures the prompt and the validation of THIS checkout without deploying it: it reads the
«Pruebas» catalog (read only), calls the model with the repo's ClaudeAssistant and builds the proposal
with the route's own build_proposal. Nothing is written: no user, no ai_usage row (the cost comes from
the model's usage). --model tries another model the same way (a price must be in assistant.PRICES).
"""

import argparse
import json
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import boto3
import psycopg
import yaml
from grading import FIELDS, grade

from crm_api.assistant import PRICES, ClaudeAssistant, context_for
from crm_api.routes.ai import build_proposal
from crm_api.settings import Settings

HERE = Path(__file__).parent
# The test environment only (supabase/README.md, «Entorno de pruebas»).
PROJECT_REF = "qqqsexfknlwkdvrycfti"
SUPABASE_URL = f"https://{PROJECT_REF}.supabase.co"
PUBLISHABLE_KEY = "sb_publishable_Y7AnnRAShWd-yKZJRkxY8w_wr80YJEY"  # public by design
API_URL = "https://9whha15omi.execute-api.sa-east-1.amazonaws.com/api/v1"
DB_SECRET = "crm-inmobiliario-pruebas/database-url"  # noqa: S105 - the secret's name, not its value
ORG_SLUG = "pruebas"
ANTHROPIC_SECRET = "crm-inmobiliario/anthropic-api-key"  # noqa: S105 - the secret's name, not its value
# The route gives the model what is left of the Lambda's time; the local runs, a fixed amount.
LOCAL_TIMEOUT_S = 20.0


def http(method: str, url: str, headers: dict[str, str], body: Any = None, timeout: float = 40) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    if not url.startswith("https://"):  # only the fixed endpoints above
        raise ValueError(f"not an https URL: {url}")
    request = urllib.request.Request(  # noqa: S310 - checked just above
        url, data=data, method=method, headers={"Content-Type": "application/json", **headers}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - https only
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw.decode(errors="replace")


def secret_key() -> str:
    out = subprocess.run(  # noqa: S603 - fixed arguments, no user input
        ["supabase", "projects", "api-keys", "--project-ref", PROJECT_REF, "--reveal", "-o", "json"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    keys = json.loads(out[out.index("[") :])
    return next(k["api_key"] for k in keys if k.get("type") == "secret")


def database_url() -> str:
    value = boto3.client("secretsmanager", region_name="sa-east-1").get_secret_value(SecretId=DB_SECRET)["SecretString"]
    # The same project as the API's URL above, or the run would write in another environment.
    if f"postgres.{PROJECT_REF}" not in value:
        sys.exit(f"{DB_SECRET} is not the database of project {PROJECT_REF}: nothing was run")
    return str(value).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, default=HERE / "cases.yaml")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--local", action="store_true", help="this checkout's prompt, without deploying it")
    parser.add_argument("--model", help="with --local: another model (default: the API's setting)")
    args = parser.parse_args()
    if args.model and not args.local:
        sys.exit("--model only works with --local: the deployed API uses its own setting")

    cases = yaml.safe_load(args.cases.read_text())["cases"]
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if not cases:
        sys.exit("no cases to run")

    if args.local:
        run_local(cases, args.model)
        return

    key, db_url = secret_key(), database_url()
    admin = {"apikey": key, "Authorization": f"Bearer {key}"}
    email = f"eval-{secrets.token_hex(4)}@example.com"
    password = "Eval" + secrets.token_hex(10) + "9"
    status, user = http(
        "POST",
        f"{SUPABASE_URL}/auth/v1/admin/users",
        admin,
        {"email": email, "password": password, "email_confirm": True},
    )
    if status != 200:
        sys.exit(f"could not create the throwaway user: {status}")
    user_id = user["id"]
    started_at = datetime.now().astimezone()
    results: list[dict[str, Any]] = []
    try:
        with psycopg.connect(db_url, prepare_threshold=None, autocommit=True) as conn:
            conn.execute(
                "insert into public.profiles (id, full_name, email) values (%s, 'Evaluación asistente', %s)",
                (user_id, email),
            )
            conn.execute(
                "insert into public.memberships (org_id, user_id, role)"
                " select id, %s, 'agent' from public.organizations where slug = %s",
                (user_id, ORG_SLUG),
            )
        status, session = http(
            "POST",
            f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
            {"apikey": PUBLISHABLE_KEY},
            {"email": email, "password": password},
        )
        if status != 200:
            sys.exit(f"could not sign in: {status}")
        auth = {"Authorization": f"Bearer {session['access_token']}"}

        codes = {u["id"]: u["code"] for u in http("GET", f"{API_URL}/units", auth)[1]}
        developments = {d["id"]: d["name"] for d in http("GET", f"{API_URL}/developments", auth)[1]}
        types = {t["id"]: t["key"] for t in http("GET", f"{API_URL}/interaction-types", auth)[1]}

        for case in cases:
            t0 = time.monotonic()
            status, body = http(
                "POST", f"{API_URL}/ai/lead-proposals", auth, {"text": case["text"], "source": case["source"]}
            )
            seconds = round(time.monotonic() - t0, 2)
            row: dict[str, Any] = {"id": case["id"], "about": case["about"], "status": status, "seconds": seconds}
            if status == 200:
                row["fields"] = grade(body, case["expected"], codes, developments, types)
                row["summary"] = body["interaction"]["body"]
            else:
                row["error"] = body
            results.append(row)
            marks = " ".join(
                f"{f}:{row['fields'][f]['result']}"
                for f in FIELDS
                if row.get("fields") and row["fields"][f]["result"] != "ok"
            )
            print(f"{case['id']:42} {status} {seconds:5.1f}s  {marks or ('all ok' if status == 200 else '')}")

        with psycopg.connect(db_url, prepare_threshold=None) as conn:
            usage = conn.execute(
                "select status, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd"
                " from public.ai_usage where user_id = %s order by created_at",
                (user_id,),
            ).fetchall()
    finally:
        http("DELETE", f"{SUPABASE_URL}/auth/v1/admin/users/{user_id}", admin)

    for row, u in zip(results, usage, strict=False):
        row["usage"] = {
            "status": u[0],
            "input": u[1],
            "output": u[2],
            "cache_read": u[3],
            "cache_write": u[4],
            "cost_usd": float(u[5]),
        }
    report(results, started_at)


def run_local(cases: list[dict[str, Any]], model: str | None) -> None:
    db_url = database_url()
    started_at = datetime.now().astimezone()
    with psycopg.connect(db_url, prepare_threshold=None) as conn:
        conn.read_only = True
        org = conn.execute("select id, phone_country from public.organizations where slug = %s", (ORG_SLUG,)).fetchone()
        if org is None:
            sys.exit(f"organization {ORG_SLUG} not found")
        org_id, country = org
        # The same queries as routes/ai.py, filtered by the organization (RLS does it there).
        cols = ("id", "key", "name")
        types = [
            dict(zip(cols, r, strict=True))
            for r in conn.execute(
                "select id, key, name from public.interaction_types"
                " where org_id = %s and fields = 'none' and not system order by position, key",
                (org_id,),
            )
        ]
        developments = [
            dict(zip(("id", "name", "city"), r, strict=True))
            for r in conn.execute(
                "select id, name, city from public.developments where org_id = %s order by name, id", (org_id,)
            )
        ]
        units = [
            dict(zip(("id", "code", "title", "development_id"), r, strict=True))
            for r in conn.execute(
                "select id, code, title, development_id from public.units where org_id = %s order by code, id",
                (org_id,),
            )
        ]
        settings = Settings(
            supabase_url=SUPABASE_URL,
            database_url=db_url,
            anthropic_model=model or Settings.model_fields["anthropic_model"].default,
            anthropic_secret_id=ANTHROPIC_SECRET,
            anthropic_api_key="",
        )
        if settings.anthropic_model not in PRICES:
            sys.exit(f"no price for {settings.anthropic_model} in assistant.PRICES")
        assistant = ClaudeAssistant(settings)
        context = context_for(types, developments, units)
        codes = {str(u["id"]): u["code"] for u in units}
        dev_names = {str(d["id"]): d["name"] for d in developments}
        type_keys = {str(t["id"]): t["key"] for t in types}
        print(f"local run: model {settings.anthropic_model}, prompt of this checkout\n")

        results: list[dict[str, Any]] = []
        for case in cases:
            t0 = time.monotonic()
            row: dict[str, Any] = {"id": case["id"], "about": case["about"]}
            try:
                reply = assistant.propose(context, case["text"], LOCAL_TIMEOUT_S)
            except Exception as e:
                row.update(status=type(e).__name__, seconds=round(time.monotonic() - t0, 2), error=str(e))
                results.append(row)
                print(f"{case['id']:42} {row['status']}")
                continue
            proposal = build_proposal(reply.data, case["text"], types, developments, units)
            existing = None
            if proposal["client"]["phone"]:
                hit = conn.execute(
                    "select name from public.clients"
                    " where org_id = %s and phone_normalized = app.normalize_phone(%s, %s) limit 1",
                    (org_id, proposal["client"]["phone"], country),
                ).fetchone()
                existing = {"name": hit[0]} if hit else None
            body = _as_response(proposal, existing)
            row.update(status=200, seconds=round(time.monotonic() - t0, 2))
            row["fields"] = grade(body, case["expected"], codes, dev_names, type_keys)
            row["summary"] = body["interaction"]["body"]
            u = reply.usage
            row["usage"] = {
                "status": "ok",
                "input": u.input,
                "output": u.output,
                "cache_read": u.cache_read,
                "cache_write": u.cache_write,
                "cost_usd": float(u.cost_usd(settings.anthropic_model)),
            }
            results.append(row)
            marks = " ".join(f"{f}:{row['fields'][f]['result']}" for f in FIELDS if row["fields"][f]["result"] != "ok")
            print(f"{case['id']:42} 200 {row['seconds']:5.1f}s  {marks or 'all ok'}")
    report(results, started_at)


def _as_response(proposal: dict[str, Any], existing: dict[str, Any] | None) -> dict[str, Any]:
    """build_proposal's output with string ids, like the JSON the API answers."""
    lead = {k: (str(v) if k.endswith("_id") and v is not None else v) for k, v in proposal["lead"].items()}
    interaction = {**proposal["interaction"], "type_id": str(proposal["interaction"]["type_id"])}
    return {**proposal, "lead": lead, "interaction": interaction, "existing_client": existing}


def report(results: list[dict[str, Any]], started_at: datetime) -> None:
    graded = [r for r in results if "fields" in r]
    others = Counter(r["status"] for r in results if "fields" not in r)
    print(f"\n{len(graded)} of {len(results)} cases answered (others: {dict(others) or 'none'})")
    print(f"\n{'field':12} {'ok':>4} {'missing':>8} {'invented':>9} {'wrong':>6}")
    for field in FIELDS:
        count = Counter(r["fields"][field]["result"] for r in graded)
        print(f"{field:12} {count['ok']:4} {count['missing']:8} {count['invented']:9} {count['wrong']:6}")
    all_ok = sum(all(v["result"] == "ok" for v in r["fields"].values()) for r in graded)
    print(f"\ncases with every field right: {all_ok} of {len(graded)}")
    seconds = sorted(r["seconds"] for r in results)
    if seconds:
        print(f"time per load: median {seconds[len(seconds) // 2]} s, slowest {seconds[-1]} s")
    costs = [r["usage"]["cost_usd"] for r in results if "usage" in r]
    if costs:
        print(f"cost: total USD {sum(costs):.4f}, mean USD {sum(costs) / len(costs):.4f} per load")
    for r in graded:
        for field, v in r["fields"].items():
            if v["result"] != "ok":
                print(f"  {r['id']}: {field} {v['result']} (got {v['got']!r}, expected {v['expected']!r})")

    out = HERE / "results"
    out.mkdir(exist_ok=True)
    path = out / f"{started_at:%Y%m%d-%H%M%S}.json"
    path.write_text(
        json.dumps({"started_at": started_at.isoformat(), "results": results}, ensure_ascii=False, indent=2)
    )
    print(f"\nreport: {path.relative_to(HERE.parent.parent)}")


if __name__ == "__main__":
    main()
