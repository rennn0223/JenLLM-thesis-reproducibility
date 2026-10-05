"""Pure task-state verification for live execution and offline comparison."""

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

METHODS = (
    "nav2_terminal",
    "nav2_pose",
    "nav2_pose_motion",
    "nav2_pose_motion_fresh",
    "execution_grounded",
)
METHOD_VERSION = "task-verification-v2"
TERMINAL_STATES = {"SUCCEEDED", "CANCELED", "FAILED"}
NAV2_TERMINALS = {4: "SUCCEEDED", 5: "CANCELED", 6: "FAILED"}
REFERENCE_STATES = {
    "PENDING",
    "ACCEPTED",
    "RUNNING",
    "CANCEL_REQUESTED",
    "VERIFYING",
    "SUCCEEDED",
    "CANCELED",
    "FAILED",
    "REJECTED",
    "UNKNOWN",
}


@dataclass(frozen=True)
class VerificationThresholds:
    position_tolerance_m: float
    yaw_tolerance_rad: float
    stop_speed_mps: float
    stop_angular_rad_s: float
    stop_hold_s: float
    observation_max_age_s: float


@dataclass(frozen=True)
class TaskEvidence:
    """One frozen observation; missing measurements stay explicit as None."""

    lifecycle_state: str
    nav2_status: int | None
    cancel_requested: bool
    verification_expired: bool
    distance_m: float | None
    yaw_error_rad: float | None
    pose_age_s: float | None
    linear_mps: float | None
    angular_rad_s: float | None
    motion_age_s: float | None
    stop_held_s: float | None


