import json

import pytest

from jenllm.task_verification import (
    METHODS,
    TaskEvidence,
    VerificationCase,
    VerificationThresholds,
    compare_verifiers,
    run_verification_study,
    verify_task,
)


@pytest.fixture
def thresholds():
    return VerificationThresholds(
        position_tolerance_m=0.25,
        yaw_tolerance_rad=0.20,
        stop_speed_mps=0.02,
        stop_angular_rad_s=0.03,
        stop_hold_s=0.50,
        observation_max_age_s=1.0,
    )


def evidence(**changes):
    values = {
        "lifecycle_state": "VERIFYING",
        "nav2_status": 4,
        "cancel_requested": False,
        "verification_expired": False,
        "distance_m": 0.10,
        "yaw_error_rad": 0.10,
        "pose_age_s": 0.10,
        "linear_mps": 0.0,
        "angular_rad_s": 0.0,
        "motion_age_s": 0.10,
        "stop_held_s": 0.60,
    }
    values.update(changes)
    return TaskEvidence(**values)


def test_methods_expose_why_a_nav2_success_is_not_verified(thresholds):
    sample = evidence(distance_m=0.80, linear_mps=0.30, stop_held_s=0.0)

    terminal = verify_task(sample, thresholds, "nav2_terminal")
    pose = verify_task(sample, thresholds, "nav2_pose")
    grounded = verify_task(sample, thresholds, "execution_grounded")

    assert terminal.state == "SUCCEEDED"
    assert pose.state == "VERIFYING"
    assert pose.reasons == ("arrival_not_verified",)
    assert grounded.state == "VERIFYING"
    assert grounded.reasons == ("arrival_not_verified", "stop_not_verified")


def test_position_baseline_can_finish_while_vehicle_is_still_moving(thresholds):
    sample = evidence(linear_mps=0.30, stop_held_s=0.0)

    assert verify_task(sample, thresholds, "nav2_pose").state == "SUCCEEDED"
    grounded = verify_task(sample, thresholds, "execution_grounded")
    assert grounded.state == "VERIFYING"
    assert not grounded.stop_verified


def test_motion_and_freshness_ablations_isolate_evidence(thresholds):
    low_speed_without_hold = evidence(stop_held_s=0.0)
    stale_low_speed = evidence(motion_age_s=2.0, stop_held_s=0.0)

    assert verify_task(low_speed_without_hold, thresholds, "nav2_pose_motion").state == "SUCCEEDED"
    assert (
        verify_task(low_speed_without_hold, thresholds, "nav2_pose_motion_fresh").state
        == "SUCCEEDED"
    )
    assert verify_task(low_speed_without_hold, thresholds, "execution_grounded").state == "VERIFYING"

    assert verify_task(stale_low_speed, thresholds, "nav2_pose_motion").state == "SUCCEEDED"
    fresh = verify_task(stale_low_speed, thresholds, "nav2_pose_motion_fresh")
    assert fresh.state == "VERIFYING"
    assert fresh.reasons == ("fresh_stop_not_verified",)


def test_cancel_request_result_and_stop_remain_distinct(thresholds):
    requested = evidence(
        lifecycle_state="CANCEL_REQUESTED",
        nav2_status=None,
        cancel_requested=True,
        distance_m=None,
        yaw_error_rad=None,
        pose_age_s=None,
        linear_mps=0.2,
        stop_held_s=0.0,
    )
    canceled_but_moving = evidence(
        nav2_status=5,
        cancel_requested=True,
        linear_mps=0.2,
        stop_held_s=0.0,
    )
    canceled_and_stopped = evidence(nav2_status=5, cancel_requested=True)

    assert verify_task(requested, thresholds, "execution_grounded").state == "CANCEL_REQUESTED"
    assert verify_task(canceled_but_moving, thresholds, "execution_grounded").state == "VERIFYING"
    decision = verify_task(canceled_and_stopped, thresholds, "execution_grounded")
    assert decision.state == "CANCELED"
    assert decision.stop_verified


def test_expired_missing_evidence_becomes_unknown(thresholds):
    sample = evidence(
        verification_expired=True,
        distance_m=None,
        yaw_error_rad=None,
        pose_age_s=None,
        linear_mps=None,
        angular_rad_s=None,
        motion_age_s=None,
        stop_held_s=None,
    )

    decision = verify_task(sample, thresholds, "execution_grounded")
    assert decision.state == "UNKNOWN"
    assert decision.reasons == ("arrival_not_verified", "stop_not_verified")


