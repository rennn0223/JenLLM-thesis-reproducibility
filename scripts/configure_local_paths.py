"""Adapt recorded host paths to this checkout without changing research thresholds."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
changes = []
for path in sorted((ROOT / "configs").rglob("*")):
    if not path.is_file() or path.suffix not in {".toml", ".yaml", ".json"}:
        continue
    before = path.read_bytes()
    after = before.decode().replace("/home/nvidia/JenLLM", str(ROOT))
    after = after.replace("/home/nvidia/", str(ROOT.parent) + "/").encode()
    if before != after:
        path.write_bytes(after)
        changes.append({"path": str(path.relative_to(ROOT)),
                        "source_sha256": hashlib.sha256(before).hexdigest(),
                        "export_sha256": hashlib.sha256(after).hexdigest()})
if changes:
    target = ROOT / "local-path-adaptations.json"
    previous = []  # Each checkout records its own adaptation, not the publisher path.
    target.write_text(json.dumps(previous + changes, indent=2) + "\n")
print(f"Adapted {len(changes)} configuration files. External Isaac/ROS assets are not installed.")
