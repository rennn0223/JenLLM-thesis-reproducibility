from copy import deepcopy
from pathlib import Path

import pytest

from jenllm.config import navigation_config
from jenllm.preflight import assess, motion_path_ready


def fixture():
    config, _ = navigation_config(
        Path(__file__).parents[1] / "configs/carter.template.toml", require_goals=False
    )
    observation = {
        "clock": {"first": 10, "last": 11, "samples": 10, "receipt_age_s": 0.01},
        "odom": {"stamp": 10.9, "samples": 10, "receipt_age_s": 0.01, "child_frame": "base_link"},
        "transform": {"stamp": 10.9, "receipt_age_s": 0.01},
        "actions": {"/navigate_to_pose": ["nav2_msgs/action/NavigateToPose"]},
    }
    return config, observation


def test_empty_template_can_be_inspected_but_cannot_navigate():
    config, observation = fixture()
    assert assess(config, observation)["transport_ready"]
    assert assess(config, observation)["registered_goals"] == []
    with pytest.raises(ValueError, match="Register"):
        navigation_config(Path(__file__).parents[1] / "configs/carter.template.toml")


def test_real_profile_is_only_accepted_for_read_only_preflight(tmp_path):
    source = (Path(__file__).parents[1] / "configs/carter.template.toml").read_text()
    path = tmp_path / "real.toml"
    path.write_text(source.replace('environment = "sim"', 'environment = "real"'))
    with pytest.raises(ValueError, match="simulation"):
        navigation_config(path, require_goals=False)
    config, _ = navigation_config(path, require_goals=False, allow_real_read_only=True)
    assert config["environment"] == "real"
    assert config["backend"] == "nav2"

    mock_path = tmp_path / "real-mock.toml"
    mock_path.write_text(path.read_text().replace('backend = "nav2"', 'backend = "mock"'))
    with pytest.raises(ValueError, match="simulation"):
        navigation_config(mock_path, require_goals=False, allow_real_read_only=True)


def test_real_preflight_uses_system_time_and_requires_physical_checks():
    config, observation = fixture()
    config["environment"] = "real"
    observation["clock"]["receipt_age_s"] = 10
    report = assess(config, observation)
    assert report["transport_ready"]
    assert report["clock_source"] == "system"
    assert report["goal_sent"] is False
    assert "physical_emergency_stop" in report["operator_checks_required"]


@pytest.mark.parametrize(
    "section,updates",
    [
        ("clock", {"last": 10}),
        ("clock", {"receipt_age_s": 4}),
        ("odom", {"stamp": 8}),
        ("odom", {"stamp": 12}),
        ("odom", {"child_frame": "other_robot"}),
        ("odom", {"receipt_age_s": 4}),
        ("transform", {"stamp": float("nan")}),
        ("actions", {"/navigate_to_pose": ["wrong/type"]}),
    ],
)
def test_stale_or_wrong_observations_are_not_ready(section, updates):
    config, observation = fixture()
    changed = deepcopy(observation)
    changed[section].update(updates)
    assert not assess(config, changed)["transport_ready"]


def test_discovery_without_sensor_data_is_not_ready():
    config, observation = fixture()
    observation["clock"] = {}
    observation["odom"] = {}
    observation["transform"] = {}
    assert not assess(config, observation)["transport_ready"]


def test_docking_publisher_requires_confirmed_inactive_lifecycle():
    observation = {
        "motion_publishers": [
            {"name": "collision_monitor", "namespace": "/", "type": "geometry_msgs/msg/Twist"},
            {"name": "docking_server", "namespace": "/", "type": "geometry_msgs/msg/Twist"},
        ],
        "lifecycle_states": {"collision_monitor": "active", "docking_server": "active"},
    }
    assert not motion_path_ready(observation)
    observation["lifecycle_states"]["docking_server"] = "inactive"
    assert motion_path_ready(observation)
    observation["motion_publishers"].append(observation["motion_publishers"][0])
    assert not motion_path_ready(observation)
