"""Read-only installation checks; never initializes ROS or sends a goal."""

import importlib
import os
import platform
from pathlib import Path

import httpx


def inspect_environment(config, model, *, transport=None):
    checks = []

    def add(name, ok, **detail):
        checks.append({"name": name, "ok": ok, **detail})

    add("python", (3, 12) == tuple(map(int, platform.python_version_tuple()[:2])),
        version=platform.python_version())
    if config["backend"] == "nav2":
        try:
            importlib.import_module("rclpy")
            add("rclpy_import", True)
        except (ImportError, OSError) as error:
            add("rclpy_import", False, error_type=type(error).__name__)
        add("ros_domain", os.environ.get("ROS_DOMAIN_ID") == str(config["domain_id"]),
            expected=config["domain_id"], actual=os.environ.get("ROS_DOMAIN_ID"))
        for name, path in config.get("assets", {}).items():
            add(f"asset:{name}", Path(path).is_file(), path=path)
        guard = Path.home() / ".local/state/jenllm/nav2-unresolved.json"
        add("unresolved_navigation", not guard.exists())
    try:
        with httpx.Client(base_url=model["base_url"], timeout=5, trust_env=False,
                          transport=transport) as client:
            response = client.get("/api/version")
            response.raise_for_status()
            add("ollama_service", True, version=response.json()["version"])
            response = client.get("/api/tags")
            response.raise_for_status()
            installed = next((item for item in response.json()["models"]
                              if item["name"] == model["model"]), None)
            add("model_installed", installed is not None, model=model["model"],
                digest=installed.get("digest") if installed else None)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        add("ollama_probe", False, error_type=type(error).__name__)
    return {"ready": all(item["ok"] for item in checks), "checks": checks,
            "scope": "installation_only; inference and live navigation not verified"}
