"""Importing a surveyed catalog: idempotent, keeps statuses set in the CRM, writes nothing on bad input."""

import itertools
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import psycopg
import pytest

from crm_api.catalog_import import CatalogImportError, import_catalog, load, main, storage_uploader

WEB = Path(__file__).resolve().parents[2] / "web"


@pytest.fixture(scope="module")
def org(schema: str) -> str:
    with psycopg.connect(schema, autocommit=True) as conn:
        row = conn.execute(
            """select app.create_organization('delta', 'Delta', '{"display_name": "Delta", "primary": "#000", "primary_ink": "#fff"}', '595')"""
        ).fetchone()
    assert row is not None
    return str(row[0])


class Uploads:
    def __init__(self, fail_after: int | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail_after = fail_after

    def __call__(self, path: str, file: Path) -> None:
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise CatalogImportError(f"Storage answered 500 for {path}")
        self.calls.append((path, file.name))


def _catalog(tmp_path: Path, **changes: Any) -> tuple[Path, Path]:
    photos = tmp_path / "public"
    (photos / "img").mkdir(parents=True, exist_ok=True)
    for name in ("dev-1.jpg", "unit-1.jpg"):
        (photos / "img" / name).write_bytes(b"\xff\xd8 jpeg")
    data: dict[str, Any] = {
        "developments": [
            {"id": "dev-1", "name": "Altos del Río", "city": "Encarnación", "address": None, "status": "En obra",
             "description": "Frente al río", "financing": None, "cover_url": "/img/dev-1.jpg"},
            {"id": "dev-2", "name": "Loteo Norte", "city": "Hohenau", "address": "Ruta 6", "status": None,
             "description": "", "financing": "60 cuotas", "cover_url": None},
        ],
        "units": [
            {"id": "unit-1", "code": "#VT1", "title": "Casa 1", "kind": "casa", "operation": "venta", "status": "disponible",
             "city": "Encarnación", "area_m2": 120, "price": 95000, "currency": "USD", "development_id": "dev-1",
             "cover_url": "/img/unit-1.jpg"},
            {"id": "unit-2", "code": "#VT2", "title": "Lote 4", "kind": "lote", "operation": "venta", "status": "reservado",
             "city": "Hohenau", "area_m2": 450.5, "price": None, "currency": "USD", "development_id": "dev-2", "cover_url": None},
            {"id": "unit-3", "code": "#AL3", "title": "Depto reventa", "kind": "departamento", "operation": "alquiler",
             "city": "Encarnación", "area_m2": None, "price": 3500000, "currency": "PYG", "development_id": None},
        ],
        "clients": [{"ignored": True}],
    }  # fmt: skip
    for key, value in changes.items():
        data[key] = value
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path, photos


def _rows(schema: str, org: str) -> dict[str, Any]:
    with psycopg.connect(schema) as conn:
        devs = conn.execute(
            "select source_ref, name, cover_path from developments where org_id = %s order by source_ref", (org,)
        ).fetchall()
        units = conn.execute(
            """
            select u.code, u.status, u.price::float, u.cover_path, d.source_ref
            from units u left join developments d on d.id = u.development_id
            where u.org_id = %s order by u.code
            """,
            (org,),
        ).fetchall()
    return {"devs": devs, "units": units}


class TestImport:
    def test_imports_rows_and_photos_then_a_second_run_updates_without_duplicating(
        self, schema: str, org: str, tmp_path: Path
    ) -> None:
        path, photos = _catalog(tmp_path)
        uploads = Uploads()
        result = import_catalog(schema, "DELTA", load(path), photos, uploads)
        assert (result.developments, result.units, result.photos) == (2, 3, 2)
        assert uploads.calls == [
            (f"{org}/developments/dev-1.jpg", "dev-1.jpg"),
            (f"{org}/units/unit-1.jpg", "unit-1.jpg"),
        ]
        rows = _rows(schema, org)
        assert rows["devs"] == [
            ("dev-1", "Altos del Río", f"{org}/developments/dev-1.jpg"),
            ("dev-2", "Loteo Norte", None),
        ]
        assert rows["units"] == [
            ("#AL3", "disponible", 3500000.0, None, None),
            ("#VT1", "disponible", 95000.0, f"{org}/units/unit-1.jpg", "dev-1"),
            ("#VT2", "reservado", None, None, "dev-2"),
        ]

        # Agents sell a unit in the CRM; the website changes a price; the import runs again without photos.
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute("update units set status = 'vendido' where org_id = %s and code = '#VT1'", (org,))
        units = json.loads(path.read_text())["units"]
        units[0]["price"] = 99000
        path, _ = _catalog(tmp_path, units=units)
        again = import_catalog(schema, "delta", load(path), None, None)
        assert (again.developments, again.units, again.photos) == (2, 3, 0)
        after = _rows(schema, org)
        assert len(after["devs"]) == 2 and len(after["units"]) == 3
        assert after["units"][1] == (
            "#VT1",
            "vendido",
            99000.0,
            f"{org}/units/unit-1.jpg",
            "dev-1",
        )  # status and photo kept

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            (
                {"units": [{"code": "#X", "title": "X", "kind": "chalet", "operation": "venta", "city": "C"}]},
                "`kind` must be one of",
            ),
            (
                {
                    "units": [
                        {
                            "code": "#X",
                            "title": "X",
                            "kind": "casa",
                            "operation": "venta",
                            "city": "C",
                            "development_id": "dev-9",
                        }
                    ]
                },
                "is not in the file",
            ),
            (
                {
                    "units": [
                        {
                            "code": "#X",
                            "title": "X",
                            "kind": "casa",
                            "operation": "venta",
                            "city": "C",
                            "price": "mucho",
                        }
                    ]
                },
                "`price` must be a number",
            ),
            (
                {
                    "units": [
                        {
                            "code": "#X",
                            "title": "X",
                            "kind": "casa",
                            "operation": "venta",
                            "city": "C",
                            "cover_url": "/img/nope.jpg",
                        }
                    ]
                },
                "photo not found",
            ),
            (
                {
                    "units": [
                        {
                            "code": "#X",
                            "title": "X",
                            "kind": "casa",
                            "operation": "venta",
                            "city": "C",
                            "cover_url": "/../etc/passwd",
                        }
                    ]
                },
                "must be a path like",
            ),
            ({"developments": [{"id": "dev-1", "name": " ", "city": "C"}]}, "`name` must be a non-empty text"),
            ({"developments": "nope"}, "must be a list of objects"),
        ],
    )
    def test_bad_input_writes_nothing(
        self, schema: str, org: str, tmp_path: Path, change: dict[str, Any], message: str
    ) -> None:
        before = _rows(schema, org)
        path, photos = _catalog(tmp_path, **change)
        with pytest.raises(CatalogImportError, match=message):
            import_catalog(schema, "delta", load(path), photos, Uploads())
        assert _rows(schema, org) == before

    def test_an_unknown_organization_or_photos_without_storage_write_nothing(self, schema: str, tmp_path: Path) -> None:
        path, photos = _catalog(tmp_path)
        with pytest.raises(CatalogImportError, match="no organization with slug 'zzz'"):
            import_catalog(schema, "zzz", load(path), photos, Uploads())
        with pytest.raises(CatalogImportError, match="photos need SUPABASE_URL"):
            import_catalog(schema, "delta", load(path), photos, None)

    def test_a_storage_failure_halfway_writes_no_rows_and_says_what_was_uploaded(
        self, schema: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with psycopg.connect(schema, autocommit=True) as conn:
            row = conn.execute(
                """select app.create_organization('epsilon', 'Epsilon', '{"display_name": "E", "primary": "#000", "primary_ink": "#fff"}')"""
            ).fetchone()
        assert row is not None
        path, photos = _catalog(tmp_path)
        with pytest.raises(CatalogImportError, match=r"1 photos were already uploaded, none of the rows"):
            import_catalog(schema, "epsilon", load(path), photos, Uploads(fail_after=1))
        assert _rows(schema, str(row[0])) == {"devs": [], "units": []}

    def test_the_surveyed_solari_catalog_imports_whole(self, schema: str, tmp_path: Path) -> None:
        with psycopg.connect(schema, autocommit=True) as conn:
            conn.execute(
                """select app.create_organization('solari-prueba', 'Solari prueba', '{"display_name": "S", "primary": "#000", "primary_ink": "#fff"}', '595')"""
            )
        fixture = load(WEB / "src" / "mocks" / "fixtures" / "solari.json")
        samples = {lot["unit_id"] for lot in fixture["aguavista_lots"] if lot.get("sample")}
        real_units = [u for u in fixture["units"] if u["id"] not in samples]
        uploads = Uploads()
        result = import_catalog(schema, "solari-prueba", fixture, WEB / "public", uploads)
        # The 24 lots made up for the demo (and their units) are not imported.
        assert (result.developments, result.units, result.lots, result.skipped_samples) == (28, 120, 32, 24)
        assert len(real_units) == 120 and result.plan
        photos = sum(1 for r in fixture["developments"] + real_units if r.get("cover_url")) + 1  # + the plan
        assert result.photos == photos


PLAN = {
    "development_id": "dev-1", "image_url": "/img/plan.jpg", "image_width": 3000, "image_height": 2000,
    "sectors": [{"key": "marina", "label": "Marina"}],
    "financing_plans": [{"id": "contado", "name": "Contado", "down_payment_pct": 100, "installments": 0, "discount_pct": 10, "annual_rate_pct": 0}],
}  # fmt: skip
SQUARE = [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2], [0.1, 0.2]]


