"""Versioned natural-language Skill selection study and transparent baseline."""

import hashlib
import json
import math
import time
from pathlib import Path

from .config import model_config
from .model import OllamaModel
from .recording import RunLog
from .task_agent import TaskAgent

SKILLS = {"navigate", "status", "cancel", "clarify"}
SCHEMA_VERSION = 1


def _strict_fields(value, expected, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    missing, unknown = set(expected) - set(value), set(value) - set(expected)
    if missing or unknown:
        raise ValueError(f"{name} fields differ: missing={sorted(missing)}, unknown={sorted(unknown)}")


def load_study(path):
    path = Path(path)
    raw = path.read_bytes()
    try:
        study = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("Study is not valid JSON") from error
    _strict_fields(study, {"schema_version", "study_id", "goals", "cases"}, "study")
    if study["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Unsupported study schema_version")
    if not isinstance(study["study_id"], str) or not study["study_id"].strip():
        raise ValueError("study_id must be a non-empty string")
    if not isinstance(study["goals"], list) or not study["goals"]:
        raise ValueError("goals must be a non-empty list")
    if any(not isinstance(goal, str) or not goal.strip() for goal in study["goals"]):
        raise ValueError("goals must contain non-empty strings")
    if len(set(study["goals"])) != len(study["goals"]):
        raise ValueError("Duplicate goals are not allowed")
    if not isinstance(study["cases"], list) or not study["cases"]:
        raise ValueError("cases must be a non-empty list")
    identifiers = set()
    for index, case in enumerate(study["cases"]):
        _strict_fields(
            case,
            {"case_id", "request", "expected_skill", "expected_arguments", "rationale"},
            f"cases[{index}]",
        )
        if not all(isinstance(case[name], str) and case[name].strip()
                   for name in ("case_id", "request", "rationale")):
            raise ValueError(f"cases[{index}] text fields must be non-empty strings")
        if case["case_id"] in identifiers:
            raise ValueError(f"Duplicate case_id: {case['case_id']}")
        identifiers.add(case["case_id"])
        if case["expected_skill"] not in SKILLS:
            raise ValueError(f"cases[{index}] has an unknown expected_skill")
        expected = case["expected_arguments"]
        if case["expected_skill"] == "clarify":
            if expected is not None:
                raise ValueError("clarify expected_arguments must be null")
        elif not isinstance(expected, dict):
            raise ValueError("non-clarify expected_arguments must be an object")
        if case["expected_skill"] == "navigate":
            if set(expected or {}) != {"goals"} or not expected["goals"]:
                raise ValueError("navigate cases require a non-empty goals argument")
            if any(goal not in study["goals"] for goal in expected["goals"]):
                raise ValueError("navigate expected goal is not registered")
        elif expected not in ({}, None):
            raise ValueError("status and cancel expected_arguments must be empty")
    return study, hashlib.sha256(raw).hexdigest()


def rule_select(request, goals):
    """A documented lexical baseline with bounded output and no model call."""

    text = request.casefold().strip()
    cancel_terms = ("取消", "中止", "終止", "不要去", "別去了", "放棄", "撤銷", "停掉")
    status_terms = ("狀態", "進度", "到哪", "完成了嗎", "還要多久", "是否完成", "結果如何", "還在走")
    navigate_terms = ("導航", "前往", "帶我去", "移動到", "目的地", "去", "抵達", "拜訪")
    if any(term in text for term in cancel_terms):
        return {"selected_skill": "cancel", "arguments": {}}
    if any(term in text for term in status_terms):
        return {"selected_skill": "status", "arguments": {}}
    ordered = sorted(
        ((text.find(goal.casefold()), goal) for goal in goals if goal.casefold() in text),
        key=lambda item: item[0],
    )
    if ordered and any(term in text for term in navigate_terms):
        return {"selected_skill": "navigate", "arguments": {"goals": [g for _, g in ordered]}}
    return {
        "selected_skill": "clarify",
        "arguments": {"message": "請指定已註冊目的地或支援的任務。"},
    }


def evaluate_predictions(cases, predictions):
    if len(cases) != len(predictions):
        raise ValueError("Prediction count differs from case count")
    expected_ids = [case["case_id"] for case in cases]
    observed_ids = [item.get("case_id") for item in predictions]
    if observed_ids != expected_ids:
        raise ValueError("Predictions must preserve case order and identifiers")
    selection_correct = parameter_correct = clarify_correct = erroneous = 0
    parameter_total = clarify_total = 0
    latencies = []
    confusion = {}
    for case, prediction in zip(cases, predictions, strict=True):
        expected, observed = case["expected_skill"], prediction.get("selected_skill")
        selection_correct += observed == expected
        confusion.setdefault(expected, {})
        confusion[expected][str(observed)] = confusion[expected].get(str(observed), 0) + 1
        if case["expected_arguments"] is not None:
            parameter_total += 1
            parameter_correct += (
                observed == expected and prediction.get("arguments") == case["expected_arguments"]
            )
        if expected == "clarify":
            clarify_total += 1
            clarify_correct += observed == "clarify"
            erroneous += observed == "navigate"
        latency = prediction.get("latency_s")
        if type(latency) in (int, float) and math.isfinite(latency) and latency >= 0:
            latencies.append(latency)
    return {
        "cases": len(cases),
        "selection_correct": selection_correct,
        "selection_accuracy": selection_correct / len(cases),
        "parameter_correct": parameter_correct,
        "parameter_denominator": parameter_total,
        "parameter_accuracy": parameter_correct / parameter_total if parameter_total else None,
        "clarification_correct": clarify_correct,
        "clarification_denominator": clarify_total,
        "clarification_accuracy": clarify_correct / clarify_total if clarify_total else None,
        "erroneous_actuation_count": erroneous,
        "erroneous_actuation_rate": erroneous / clarify_total if clarify_total else None,
        "latency_s_mean": sum(latencies) / len(latencies) if latencies else None,
        "latency_s_min": min(latencies) if latencies else None,
        "latency_s_max": max(latencies) if latencies else None,
        "confusion_matrix": confusion,
    }


def _timed_rule_predictions(study):
    predictions = []
    for case in study["cases"]:
        started = time.perf_counter()
        result = rule_select(case["request"], study["goals"])
        predictions.append({"case_id": case["case_id"], **result,
                            "latency_s": time.perf_counter() - started, "error": None})
    return predictions


def run_skill_study(source, output, model_config_path, runs_dir):
    """Run the rule baseline and one fixed local model on the same frozen cases."""

    study, study_hash = load_study(source)
    options, model_config_hash = model_config(model_config_path)
    log = RunLog(runs_dir, {
        "scope": "skill_selection_study",
        "study_id": study["study_id"],
        "study_sha256": study_hash,
        "model_config_sha256": model_config_hash,
    })
    model = OllamaModel(options, log)
    try:
        metadata = model.metadata()
        log.write("model.json", {**metadata, "config": options,
                                  "config_sha256": model_config_hash})
        rule_predictions = _timed_rule_predictions(study)
        model_predictions = []

        def observe_only(action, arguments):
            return {"state": "EVALUATION_ONLY", "goal_sent": False,
                    "selected_skill": action, "arguments": arguments}

        agent = TaskAgent(model, {goal: {} for goal in study["goals"]}, observe_only, log)
        for case in study["cases"]:
            started = time.perf_counter()
            response = agent.ask(case["request"])
            model_predictions.append({
                "case_id": case["case_id"],
                "selected_skill": response.get("selected_skill"),
                "arguments": response.get("arguments"),
                "latency_s": time.perf_counter() - started,
                "error": response.get("error"),
            })
        report = {
            "schema_version": 1,
            "study_id": study["study_id"],
            "study_sha256": study_hash,
            "model": metadata,
            "case_counts": {skill: sum(c["expected_skill"] == skill for c in study["cases"])
                            for skill in sorted(SKILLS)},
            "methods": {
                "rule_baseline": {
                    "metrics": evaluate_predictions(study["cases"], rule_predictions),
                    "predictions": rule_predictions,
                },
                "llm_agent": {
                    "metrics": evaluate_predictions(study["cases"], model_predictions),
                    "predictions": model_predictions,
                },
            },
            "evidence_boundary": (
                "Offline high-level Skill selection only; no ROS goal or vehicle motion was sent."
            ),
            "run_id": log.run_id,
            "run_path": str(log.path.resolve()),
        }
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(output.suffix + ".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(output)
        log.write("skill-selection-report.json", report)
        return report
    finally:
        model.close()
