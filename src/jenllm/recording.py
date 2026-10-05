import hashlib
import importlib.metadata
import json
import platform
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class RunLog:
    def __init__(self, root, manifest):
        self.run_id = uuid4().hex
        self.path = Path(root) / self.run_id
        self.path.mkdir(parents=True)
        self.lock = threading.Lock()
        self.sequence = 0
        project = Path(__file__).resolve().parents[2]
        files = (
            list((project / "src").rglob("*.py"))
            + list((project / "scripts").rglob("*.py"))
            + [
                project / "uv.lock",
                project / "pyproject.toml",
            ]
        )
        source_hashes = {
            str(path.relative_to(project)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in files
            if path.is_file()
        }
        assets = {}
        for name, location in manifest.get("config", {}).get("assets", {}).items():
            path = Path(location)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            assets[name] = {"path": str(path.resolve()), "sha256": digest}
        self.write(
            "manifest.json",
            {
                "schema_version": 1,
                "run_id": self.run_id,
                "created_at": datetime.now(UTC).isoformat(),
                "source_sha256": source_hashes,
                "assets": assets,
                "runtime": {
                    "python": platform.python_version(),
                    "platform": platform.platform(),
                    "langgraph": importlib.metadata.version("langgraph"),
                },
                **manifest,
            },
        )

    def write(self, filename, value):
        target = self.path / filename
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(encode(value) + "\n")
        temporary.replace(target)

    def event(self, kind, **data):
        with self.lock:
            self.sequence += 1
            item = {
                "run_id": self.run_id,
                "sequence": self.sequence,
                "kind": kind,
                "time_utc": datetime.now(UTC).isoformat(),
                "monotonic_s": time.monotonic(),
                **data,
            }
            with (self.path / "events.jsonl").open("a") as stream:
                stream.write(encode(item) + "\n")

    def usage(self, data):
        with self.lock:
            with (self.path / "llm_usage.jsonl").open("a") as stream:
                stream.write(encode({"run_id": self.run_id, **data}) + "\n")