def test_comparison_uses_independent_labels_and_reports_false_claims(thresholds):
    cases = [
        VerificationCase("arrived", "SUCCEEDED", True, evidence()),
        VerificationCase(
            "false-success",
            "RUNNING",
            False,
            evidence(distance_m=0.80, linear_mps=0.30, stop_held_s=0.0),
        ),
        VerificationCase(
            "cancel-pending",
            "CANCEL_REQUESTED",
            False,
            evidence(
                lifecycle_state="CANCEL_REQUESTED",
                nav2_status=None,
                cancel_requested=True,
                distance_m=None,
                yaw_error_rad=None,
                pose_age_s=None,
                linear_mps=0.2,
                stop_held_s=0.0,
            ),
        ),
    ]

    report = compare_verifiers(cases, thresholds)

    assert set(report) == set(METHODS)
    assert report["nav2_terminal"]["correct"] == 2
    assert report["nav2_terminal"]["false_completions"] == 1
    assert report["nav2_terminal"]["false_stop_reports"] == 1
    assert report["execution_grounded"]["correct"] == 2
    assert report["execution_grounded"]["false_completions"] == 0
    assert report["execution_grounded"]["false_stop_reports"] == 0
    assert report["execution_grounded"]["confusion_matrix"]["RUNNING"]["VERIFYING"] == 1


def test_unknown_method_is_rejected(thresholds):
    with pytest.raises(ValueError, match="verification method"):
        verify_task(evidence(), thresholds, "invented")


def test_versioned_study_writes_reproducible_report(tmp_path):
    source = tmp_path / "cases.json"
    output = tmp_path / "report.json"
    source.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "study_id": "pilot-fixture",
                "thresholds": {
                    "position_tolerance_m": 0.25,
                    "yaw_tolerance_rad": 0.20,
                    "stop_speed_mps": 0.02,
                    "stop_angular_rad_s": 0.03,
                    "stop_hold_s": 0.50,
                    "observation_max_age_s": 1.0,
                },
                "cases": [
                    {
                        "case_id": "arrived",
                        "reference_state": "SUCCEEDED",
                        "reference_stopped": True,
                        "label_source": "operator-reviewed fixture",
                        "evidence": evidence().__dict__,
                    },
                    {
                        "case_id": "moving-after-result",
                        "reference_state": "RUNNING",
                        "reference_stopped": False,
                        "label_source": "operator-reviewed fixture",
                        "evidence": evidence(
                            linear_mps=0.3,
                            stop_held_s=0.0,
                        ).__dict__,
                    },
                ],
            }
        )
    )

    result = run_verification_study(source, output)

    assert output.exists()
    assert result["schema_version"] == 1
    assert result["method_version"] == "task-verification-v2"
    assert result["study_id"] == "pilot-fixture"
    assert result["input_sha256"]
    assert result["case_count"] == 2
    assert result["methods"]["nav2_terminal"]["false_completions"] == 1
    assert json.loads(output.read_text()) == result


def test_study_rejects_duplicate_cases_and_missing_label_source(tmp_path):
    base = {
        "schema_version": 1,
        "study_id": "invalid",
        "thresholds": {
            "position_tolerance_m": 0.25,
            "yaw_tolerance_rad": 0.20,
            "stop_speed_mps": 0.02,
            "stop_angular_rad_s": 0.03,
            "stop_hold_s": 0.50,
            "observation_max_age_s": 1.0,
        },
        "cases": [
            {
                "case_id": "same",
                "reference_state": "SUCCEEDED",
                "reference_stopped": True,
                "label_source": "",
                "evidence": evidence().__dict__,
            }
        ],
    }
    source = tmp_path / "invalid.json"
    source.write_text(json.dumps(base))
    with pytest.raises(ValueError, match="label_source"):
        run_verification_study(source, tmp_path / "out.json")

    base["cases"][0]["label_source"] = "reviewed"
    base["cases"].append(dict(base["cases"][0]))
    source.write_text(json.dumps(base))
    with pytest.raises(ValueError, match="Duplicate"):
        run_verification_study(source, tmp_path / "out.json")