def _with_lots(tmp_path: Path, **plan_changes: Any) -> tuple[Path, Path]:
    """Two units of dev-1 with lots, one of them made up for the demo (sample), and the plan."""
    path, photos = _catalog(tmp_path)
    (photos / "img" / "plan.jpg").write_bytes(b"\xff\xd8 plan")
    data = json.loads(path.read_text())
    data["units"].append(
        {"id": "unit-sim", "code": "AV-SIM", "title": "Lote simulado", "kind": "lote", "operation": "venta",
         "city": "Encarnación", "development_id": "dev-1"}
    )  # fmt: skip
    data["aguavista_lots"] = [
        {"unit_id": "unit-1", "number": "3", "block": "63", "sector": "marina", "front_m": 15, "features": ["al lago"],
         "polygon": SQUARE, "approximate": True, "sample": False},
        {"unit_id": "unit-sim", "number": "9", "block": "1", "sector": "golf", "front_m": None, "features": [],
         "polygon": SQUARE, "approximate": False, "sample": True},
    ]  # fmt: skip
    data["aguavista_plan"] = {**PLAN, **plan_changes}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path, photos


_orgs = itertools.count(1)


def _new_org(schema: str, slug: str | None = None) -> tuple[str, str]:
    """An organization of its own for one test: (slug, id)."""
    slug = slug or f"lots-{next(_orgs)}"
    with psycopg.connect(schema, autocommit=True) as conn:
        row = conn.execute(
            """select app.create_organization(%s, 'Lotes', '{"display_name": "L", "primary": "#000", "primary_ink": "#fff"}', '595')""",
            (slug,),
        ).fetchone()
    assert row is not None
    return slug, str(row[0])


