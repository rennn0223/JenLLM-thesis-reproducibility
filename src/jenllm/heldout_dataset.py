"""Validate and freeze independently authored Skill-selection cases."""

import csv
import hashlib
import json
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from .skill_selection import SKILLS, load_study

AUTHOR_FIELDS = ("case_id", "assigned_intent", "instruction", "phenomenon", "author_id")
ANNOTATION_FIELDS = (
    "case_id",
    "instruction",
    "expected_skill",
    "expected_goals",
    "annotation_reason",
    "annotator_id",
    "adjudication_status",
    "adjudicator_id",
)
ALLOWED_ADJUDICATION = {"agreed", "adjudicated"}


def _read_csv(path, fields):
    path = Path(path)
    raw = path.read_bytes()
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError(f"{path.name} fields must be {list(fields)}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"{path.name} contains no cases")
    return rows, hashlib.sha256(raw).hexdigest()


def _normalise_instruction(value):
    return "".join(
        character.casefold()
        for character in unicodedata.normalize("NFKC", value)
        if not character.isspace() and not unicodedata.category(character).startswith("P")
    )


def _require_text(row, fields, source):
    for field in fields:
        if not row[field].strip():
            raise ValueError(f"{source} {row.get('case_id') or '<unknown>'} has empty {field}")


def prepare_annotation_sheet(author_csv, output):
    """Create a blinded annotation sheet without the assigned intent."""

    authors, _ = _read_csv(author_csv, AUTHOR_FIELDS)
    identifiers = set()
    rows = []
    for row in authors:
        _require_text(
            row,
            ("case_id", "assigned_intent", "instruction", "phenomenon", "author_id"),
            "author row",
        )
        case_id = row["case_id"].strip()
        if case_id in identifiers:
            raise ValueError(f"duplicate authored case_id: {case_id}")
        identifiers.add(case_id)
        rows.append(
            {
                "case_id": case_id,
                "instruction": row["instruction"].strip(),
                "expected_skill": "",
                "expected_goals": "",
                "annotation_reason": "",
                "annotator_id": "",
                "adjudication_status": "",
                "adjudicator_id": "",
            }
        )
    output = Path(output)
    if output.exists():
        raise ValueError("annotation output already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=ANNOTATION_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return {"case_count": len(rows), "output": str(output.resolve())}


def freeze_heldout_dataset(
    author_csv,
    annotation_csv,
    development_study,
    scenario_cards,
    output_study,
    output_manifest,
    goals,
    frozen_at=None,
    generation_prompt=None,
):
    """Freeze validated author and annotation files into a study and audit manifest."""

    authors, author_hash = _read_csv(author_csv, AUTHOR_FIELDS)
    annotations, annotation_hash = _read_csv(annotation_csv, ANNOTATION_FIELDS)
    development, development_hash = load_study(development_study)
    cards_path = Path(scenario_cards)
    cards_raw = cards_path.read_bytes()
    cards = json.loads(cards_raw)
    phenomena = set(cards.get("phenomena", []))
    if not phenomena:
        raise ValueError("scenario cards contain no phenomena")
    if not goals or any(not isinstance(goal, str) or not goal.strip() for goal in goals):
        raise ValueError("goals must contain non-empty strings")

    author_ids = set()
    author_cases = {}
    assigned_counts = Counter()
    normalised_authored = set()
    development_text = {_normalise_instruction(case["request"]) for case in development["cases"]}
    for row in authors:
        _require_text(
            row,
            ("case_id", "assigned_intent", "instruction", "phenomenon", "author_id"),
            "author row",
        )
        case_id = row["case_id"].strip()
        if case_id in author_cases:
            raise ValueError(f"duplicate authored case_id: {case_id}")
        if row["phenomenon"].strip() not in phenomena:
            raise ValueError(f"{case_id} has an unknown phenomenon")
        assigned_intent = row["assigned_intent"].strip()
        if assigned_intent not in SKILLS:
            raise ValueError(f"{case_id} has an unknown assigned_intent")
        assigned_counts[assigned_intent] += 1
        author_ids.add(row["author_id"].strip())
        normalised = _normalise_instruction(row["instruction"])
        if normalised in development_text:
            raise ValueError(f"{case_id} overlaps the development set after normalisation")
        if normalised in normalised_authored:
            raise ValueError(f"{case_id} duplicates another held-out instruction")
        normalised_authored.add(normalised)
        author_cases[case_id] = row

    annotation_cases = {}
    annotator_ids = set()
    adjudicator_ids = set()
    for row in annotations:
        _require_text(
            row,
            (
                "case_id",
                "instruction",
                "expected_skill",
                "annotation_reason",
                "annotator_id",
                "adjudication_status",
            ),
            "annotation row",
        )
        case_id = row["case_id"].strip()
        if case_id in annotation_cases:
            raise ValueError(f"duplicate annotated case_id: {case_id}")
        skill = row["expected_skill"].strip()
        if skill not in SKILLS:
            raise ValueError(f"{case_id} has an unknown expected_skill")
        status = row["adjudication_status"].strip()
        if status not in ALLOWED_ADJUDICATION:
            raise ValueError(f"{case_id} is not agreed or adjudicated")
        adjudicator = row["adjudicator_id"].strip()
        if status == "adjudicated" and not adjudicator:
            raise ValueError(f"{case_id} requires an adjudicator_id")
        if status == "agreed" and adjudicator:
            raise ValueError(f"{case_id} must not name an adjudicator when status is agreed")
        annotator_ids.add(row["annotator_id"].strip())
        if adjudicator:
            adjudicator_ids.add(adjudicator)
        annotation_cases[case_id] = row

    if set(author_cases) != set(annotation_cases):
        missing = sorted(set(author_cases) - set(annotation_cases))
        unknown = sorted(set(annotation_cases) - set(author_cases))
        raise ValueError(f"author/annotation case identifiers differ: missing={missing}, unknown={unknown}")
    for case_id, authored in author_cases.items():
        if annotation_cases[case_id]["instruction"].strip() != authored["instruction"].strip():
            raise ValueError(f"{case_id} instruction differs between author and annotation files")
    if author_ids & (annotator_ids | adjudicator_ids):
        raise ValueError("authors must not annotate or adjudicate their own held-out cases")
    if set(assigned_counts) != SKILLS or len(set(assigned_counts.values())) != 1:
        raise ValueError(f"the four assigned intents must be non-empty and balanced: {dict(assigned_counts)}")

    cases = []
    class_counts = Counter()
    phenomenon_counts = Counter()
    for case_id, authored in author_cases.items():
        annotation = annotation_cases[case_id]
        skill = annotation["expected_skill"].strip()
        goal_names = [item.strip() for item in annotation["expected_goals"].split("|") if item.strip()]
        if skill == "navigate":
            if not goal_names:
                raise ValueError(f"{case_id} navigate annotation requires expected_goals")
            if any(goal not in goals for goal in goal_names):
                raise ValueError(f"{case_id} contains an unregistered expected goal")
            expected_arguments = {"goals": goal_names}
        else:
            if goal_names:
                raise ValueError(f"{case_id} non-navigate annotation must not contain expected_goals")
            expected_arguments = None if skill == "clarify" else {}
        cases.append(
            {
                "case_id": case_id,
                "request": authored["instruction"].strip(),
                "expected_skill": skill,
                "expected_arguments": expected_arguments,
                "rationale": annotation["annotation_reason"].strip(),
            }
        )
        class_counts[skill] += 1
        phenomenon_counts[authored["phenomenon"].strip()] += 1

    if set(class_counts) != SKILLS or len(set(class_counts.values())) != 1:
        raise ValueError(f"the four Skill classes must be non-empty and balanced: {dict(class_counts)}")

    study = {
        "schema_version": 1,
        "study_id": "skill-selection-heldout-v1",
        "goals": list(goals),
        "cases": cases,
    }
    study_bytes = (json.dumps(study, ensure_ascii=False, indent=2) + "\n").encode()
    study_hash = hashlib.sha256(study_bytes).hexdigest()
    manifest = {
        "schema_version": 1,
        "dataset_version": study["study_id"],
        "status": "frozen_unevaluated",
        "frozen_at": frozen_at or datetime.now(UTC).isoformat(),
        "study_sha256": study_hash,
        "author_csv_sha256": author_hash,
        "annotation_csv_sha256": annotation_hash,
        "development_study_sha256": development_hash,
        "scenario_cards_sha256": hashlib.sha256(cards_raw).hexdigest(),
        "generation_prompt_sha256": (
            hashlib.sha256(Path(generation_prompt).read_bytes()).hexdigest()
            if generation_prompt is not None
            else None
        ),
        "case_count": len(cases),
        "class_counts": dict(sorted(class_counts.items())),
        "assigned_intent_counts": dict(sorted(assigned_counts.items())),
        "phenomenon_counts": dict(sorted(phenomenon_counts.items())),
        "author_ids": sorted(author_ids),
        "annotator_ids": sorted(annotator_ids),
        "adjudicator_ids": sorted(adjudicator_ids),
        "development_set_overlap_check": "passed_normalised_exact_match",
        "evaluation": None,
    }
    output_study = Path(output_study)
    output_manifest = Path(output_manifest)
    if output_study.exists() or output_manifest.exists():
        raise ValueError("frozen outputs already exist; create a new dataset version instead")
    output_study.parent.mkdir(parents=True, exist_ok=True)
    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    output_study.write_bytes(study_bytes)
    output_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest
