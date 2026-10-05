import csv
import json

import pytest

from jenllm.heldout_dataset import (
    ANNOTATION_FIELDS,
    AUTHOR_FIELDS,
    freeze_heldout_dataset,
    prepare_annotation_sheet,
)


def _write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _inputs(tmp_path):
    authors = []
    annotations = []
    skills = ("navigate", "status", "cancel", "clarify")
    for index, skill in enumerate(skills, 1):
        case_id = f"heldout-{index}"
        authors.append(
            {
                "case_id": case_id,
                "assigned_intent": skill,
                "instruction": f"未見要求{index}",
                "phenomenon": "paraphrase",
                "author_id": "writer-1",
            }
        )
        annotations.append(
            {
                "case_id": case_id,
                "instruction": f"未見要求{index}",
                "expected_skill": skill,
                "expected_goals": "A點" if skill == "navigate" else "",
                "annotation_reason": "獨立標註理由",
                "annotator_id": "annotator-1",
                "adjudication_status": "agreed",
                "adjudicator_id": "",
            }
        )
    author_path = tmp_path / "author.csv"
    annotation_path = tmp_path / "annotation.csv"
    _write_csv(author_path, AUTHOR_FIELDS, authors)
    _write_csv(annotation_path, ANNOTATION_FIELDS, annotations)
    development = tmp_path / "development.json"
    development.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "study_id": "development",
                "goals": ["A點", "B點"],
                "cases": [
                    {
                        "case_id": "dev-1",
                        "request": "請導航到A點",
                        "expected_skill": "navigate",
                        "expected_arguments": {"goals": ["A點"]},
                        "rationale": "development case",
                    }
                ],
            },
            ensure_ascii=False,
        )
    )
    cards = tmp_path / "cards.json"
    cards.write_text(json.dumps({"phenomena": ["paraphrase"]}))
    return author_path, annotation_path, development, cards, authors, annotations


def test_prepare_annotation_sheet_hides_assigned_intent(tmp_path):
    author, _, _, _, _, _ = _inputs(tmp_path)
    output = tmp_path / "blind.csv"
    result = prepare_annotation_sheet(author, output)
    assert result["case_count"] == 4
    rows = list(csv.DictReader(output.open(encoding="utf-8")))
    assert "assigned_intent" not in rows[0]
    assert rows[0]["instruction"] == "未見要求1"
    assert rows[0]["expected_skill"] == ""


def test_freeze_builds_compatible_balanced_study_and_manifest(tmp_path):
    author, annotation, development, cards, _, _ = _inputs(tmp_path)
    study = tmp_path / "study.json"
    manifest_path = tmp_path / "manifest.json"
    manifest = freeze_heldout_dataset(
        author,
        annotation,
        development,
        cards,
        study,
        manifest_path,
        ["A點", "B點"],
        frozen_at="2026-10-02T00:00:00+00:00",
    )
    assert manifest["status"] == "frozen_unevaluated"
    assert manifest["class_counts"] == {skill: 1 for skill in sorted(("navigate", "status", "cancel", "clarify"))}
    assert json.loads(study.read_text())["cases"][0]["expected_arguments"] == {"goals": ["A點"]}


def test_freeze_rejects_development_overlap_after_punctuation_normalisation(tmp_path):
    author, annotation, development, cards, authors, _ = _inputs(tmp_path)
    authors[0]["instruction"] = "請導航到 A點！"
    _write_csv(author, AUTHOR_FIELDS, authors)
    with pytest.raises(ValueError, match="overlaps the development set"):
        freeze_heldout_dataset(
            author, annotation, development, cards, tmp_path / "study.json",
            tmp_path / "manifest.json", ["A點", "B點"]
        )


def test_freeze_rejects_author_as_annotator(tmp_path):
    author, annotation, development, cards, _, annotations = _inputs(tmp_path)
    annotations[0]["annotator_id"] = "writer-1"
    _write_csv(annotation, ANNOTATION_FIELDS, annotations)
    with pytest.raises(ValueError, match="must not annotate"):
        freeze_heldout_dataset(
            author, annotation, development, cards, tmp_path / "study.json",
            tmp_path / "manifest.json", ["A點", "B點"]
        )


def test_freeze_rejects_unbalanced_classes(tmp_path):
    author, annotation, development, cards, _, annotations = _inputs(tmp_path)
    annotations[-1]["expected_skill"] = "status"
    _write_csv(annotation, ANNOTATION_FIELDS, annotations)
    with pytest.raises(ValueError, match="balanced"):
        freeze_heldout_dataset(
            author, annotation, development, cards, tmp_path / "study.json",
            tmp_path / "manifest.json", ["A點", "B點"]
        )
