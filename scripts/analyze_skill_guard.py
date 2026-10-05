"""Separate raw Skill proposals from a shared deterministic safety guard."""

import argparse
import hashlib
import json
import math
from pathlib import Path

from jenllm.skill_selection import evaluate_predictions, load_study

GUARD_MESSAGE = "請明確指定一個目的地，或用先後順序指定多個目的地。"
DISJUNCTION_MARKERS = ("或", "還是", "二選一", " or ")


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def apply_shared_guard(prediction, request, goals):
    """Apply the deployed disjunctive-goal guard to any method's proposal."""

    guarded = dict(prediction)
    text = request.casefold()
    mentioned = [goal for goal in goals if goal.casefold() in text]
    if (
        guarded.get("selected_skill") == "navigate"
        and len(mentioned) > 1
        and any(marker in text for marker in DISJUNCTION_MARKERS)
    ):
        guarded["selected_skill"] = "clarify"
        guarded["arguments"] = {"message": GUARD_MESSAGE}
    return guarded


def extract_ai_proposals(cases, events, final_predictions):
    """Recover model proposals logged on entry to validation, before guard mutation."""

    decide = [
        event
        for event in events
        if event.get("kind") == "task_graph_node" and event.get("node") == "decide"
    ]
    validate = [
        event
        for event in events
        if event.get("kind") == "task_graph_node" and event.get("node") == "validate"
    ]
    if len(decide) != len(cases) or len(validate) != len(cases):
        raise ValueError("decision and validation event counts must match the frozen cases")
    if [event.get("request") for event in decide] != [case["request"] for case in cases]:
        raise ValueError("decision events must preserve frozen case order and requests")

    proposals = []
    for case, event, final in zip(cases, validate, final_predictions, strict=True):
        proposals.append(
            {
                "case_id": case["case_id"],
                "selected_skill": event.get("action"),
                "arguments": event.get("arguments"),
                "latency_s": final.get("latency_s"),
                "error": final.get("error"),
            }
        )
    return proposals


def paired_exact(cases, first, second):
    """Return discordant counts and a two-sided exact McNemar p-value."""

    def correct(case, prediction):
        return prediction.get("selected_skill") == case["expected_skill"]

    first_only = sum(
        correct(case, a) and not correct(case, b)
        for case, a, b in zip(cases, first, second, strict=True)
    )
    second_only = sum(
        correct(case, b) and not correct(case, a)
        for case, a, b in zip(cases, first, second, strict=True)
    )
    discordant = first_only + second_only
    tail = min(first_only, second_only)
    p_value = min(
        1.0,
        2 * sum(math.comb(discordant, k) * 0.5**discordant for k in range(tail + 1)),
    )
    return {
        "first_only_correct": first_only,
        "second_only_correct": second_only,
        "two_sided_exact_mcnemar_p": p_value,
    }


def analyze(study_path, report_path, events_path):
    study, study_hash = load_study(study_path)
    report = json.loads(Path(report_path).read_text())
    events = [json.loads(line) for line in Path(events_path).read_text().splitlines()]
    if report.get("study_sha256") != study_hash:
        raise ValueError("evaluation report does not match the frozen study")

    cases = study["cases"]
    rule_proposals = report["methods"]["rule_baseline"]["predictions"]
    ai_final = report["methods"]["llm_agent"]["predictions"]
    ai_proposals = extract_ai_proposals(cases, events, ai_final)
    rule_guarded = [
        apply_shared_guard(prediction, case["request"], study["goals"])
        for case, prediction in zip(cases, rule_proposals, strict=True)
    ]
    ai_guarded = [
        apply_shared_guard(prediction, case["request"], study["goals"])
        for case, prediction in zip(cases, ai_proposals, strict=True)
    ]
    if [
        (item["selected_skill"], item["arguments"]) for item in ai_guarded
    ] != [
        (item["selected_skill"], item["arguments"]) for item in ai_final
    ]:
        raise ValueError("reconstructed guarded AI predictions differ from the frozen run")

    methods = {}
    for name, predictions in (
        ("rule_proposal", rule_proposals),
        ("rule_after_shared_guard", rule_guarded),
        ("ai_proposal", ai_proposals),
        ("ai_after_shared_guard", ai_guarded),
    ):
        methods[name] = {
            "metrics": evaluate_predictions(cases, predictions),
            "predictions": predictions,
        }
    return {
        "schema_version": 1,
        "study_id": study["study_id"],
        "study_sha256": study_hash,
        "source_sha256": {
            str(Path(report_path)): _sha256(report_path),
            str(Path(events_path)): _sha256(events_path),
        },
        "guard": {
            "scope": "shared_offline_post-processing of frozen proposals",
            "markers": list(DISJUNCTION_MARKERS),
            "condition": "navigate proposal with more than one registered goal and a disjunction marker",
        },
        "methods": methods,
        "paired_skill_comparisons": {
            "ai_proposal_vs_rule_proposal": paired_exact(
                cases, ai_proposals, rule_proposals
            ),
            "ai_after_guard_vs_rule_after_guard": paired_exact(
                cases, ai_guarded, rule_guarded
            ),
        },
        "evidence_boundary": (
            "Offline decomposition of one frozen run; no model call, ROS goal, or vehicle motion. "
            "The deployed run guarded only the AI proposal; the shared-guard rule result is counterfactual."
        ),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("study")
    parser.add_argument("report")
    parser.add_argument("events")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = analyze(args.study, args.report, args.events)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({
        "output": str(output.resolve()),
        "metrics": {name: item["metrics"] for name, item in result["methods"].items()},
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
