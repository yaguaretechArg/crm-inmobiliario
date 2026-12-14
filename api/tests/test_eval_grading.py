"""The comparison used by the lead assistant's evals (api/evals/lead_proposals/grading.py)."""

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parents[1] / "evals" / "lead_proposals"))
from grading import FIELDS, grade, grade_field  # the evals folder is not a package

CASES = Path(__file__).parents[1] / "evals" / "lead_proposals" / "cases.yaml"


class TestGradeField:
    @pytest.mark.parametrize(
        ("field", "got", "expected", "result"),
        [
            ("name", "Valeria Núñez", "Valeria Núñez", "ok"),
            ("name", "valeria nuñez", "Valeria Núñez", "ok"),  # case and accents do not count
            ("name", None, "Valeria Núñez", "missing"),
            ("name", "Carla", None, "invented"),
            ("name", "Carla", "Pedro Giménez", "wrong"),
            ("phone", "+595 981 456 789", "0981456789", "ok"),  # country code or local 0, same line
            ("phone", "0981 456 788", "0981456789", "wrong"),
            ("property", "#VD2275", ["#VD2275", "Edificio SOGNARE"], "ok"),  # any accepted value
            ("operation", None, ["compra", None], "ok"),
            ("operation", "compra", ["compra", None], "ok"),
            ("operation", "alquiler", ["compra", None], "wrong"),
        ],
    )
    def test_each_result(self, field: str, got: str | None, expected: object, result: str) -> None:
        assert grade_field(field, got, expected) == result


def test_a_proposal_is_read_in_the_cases_terms() -> None:
    proposal = {
        "client": {"name": "Pedro Giménez", "phone": "0991 234 567", "email": None},
        "existing_client": None,
        "lead": {"channel": None, "operation": "compra", "unit_id": None, "development_id": "dev-1"},
        "interaction": {"type_id": "t-1", "body": "x"},
        "missing": [],
    }
    expected = {
        "name": "Pedro Giménez", "phone": "0991234567", "email": None, "channel": None,
        "operation": "compra", "property": "AguaVista", "interaction": "mensaje", "existing": None,
    }  # fmt: skip
    result = grade(proposal, expected, codes={}, developments={"dev-1": "AguaVista"}, types={"t-1": "mensaje"})
    assert {f: v["result"] for f, v in result.items()} == dict.fromkeys(FIELDS, "ok")


def test_every_case_is_complete() -> None:
    cases = yaml.safe_load(CASES.read_text())["cases"]
    assert len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        assert case["source"] in ("pegado", "dictado") and case["text"].strip(), case["id"]
        assert set(case["expected"]) == set(FIELDS), case["id"]
