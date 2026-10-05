"""Inspect or cancel the single mission belonging to a minimal demo directory."""

import argparse
import json
from pathlib import Path

from jenllm.mission import read_status, request_cancel


def inspect_demo(directory, *, cancel=False):
    directory = Path(directory).resolve()
    if not (directory / "plan.json").is_file():
        raise ValueError("Not a prepared demo directory")
    runs = sorted((directory / "batch/runs").glob("*/mission-state.json"))
    if len(runs) > 1:
        raise ValueError("Expected one mission; refusing ambiguous selection")
    if not runs:
        if cancel:
            raise ValueError("Mission not created yet; use Ctrl-C in the launch terminal")
        return {"state": "NO_MISSION_SNAPSHOT", "note": "Check launch terminal; not proof of liveness"}
    run = runs[0].parent
    status = read_status(run)
    if cancel:
        return request_cancel(run)
    return {"run": str(run), **status}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "cancel"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect_demo(args.directory, cancel=args.action == "cancel"),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