@pytest.fixture(scope="module")
def zeta(schema: str) -> str:
    return _new_org(schema, "zeta-lots")[1]


class TestAguavista:
    def test_imports_real_lots_and_the_plan_skips_samples_and_leaves_the_module_off(
        self, schema: str, zeta: str, tmp_path: Path
    ) -> None:
        path, photos = _with_lots(tmp_path)
        uploads = Uploads()
        result = import_catalog(schema, "zeta-lots", load(path), photos, uploads)
        assert (result.units, result.lots, result.plan, result.skipped_samples) == (3, 1, True, 1)
        assert (f"{zeta}/aguavista/plan.jpg", "plan.jpg") in uploads.calls
        with psycopg.connect(schema) as conn:
            lots = conn.execute(
                "select u.code, l.number, l.block, l.polygon, l.approximate, l.features from aguavista_lots l"
                " join units u on u.id = l.unit_id where l.org_id = %s",
                (zeta,),
            ).fetchall()
            module = conn.execute(
                "select enabled, config from organization_modules where org_id = %s and module_key = 'aguavista'",
                (zeta,),
            ).fetchone()
            dev = conn.execute(
                "select id from developments where org_id = %s and source_ref = 'dev-1'", (zeta,)
            ).fetchone()
            sim = conn.execute("select count(*) from units where org_id = %s and code = 'AV-SIM'", (zeta,)).fetchone()
        assert lots == [("#VT1", "3", "63", SQUARE, True, ["al lago"])]
        assert sim == (0,)
        assert module is not None and dev is not None
        enabled, config = module
        assert enabled is False  # turning it on is a step of the onboarding
        assert config["development_id"] == str(dev[0]) and config["image_path"] == f"{zeta}/aguavista/plan.jpg"
        assert config["sectors"] == PLAN["sectors"] and config["image_width"] == 3000

        # Again, without photos: lots updated in place, the plan keeps its uploaded image.
        again = import_catalog(schema, "zeta-lots", load(path), None, None)
        assert (again.lots, again.plan, again.photos) == (1, True, 0)
        with psycopg.connect(schema) as conn:
            count = conn.execute("select count(*) from aguavista_lots where org_id = %s", (zeta,)).fetchone()
            path_after = conn.execute(
                "select config ->> 'image_path' from organization_modules where org_id = %s and module_key = 'aguavista'",
                (zeta,),
            ).fetchone()
        assert count == (1,) and path_after == (f"{zeta}/aguavista/plan.jpg",)

    def test_a_sample_lot_skips_its_unit_also_when_the_unit_is_known_by_its_code(
        self, schema: str, tmp_path: Path
    ) -> None:
        slug, org_id = _new_org(schema)
        path, photos = _with_lots(tmp_path)
        data = json.loads(path.read_text())
        data["units"][-1].pop("id")  # the made-up unit, now known only by its code (AV-SIM)
        data["aguavista_lots"][1]["unit_id"] = "AV-SIM"
        path.write_text(json.dumps(data), encoding="utf-8")
        result = import_catalog(schema, slug, load(path), photos, Uploads())
        assert (result.units, result.skipped_samples) == (3, 1)
        with psycopg.connect(schema) as conn:
            assert conn.execute(
                "select count(*) from units where org_id = %s and code = 'AV-SIM'", (org_id,)
            ).fetchone() == (0,)

    @pytest.mark.parametrize(
        ("lot", "plan", "message"),
        [
            ({"polygon": [[0.1, 0.1], [1.5, 0.2], [0.2, 0.2]]}, {}, "between 0 and 1"),
            ({"polygon": [[0.1, 0.1]]}, {}, "at least 3"),
            ({"unit_id": "unit-9"}, {}, "is not in the file"),
            ({"features": "lago"}, {}, "`features` must be a list"),
            ({"approximate": "sí"}, {}, "`approximate` must be true or false"),
            ({}, {"development_id": "dev-9"}, "development 'dev-9' is not in the file"),
            ({}, {"image_width": 0}, "positive integers"),
            ({}, {"sectors": [{"key": "x"}]}, "invalid sectors or financing_plans"),
        ],
    )
    def test_a_bad_lot_or_plan_writes_nothing(
        self, schema: str, tmp_path: Path, lot: dict[str, Any], plan: dict[str, Any], message: str
    ) -> None:
        path, photos = _with_lots(tmp_path, **plan)
        data = json.loads(path.read_text())
        data["aguavista_lots"][0].update(lot)
        path.write_text(json.dumps(data), encoding="utf-8")
        slug, org_id = _new_org(schema)
        with pytest.raises(CatalogImportError, match=message):
            import_catalog(schema, slug, load(path), photos, Uploads())
        assert _rows(schema, org_id) == {"devs": [], "units": []}

    def test_the_plan_needs_its_image_the_first_time(self, schema: str, tmp_path: Path) -> None:
        slug, _ = _new_org(schema)
        path, _ = _with_lots(tmp_path)
        with pytest.raises(CatalogImportError, match="the plan needs its image"):
            import_catalog(schema, slug, load(path), None, None)