@dataclass(frozen=True)
class VerificationDecision:
    method: str
    state: str
    arrival_verified: bool
    stop_verified: bool
    reasons: tuple[str, ...]

    def to_dict(self):
        return {
            **asdict(self),
            "method_version": METHOD_VERSION,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class VerificationCase:
    """Independently labeled case used only by the offline evaluator."""

    case_id: str
    reference_state: str
    reference_stopped: bool
    evidence: TaskEvidence
    label_source: str | None = None


def _within(value, limit):
    return (
        type(value) in (int, float)
        and type(limit) in (int, float)
        and math.isfinite(value)
        and math.isfinite(limit)
        and 0 <= value <= limit
    )


def _at_least(value, limit):
    return (
        type(value) in (int, float)
        and type(limit) in (int, float)
        and math.isfinite(value)
        and math.isfinite(limit)
        and value >= limit >= 0
    )


def verify_task(evidence, thresholds, method):
    """Classify one task observation without ROS, clocks, files, or model calls."""

    if method not in METHODS:
        raise ValueError(f"Unknown verification method: {method}")
    arrival_verified = (
        _within(evidence.distance_m, thresholds.position_tolerance_m)
        and _within(evidence.yaw_error_rad, thresholds.yaw_tolerance_rad)
        and _within(evidence.pose_age_s, thresholds.observation_max_age_s)
    )
    stop_verified = (
        _within(evidence.linear_mps, thresholds.stop_speed_mps)
        and _within(evidence.angular_rad_s, thresholds.stop_angular_rad_s)
        and _within(evidence.motion_age_s, thresholds.observation_max_age_s)
        and _at_least(evidence.stop_held_s, thresholds.stop_hold_s)
    )
    instantaneous_stop = _within(
        evidence.linear_mps, thresholds.stop_speed_mps
    ) and _within(evidence.angular_rad_s, thresholds.stop_angular_rad_s)
    fresh_instantaneous_stop = instantaneous_stop and _within(
        evidence.motion_age_s, thresholds.observation_max_age_s
    )

    if evidence.nav2_status is None:
        state = "CANCEL_REQUESTED" if evidence.cancel_requested else evidence.lifecycle_state
        return VerificationDecision(method, state, arrival_verified, stop_verified, ())
    terminal = NAV2_TERMINALS.get(evidence.nav2_status)
    if terminal is None:
        return VerificationDecision(
            method,
            "UNKNOWN",
            arrival_verified,
            stop_verified,
            ("unsupported_nav2_status",),
        )
    if method == "nav2_terminal":
        return VerificationDecision(method, terminal, arrival_verified, stop_verified, ())

    reasons = []
    if terminal == "SUCCEEDED" and not arrival_verified:
        reasons.append("arrival_not_verified")
    stop_required = {
        "nav2_pose_motion": instantaneous_stop,
        "nav2_pose_motion_fresh": fresh_instantaneous_stop,
        "execution_grounded": stop_verified,
    }.get(method, True)
    if not stop_required:
        reasons.append(
            {
                "nav2_pose_motion": "instantaneous_stop_not_verified",
                "nav2_pose_motion_fresh": "fresh_stop_not_verified",
                "execution_grounded": "stop_not_verified",
            }[method]
        )
    state = "UNKNOWN" if reasons and evidence.verification_expired else terminal
    if reasons and not evidence.verification_expired:
        state = "VERIFYING"
    return VerificationDecision(method, state, arrival_verified, stop_verified, tuple(reasons))


def compare_verifiers(cases, thresholds):
    """Evaluate every method on identical evidence and independent labels."""

    cases = list(cases)
    if not cases:
        raise ValueError("At least one verification case is required")
    report = {}
    non_success_cases = sum(case.reference_state != "SUCCEEDED" for case in cases)
    moving_cases = sum(not case.reference_stopped for case in cases)
    for method in METHODS:
        correct = false_completions = false_stop_reports = 0
        confusion = {}
        decisions = []
        for case in cases:
            decision = verify_task(case.evidence, thresholds, method)
            correct += decision.state == case.reference_state
            false_completions += (
                decision.state == "SUCCEEDED" and case.reference_state != "SUCCEEDED"
            )
            false_stop_reports += (
                decision.state in TERMINAL_STATES and not case.reference_stopped
            )
            confusion.setdefault(case.reference_state, {})
            confusion[case.reference_state][decision.state] = (
                confusion[case.reference_state].get(decision.state, 0) + 1
            )
            decisions.append(
                {
                    "case_id": case.case_id,
                    "reference_state": case.reference_state,
                    "reference_stopped": case.reference_stopped,
                    "label_source": case.label_source,
                    **decision.to_dict(),
                }
            )
        report[method] = {
            "cases": len(cases),
            "correct": correct,
            "accuracy": correct / len(cases),
            "false_completions": false_completions,
            "false_completion_denominator": non_success_cases,
            "false_completion_rate": (
                false_completions / non_success_cases if non_success_cases else None
            ),
            "false_stop_reports": false_stop_reports,
            "false_stop_denominator": moving_cases,
            "false_stop_report_rate": false_stop_reports / moving_cases if moving_cases else None,
            "confusion_matrix": confusion,
            "decisions": decisions,
        }
    return report


def _strict_fields(value, expected, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    unknown = set(value) - set(expected)
    missing = set(expected) - set(value)
    if unknown or missing:
        raise ValueError(f"{name} fields differ: missing={sorted(missing)}, unknown={sorted(unknown)}")


def _load_thresholds(value):
    fields = VerificationThresholds.__dataclass_fields__
    _strict_fields(value, fields, "thresholds")
    if any(
        type(item) not in (int, float) or not math.isfinite(item) or item < 0
        for item in value.values()
    ):
        raise ValueError("thresholds must contain finite non-negative numbers")
    return VerificationThresholds(**value)


def _load_evidence(value, index):
    fields = TaskEvidence.__dataclass_fields__
    _strict_fields(value, fields, f"cases[{index}].evidence")
    if type(value["cancel_requested"]) is not bool or type(value["verification_expired"]) is not bool:
        raise ValueError(f"cases[{index}] evidence flags must be booleans")
    if not isinstance(value["lifecycle_state"], str):
        raise ValueError(f"cases[{index}] lifecycle_state must be a string")
    if value["nav2_status"] is not None and type(value["nav2_status"]) is not int:
        raise ValueError(f"cases[{index}] nav2_status must be an integer or null")
    numeric = set(fields) - {
        "lifecycle_state",
        "nav2_status",
        "cancel_requested",
        "verification_expired",
    }
    if any(
        value[name] is not None
        and (type(value[name]) not in (int, float) or not math.isfinite(value[name]))
        for name in numeric
    ):
        raise ValueError(f"cases[{index}] evidence contains a non-finite measurement")
    return TaskEvidence(**value)


def run_verification_study(source, output):
    """Validate a versioned case file, compare methods, and atomically write JSON."""

    source, output = Path(source), Path(output)
    raw = source.read_bytes()
    try:
        study = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("Study is not valid JSON") from error
    _strict_fields(study, {"schema_version", "study_id", "thresholds", "cases"}, "study")
    if study["schema_version"] != 1:
        raise ValueError("Unsupported study schema_version")
    if not isinstance(study["study_id"], str) or not study["study_id"].strip():
        raise ValueError("study_id must be a non-empty string")
    if not isinstance(study["cases"], list) or not study["cases"]:
        raise ValueError("cases must be a non-empty list")
    thresholds = _load_thresholds(study["thresholds"])
    cases, identifiers = [], set()
    for index, item in enumerate(study["cases"]):
        _strict_fields(
            item,
            {"case_id", "reference_state", "reference_stopped", "label_source", "evidence"},
            f"cases[{index}]",
        )
        case_id = item["case_id"]
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"cases[{index}].case_id must be a non-empty string")
        if case_id in identifiers:
            raise ValueError(f"Duplicate case_id: {case_id}")
        identifiers.add(case_id)
        if item["reference_state"] not in REFERENCE_STATES:
            raise ValueError(f"cases[{index}] has an invalid reference_state")
        if type(item["reference_stopped"]) is not bool:
            raise ValueError(f"cases[{index}].reference_stopped must be a boolean")
        if not isinstance(item["label_source"], str) or not item["label_source"].strip():
            raise ValueError(f"cases[{index}].label_source must be recorded")
        cases.append(
            VerificationCase(
                case_id,
                item["reference_state"],
                item["reference_stopped"],
                _load_evidence(item["evidence"], index),
                item["label_source"],
            )
        )
    result = {
        "schema_version": 1,
        "method_version": METHOD_VERSION,
        "study_id": study["study_id"],
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "case_count": len(cases),
        "thresholds": asdict(thresholds),
        "methods": compare_verifiers(cases, thresholds),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    temporary.replace(output)
    return result
