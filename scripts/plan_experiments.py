"""Generate a reproducible, balanced job order without executing vehicles or exposing schedules."""

import argparse
import hashlib
import json
import random
from pathlib import Path

from jenllm.mission_spec import POLICIES

parser = argparse.ArgumentParser()
parser.add_argument("mission")
parser.add_argument(
    "--blocks", type=int, default=1, help="Pilot blocks, not a justified sample size"
)
parser.add_argument("--seed", type=int, default=0)
parser.add_argument("--output", required=True)
args = parser.parse_args()
if not 1 <= args.blocks <= 10000:
    parser.error("blocks must be 1..10000")
source = Path(args.mission).read_bytes()
rng = random.Random(args.seed)
rows = []
for block in range(args.blocks):
    order = list(POLICIES)
    rng.shuffle(order)
    for policy in order:
        rows.append(
            {
                "block": block,
                "policy": policy,
                "mission": str(Path(args.mission).resolve()),
                "mission_sha256": hashlib.sha256(source).hexdigest(),
                "reset_required": True,
                "execution": "pending",
            }
        )
Path(args.output).write_text(json.dumps({"seed": args.seed, "jobs": rows}, indent=2) + "\n")
print(f"Saved {len(rows)} planned episodes; no simulation or model was started.")
