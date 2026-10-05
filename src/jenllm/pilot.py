"""Offline pilot evidence checks; never imported by the Agent decision policy."""

import json


def read_samples(path):
    if not path.exists():
        return []
    result = []
    for line in path.read_text().splitlines():
        try:
            result.append(json.loads(line))
        except json.JSONDecodeError:
            pass  # A writer may currently be appending the final line.
    return result


def witness_ready(samples, closed, after=0, now=None):
    current = now
    stamps = set()
    for sample in samples[-30:]:
        now = sample.get("monotonic_s", 0)
        if now < after or (current is not None and not 0 <= current - now <= 4):
            continue
        parts = [sample.get(k, {}) for k in ("scan", "local", "global")]
        if any(now - p.get("received", -100) > 4 for p in parts):
            continue
        scan, local, global_map = parts
        if any(p.get("frame") != "map" for p in (local, global_map)):
            continue
        values = [
            scan.get("gate_hits"),
            local.get("gate_lethal_cells"),
            global_map.get("gate_lethal_cells"),
        ]
        if any(type(v) is not int for v in values):
            continue
        if all(v >= 3 for v in values) if closed else all(v <= 1 for v in values):
            stamps.add(scan["stamp"])
    return len(stamps) >= 3
