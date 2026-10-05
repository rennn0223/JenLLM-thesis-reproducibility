"""One repeatable local development gate. No ROS, models or simulator are started."""

import re
import subprocess
from pathlib import Path

from traditional_chinese import SIMPLIFIED_TO_TRADITIONAL

ROOT = Path(__file__).resolve().parents[1]
for command in (
    ["uv", "run", "--frozen", "ruff", "check", "src", "tests", "scripts"],
    ["uv", "run", "--frozen", "pytest", "-q"],
):
    subprocess.run(command, cwd=ROOT, check=True)
broken = []
for document in [ROOT / "README.md", *(ROOT / "docs").rglob("*.md")]:
    for target in re.findall(r"\]\(([^)]+)\)", document.read_text()):
        if "://" not in target and not (document.parent / target.split("#")[0]).exists():
            broken.append((str(document.relative_to(ROOT)), target))
if broken:
    raise SystemExit(f"Broken document links: {broken}")
non_traditional = []
document_roots = [ROOT / "README.md", ROOT / "AGENTS.md"]
for directory in (ROOT / "docs", ROOT / "thesis", ROOT / "experiments"):
    document_roots.extend(directory.rglob("*.md"))
for document in document_roots:
    text = document.read_text()
    found = sorted(set(text) & SIMPLIFIED_TO_TRADITIONAL.keys())
    if found:
        non_traditional.append((str(document.relative_to(ROOT)), "".join(found)))
if non_traditional:
    raise SystemExit(f"Simplified Chinese found in authored documents: {non_traditional}")
print("Development checks complete; no live navigation or reliability certification performed.")
