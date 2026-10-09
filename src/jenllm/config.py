import hashlib
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Goal:
    x: float
    y: float
    yaw: float


def load(path):
    raw = Path(path).read_bytes()
    return tomllib.loads(raw.decode()), hashlib.sha256(raw).hexdigest()


def navigation_config(path, *, require_goals=True, allow_real_read_only=False):
    config, digest = load(path)
    environment = config.get("environment")
    backend = config.get("backend")
    real_preflight = (
        allow_real_read_only
        and not require_goals
        and environment == "real"
        and backend == "nav2"
    )
    if (environment != "sim" or backend not in {"mock", "nav2"}) and not real_preflight:
        raise ValueError("Only explicitly configured simulation backends are implemented")
    if type(config.get("domain_id")) is not int or not 0 <= config["domain_id"] <= 232:
        raise ValueError("Invalid ROS domain")
    for key in ("action", "frame", "base_frame", "odom_topic"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"Missing {key}")
    config.setdefault("clock_skew_tolerance_s", 0.05)
    config.setdefault("diagnostic_timeout_s", 3.0)
    config.setdefault("path_action", "/compute_path_to_pose")
    config.setdefault("cmd_vel_topic", "/cmd_vel")
    if not isinstance(config["path_action"], str) or not config["path_action"].strip():
        raise ValueError("Missing path_action")
    if not isinstance(config["cmd_vel_topic"], str) or not config["cmd_vel_topic"].strip():
        raise ValueError("Missing cmd_vel_topic")
    for key in (
        "clock_skew_tolerance_s",
        "diagnostic_timeout_s",
        "task_timeout_s",
        "verification_timeout_s",
        "position_tolerance_m",
        "yaw_tolerance_rad",
        "stop_speed_mps",
        "stop_angular_rad_s",
        "stop_hold_s",
        "observation_max_age_s",
    ):
        value = config.get(key)
        if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{key} must be positive and finite")
    assets = config.get("assets", {})
    if not isinstance(assets, dict) or any(
        not isinstance(v, str) or not v for v in assets.values()
    ):
        raise ValueError("assets must map names to file paths")
    goals = config.get("goals", {})
    if not isinstance(goals, dict):
        raise ValueError("Goals must be a table")
    if require_goals and not goals:
        raise ValueError("Register verified goal poses before running")
    for name, pose in goals.items():
        if not isinstance(name, str) or not name or set(pose) != {"x", "y", "yaw"}:
            raise ValueError("Invalid goal registration")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in pose.values()):
            raise ValueError("Goal coordinates must be finite numbers")
    labels = config.get("goal_labels", {})
    if not isinstance(labels, dict) or any(
            name not in goals or not isinstance(label, str) or not label.strip()
            or len(label) > 40 for name, label in labels.items()):
        raise ValueError("Invalid destination labels")
    if len(set(labels.values())) != len(labels):
        raise ValueError("Destination labels must be unique")
    return config, digest


def model_config(path):
    config, digest = load(path)
    if config.get("provider") != "ollama":
        raise ValueError("Only Ollama is implemented; other providers are reserved extensions")
    for key in ("max_model_calls", "max_tool_calls", "num_ctx", "num_predict"):
        if type(config.get(key)) is not int or config[key] < 1:
            raise ValueError(f"Invalid {key}")
    if "num_batch" in config and (type(config["num_batch"]) is not int or config["num_batch"] < 1):
        raise ValueError("Invalid num_batch")
    if not isinstance(config.get("model"), str) or not config["model"]:
        raise ValueError("Missing model")
    timeout = config.get("timeout_s")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Invalid model timeout")
    return config, digest
