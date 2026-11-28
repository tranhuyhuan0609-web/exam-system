"""Pure parts of `scripts/fill_thin_skills.py` (the AI top-up of thin "dạng")."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "fill_thin_skills", Path(__file__).resolve().parents[1] / "scripts" / "fill_thin_skills.py"
)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _mod  # dataclasses resolve their module by name
_spec.loader.exec_module(_mod)
_answer_text, stable_code_for = _mod._answer_text, _mod.stable_code_for


def test_the_source_key_is_given_to_the_writer_in_its_own_shape():
    assert _answer_text("SINGLE_CHOICE", {"correct_option": "C"}) == "C"
    assert _answer_text("CLUSTER_TRUE_FALSE", {"statements": {"b": False, "a": True}}) == '{"a": true, "b": false}'
    assert _answer_text("SHORT_NUMERIC", {"value": 0.88}) == "0.88"
    assert _answer_text("SHORT_NUMERIC", None) is None


def test_an_ai_question_has_a_stable_code_of_its_skill_and_content():
    code = stable_code_for("toan-10.c7.b19.d2", "Góc giữa hai đường thẳng")
    assert code.startswith("SIM-AI-TOAN-10-C7-B19-D2-") and len(code.rsplit("-", 1)[1]) == 10
    assert code == stable_code_for("toan-10.c7.b19.d2", "Góc giữa hai đường thẳng")  # idempotent re-runs
    assert code != stable_code_for("toan-10.c7.b19.d2", "Một đề khác")
