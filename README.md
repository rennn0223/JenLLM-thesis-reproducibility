# JenLLM Thesis Reproducibility

This repository preserves the software and selected experimental records supporting a Chinese master's thesis on high-level ROS 2 robot tasks and execution-evidence-based verification. The research code is exported without changes from commit `a3a38c76215540ebe01bc8289c9e55e7619f87f7`; individual historical runs retain their original versions and hashes.

The full thesis and development repository remain private. This release contains no thesis manuscript, student number, model weights, or Isaac USD assets. AutoCtrl primitive integration, Ackermann Nav2 adaptation, and VLM-driven behaviors are future work and are not implemented results of this release.

## What can be reproduced

| Level | Provided | Scope |
|---|---|---|
| Software checks | Python source, tests, frozen uv lockfile | Deterministic contracts and synthetic backends; no vehicle or model |
| Verification re-analysis | Five-method cases and saved reports | Constructed cases, injected faults, and frozen live observations are distinguished |
| Language-result re-analysis | Frozen 20-case dataset, model events, proposals and shared-guard analysis | Recalculates saved predictions; does not generate a fresh model result |
| Stop-confirmation timing | Original selected events from three normal and three cancel episodes | Recalculates recorded timestamps; does not rerun physics |
| New live navigation | Nav2 adapter and local simulation scripts | Requires separately supplied ROS 2 Jazzy, Isaac Sim 5.1, scene assets and hardware; not independently verified by this public release |

## Quick start

Use Python 3.12 and [uv](https://docs.astral.sh/uv/). All commands below run from this repository's root. They do not start ROS, Ollama or Isaac Sim.

```bash
uv sync --frozen
uv run --frozen pytest -q
uv run --frozen ruff check src tests scripts
uv run --frozen jenllm demo
```

Offline reproduction instructions and evidence limits are in [REPRODUCIBILITY.md](REPRODUCIBILITY.md). Export provenance and file hashes are in [provenance.json](provenance.json); publication validation is in [VALIDATION.json](VALIDATION.json).

## Cite a fixed version

Use the `thesis-repro-v1.0.0` release and its commit, rather than the changing default branch. [CITATION.cff](CITATION.cff) contains software citation metadata. A DOI has not been issued; no placeholder DOI is claimed.

## License and source attribution

The project-authored source and reproduction materials are distributed under [Apache-2.0](LICENSE). Derived validation code retains [AutoCtrl attribution](THIRD_PARTY_NOTICES.md) and the original license in `licenses/`. Third-party packages, ROS, Isaac assets and models keep their own terms and are not relicensed by this release.

The saved results are small-sample research records. They do not establish general navigation reliability, real-Ackermann performance, certified safety or statistically significant language-model superiority.
