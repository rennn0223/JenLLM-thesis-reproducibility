"""Freeze the local physical-obstacle pilot; no simulation or navigation is started."""

import argparse
import hashlib
import json
import random
from pathlib import Path

from jenllm.config import model_config, navigation_config
from jenllm.model import OllamaModel
from jenllm.recording import RunLog

ROOT = Path(__file__).resolve().parents[1]


def main():
    from ament_index_python.packages import get_package_prefix

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--config", default="configs/pilot.toml")
    parser.add_argument("--seed", type=int, default=20261001)
    parser.add_argument("--blocks", type=int, default=3)
    parser.add_argument("--mission", default="missions/pilot.json")
    parser.add_argument("--baseline-commit", default="2847b31")
    args = parser.parse_args()
    if not 1 <= args.blocks <= 10:
        parser.error("blocks must be 1..10")
    output = Path(args.output)
    if output.exists():
        raise FileExistsError("Never overwrite a frozen plan")
    config, _ = navigation_config(args.config)
    model_options, _ = model_config("configs/model.toml")
    log = RunLog(output.parent / "planning", {"scope": "freeze_model_metadata_only"})
    model = OllamaModel(model_options, log)
    try:
        metadata = model.metadata()
    finally:
        model.close()
    log.write("model.json", metadata)
    mission = Path(args.mission).resolve()
    laser_prefix = Path(get_package_prefix("laser_filters"))
    files = [
        *ROOT.joinpath("src").rglob("*.py"),
        *ROOT.joinpath("scripts").glob("*.py"),
        *ROOT.joinpath("scripts").glob("*.sh"),
        laser_prefix / "lib/laser_filters/scan_to_scan_filter_chain",
        laser_prefix / "lib/liblaser_scan_filters.so",
        laser_prefix / "lib/liblaser_filter_chains.so",
        laser_prefix / "share/laser_filters/laser_filters_plugins.xml",
        laser_prefix / "share/laser_filters/package.xml",
        ROOT / "uv.lock",
        Path(args.config).resolve(),
        ROOT / "configs/model.toml",
        mission,
        *ROOT.joinpath("experiments/pilot").glob("*.json"),
        *[Path(x) for x in config["assets"].values()],
    ]
    freeze = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    rng = random.Random(args.seed)
    jobs = []
    for block in range(args.blocks):
        pairs = [
            (case, policy)
            for case in ("nominal", "temporary", "persistent")
            for policy in ("rules", "selective")
        ]
        rng.shuffle(pairs)
        for case, policy in pairs:
            scenario = ROOT / "experiments/pilot" / f"{case}.json"
            jobs.append(
                {
                    "block": block,
                    "policy": policy,
                    "case": case,
                    "mission": str(mission),
                    "mission_sha256": freeze[str(mission)],
                    "scenario": str(scenario),
                    "scenario_sha256": freeze[str(scenario)],
                    "reset_required": True,
                }
            )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {
                "baseline_commit": args.baseline_commit,
                "seed": args.seed,
                "model_digest": metadata["digest"],
                "freeze": freeze,
                "jobs": jobs,
            },
            indent=2,
        )
        + "\n"
    )
    print(f"Frozen {len(jobs)} jobs: {output}")


if __name__ == "__main__":
    main()
