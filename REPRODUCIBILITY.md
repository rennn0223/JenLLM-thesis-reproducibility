# Reproduce the archived analyses

This release is a source export and a re-analysis package. The published code is identical to the recorded research baseline; published verification cases and model observations retain their original bytes. Generated analysis reports may contain different output paths, but the metrics and predictions should match the archived references.

Use a new output folder for each reproduction. Do not overwrite files under `docs/evidence/`.

## Five verification methods

```bash
uv run --frozen jenllm verify-study \
  experiments/task-verification-ablation-v2/contract-cases.json \
  --output reports/reproduced-ablation.json

uv run --frozen jenllm verify-study \
  experiments/task-verification-fault-injection-v1/cases.json \
  --output reports/reproduced-fault-injection.json

uv run --frozen jenllm verify-study \
  docs/evidence/thesis-v1-validation/verifier-cases.json \
  --output reports/reproduced-live-observations.json
```

The first two datasets are constructed contract/fault-injection cases. The third is a selected set of eight frozen live observations, not randomly sampled trajectories or independent ground truth. Their reference reports are under `docs/evidence/task-verification-ablation-v2/`, `task-verification-fault-injection-v1/`, and `thesis-v1-validation/verifier-ablation-v2.json`.

## Shared-guard skill comparison

```bash
uv run --frozen python scripts/analyze_skill_guard.py \
  docs/evidence/skill-selection-heldout-v1/frozen/cases.json \
  docs/evidence/skill-selection-heldout-v1/evaluation/report.json \
  docs/evidence/skill-selection-heldout-v1/evaluation/events.jsonl \
  --output reports/reproduced-shared-guard.json
```

Expected skill counts are AI proposals 19/20 versus rule proposals 15/20, and AI plus shared guard 20/20 versus rules plus shared guard 16/20. The paired exact McNemar p-value is 0.125. This is a small cross-model synthetic dataset with external AI annotation and contract adjudication, not a fully auditable human blind test. Author model identities are supplied metadata. Re-analysis does not rerun a model; after exposure, these cases are regression data for future changes.

## Same-episode stop-confirmation timing

```bash
uv run --frozen python scripts/summarize_stopped_goal_checker_comparison.py \
  --nominal \
  runs/stopped-goal-checker-nohold-nominal-20261002-1 \
  runs/stopped-goal-checker-nohold-nominal-20261002-2 \
  runs/stopped-goal-checker-nohold-nominal-20261002-3 \
  --cancel \
  runs/stopped-goal-checker-nohold-cancel-20261002-1 \
  runs/stopped-goal-checker-nohold-cancel-20261002-2 \
  runs/stopped-goal-checker-nohold-cancel-20261002-3 \
  --output reports/reproduced-stop-confirmation.json
```

The 24 source files required by this computation are included at their recorded paths. Expected additional hold means are approximately 0.568 seconds for normal completion and 0.479 seconds for cancellation. The six episodes contain no model calls. Additional attempts rejected before motion and a post hoc extra completed cancel attempt were excluded from the prespecified denominator in the original study; their full raw folders are not distributed in this selective package. See the archived report and provenance for the included denominator; no failed episode was substituted during this publication.

The historical hold method can infer elapsed low-speed time from a still-fresh sample. It is not a guarantee that multiple successive samples cover the full hold interval. New multi-sample verification would be a new method and needs new validation.

## Important reproduction limits

- A successful software check is not Carter or real-vehicle navigation.
- Recomputing archived observations is not independently rerunning a simulator or language model.
- The Agent end-to-end fixed-route group had two successful tasks and one UNKNOWN. Earlier 3/3 demos and deterministic verification episodes used different entry paths or versions; do not pool their denominators.
- Original `JenAI.usd`, external scene assets, model weights and physical hardware are not bundled. The local scripts retain original environment paths for provenance. Live execution requires an operator-supplied environment and a separate validation plan.
- Source hashes in historical reports refer to their original run versions. The release baseline does not retroactively replace those versions.
- Additional files under `docs/evidence/` provide selective historical records, not a complete mirror of the private run archive. The exact included files are enumerated in `provenance.json`.

No statistical significance, general reliability, certified safety, Ackermann Nav2 completion or visual-object navigation is claimed by publication.