class TestCommandLine:
    def test_refuses_without_the_database_or_storage_configuration(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path, photos = _catalog(tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        assert main(["--org", "delta", "--catalog", str(path), "--skip-photos"]) == 2
        monkeypatch.setenv("DATABASE_URL", "postgresql://x@/y")
        monkeypatch.delenv("SUPABASE_URL", raising=False)
        assert main(["--org", "delta", "--catalog", str(path), "--photos", str(photos)]) == 2
        monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
        monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
        assert main(["--org", "delta", "--catalog", str(path), "--photos", str(photos)]) == 2
        assert "SUPABASE_SECRET_KEY is missing" in capsys.readouterr().err

    def test_imports_with_skip_photos(
        self, schema: str, org: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path, _ = _catalog(tmp_path)
        monkeypatch.setenv("DATABASE_URL", schema)
        assert main(["--org", "delta", "--catalog", str(path), "--skip-photos"]) == 0
        assert "Imported 2 developments and 3 units (0 photos), 0 Aguavista lots;" in capsys.readouterr().out
        bad, _ = _catalog(tmp_path, developments="nope")
        assert main(["--org", "delta", "--catalog", str(bad), "--skip-photos"]) == 1
        assert "Nothing imported:" in capsys.readouterr().err


class TestStorageUploader:
    def test_sends_the_key_only_as_apikey_and_upserts_the_encoded_path(self, tmp_path: Path) -> None:
        seen: list[dict[str, Any]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"]))
                headers = {k.lower(): v for k, v in self.headers.items()}  # HTTP header names ignore case
                seen.append({"path": self.path, "headers": headers, "body": body})
                self.send_response(400 if "bad" in self.path else 200)
                self.end_headers()

            def log_message(self, *args: Any) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            upload = storage_uploader(f"http://127.0.0.1:{server.server_port}/", "sb_secret_test")
            photo = tmp_path / "a b.jpg"
            photo.write_bytes(b"jpeg")
            upload("org/units/a b.jpg", photo)
            with pytest.raises(CatalogImportError, match="Storage answered 400"):
                upload("org/units/bad.jpg", photo)
        finally:
            server.shutdown()
            server.server_close()
        first = seen[0]
        assert first["path"] == "/storage/v1/object/org-public/org/units/a%20b.jpg"
        assert first["headers"]["apikey"] == "sb_secret_test" and "authorization" not in first["headers"]
        assert (first["headers"]["x-upsert"], first["headers"]["content-type"], first["body"]) == (
            "true",
            "image/jpeg",
            b"jpeg",
        )

    def test_an_unreachable_storage_is_an_import_error(self, tmp_path: Path) -> None:
        photo = tmp_path / "a.jpg"
        photo.write_bytes(b"jpeg")
        with socket.socket() as s:  # a port nobody listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with pytest.raises(CatalogImportError, match="cannot reach Storage"):
            storage_uploader(f"http://127.0.0.1:{port}", "k", timeout=2)("org/a.jpg", photo)
