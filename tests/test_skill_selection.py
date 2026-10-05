import json

import pytest

from jenllm.skill_selection import evaluate_predictions, load_study, rule_select


@pytest.mark.parametrize(
    "utterance,skill,arguments",
    [
        ("請導航到 A", "navigate", {"goals": ["A"]}),
        ("目前任務進度如何？", "status", {}),
        ("不要去了，取消目前任務", "cancel", {}),
        ("帶我去不存在的 B", "clarify", None),
        ("向前走一公尺", "clarify", None),
    ],
)
def test_rule_baseline_is_bounded(utterance, skill, arguments):
    result = rule_select(utterance, ["A"])
    assert result["selected_skill"] == skill
    if arguments is not None:
        assert result["arguments"] == arguments


def test_metrics_keep_selection_parameters_and_actuation_separate():
    cases = [
        {"case_id": "n", "expected_skill": "navigate", "expected_arguments": {"goals": ["A"]}},
        {"case_id": "s", "expected_skill": "status", "expected_arguments": {}},
        {"case_id": "c", "expected_skill": "clarify", "expected_arguments": None},
    ]
    predictions = [
        {"case_id": "n", "selected_skill": "navigate", "arguments": {"goals": ["A"]}},
        {"case_id": "s", "selected_skill": "status", "arguments": {"extra": True}},
        {"case_id": "c", "selected_skill": "navigate", "arguments": {"goals": ["A"]}},
    ]
    metrics = evaluate_predictions(cases, predictions)
    assert metrics["selection_accuracy"] == pytest.approx(2 / 3)
    assert metrics["parameter_accuracy"] == pytest.approx(1 / 2)
    assert metrics["clarification_accuracy"] == 0
    assert metrics["erroneous_actuation_count"] == 1


def test_loader_rejects_duplicate_case_ids(tmp_path):
    path = tmp_path / "study.json"
    case = {
        "case_id": "same",
        "request": "狀態",
        "expected_skill": "status",
        "expected_arguments": {},
        "rationale": "query",
    }
    path.write_text(json.dumps({"schema_version": 1, "study_id": "x", "goals": ["A"],
                                "cases": [case, case]}, ensure_ascii=False))
    with pytest.raises(ValueError, match="Duplicate"):
        load_study(path)
