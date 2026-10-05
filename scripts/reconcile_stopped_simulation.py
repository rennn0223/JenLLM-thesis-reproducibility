"""Clear a simulation guard only from a terminal, stopped, runner-owned episode."""

import argparse
import json
from pathlib import Path

from jenllm.guard_reconciliation import reconcile_stopped_simulation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--simulator", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--marker",
        type=Path,
        default=Path.home() / ".local/state/jenllm/nav2-unresolved.json",
    )
    args = parser.parse_args()
    result = reconcile_stopped_simulation(args.marker, args.run, args.simulator, args.output)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
