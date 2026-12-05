English | [繁體中文](README.zh-TW.md)

# Integrated Robot System Reproducibility Repository

Current version: **thesis-repro-v2.0.0**. This repository publishes the high-level operation and task-verification code, together with a shared workbench, bounded chassis motion, ROS 2 documentation retrieval, single-image observation and a standalone vision-guided steering experiment. The full thesis and the original JenLLM code are not part of the public release.

## Quick start

```bash
uv sync --frozen
uv run --frozen python scripts/configure_local_paths.py
uv run --frozen pytest
uv run --frozen ruff check src tests scripts
uv run --frozen jenllm-web --help
```

Workbench launch options and the ROS / model / simulation prerequisites are described in the [integrated operation guide](INTEGRATED_REPRODUCIBILITY.md). See also: [license scope](LICENSE_SCOPE.md) / [third-party sources](THIRD_PARTY_NOTICES.md) / [software citation](CITATION.cff). Requires Python 3.12. ROS camera tests are explicitly skipped in environments without rclpy, and a skip does not count as passing ROS verification.

The central workbench dispatches by user entry point; inside navigation, an agent selects the tools. Navigation and motion are mutually exclusive within the same workbench instance. Vision-guided steering is a standalone simulation experiment and is not automatically wired into navigation or continuous same-vehicle handover. Users must install the simulator and models themselves, and scene paths must be adjusted to the local environment.

## Historical versions and frozen data

[Historical navigation release v1.0.1](https://github.com/rennn0223/JenLLM-thesis-reproducibility/releases/tag/thesis-repro-v1.0.1) and v1.0.0 are kept. For the five analyses of the earlier version, the frozen code and inputs in the old releases are authoritative; new features in this version are not back-filled into the old experiment sources. The procedure for recomputing archived observations is in [Historical analysis](REPRODUCIBILITY.md); software checks for this version are in VALIDATION.json, and provenance for new outputs is in provenance-v2.json.

---

The v1.0.1 release notes are kept below for reference; the verification counts and data scope there belong to the old version.

# JenLLM Thesis Reproducibility Repository

This repository preserves the high-level ROS 2 task system code and selected experiment records used in a master's thesis written in Chinese. The research focuses on AI-agent skill selection and on judging task outcomes from execution evidence. The research code is a byte-for-byte export of commit `a3a38c76215540ebe01bc8289c9e55e7619f87f7`; each historical run keeps its original version and hashes.

The full thesis and the development repository remain private. The public package does not include the thesis text, student ID, model weights or original Isaac USD files. AutoCtrl motion-skill integration, Ackermann Nav2 and VLM behavior are follow-up research and are not completed results of this version.

## What can be reproduced

| Layer | Provided | Evidence boundary |
|---|---|---|
| Software checks | Python code, tests and uv lockfile | Deterministic contracts and synthetic backends; no model or vehicle used |
| Task-status recomputation | Cases and archived reports for five methods | Constructed cases, fault injection and real observations are interpreted separately |
| Language-result recomputation | Fixed 20-sentence dataset, model events and shared-guard analysis | Recomputes existing predictions; does not re-run model inference |
| Stop-confirmation timing | Selected raw events from three normal and three cancelled runs | Recomputes timestamps; does not re-run the physics simulation |
| New navigation experiments | Nav2 adapter and local simulation scripts | Requires ROS 2 Jazzy, Isaac Sim 5.1 and the scene; independent external reproduction of navigation is not completed in the public release |

## Quick start

Using Python 3.12 and [uv](https://docs.astral.sh/uv/), run from the repository root:

```bash
uv sync --frozen
uv run --frozen python scripts/configure_local_paths.py
uv run --frozen pytest -q
uv run --frozen ruff check src tests scripts
uv run --frozen jenllm demo
```

These commands only verify the software and synthetic tasks. Detailed recomputation commands and limitations are in the [reproducibility guide](REPRODUCIBILITY.md); sources and the hashes of the 218 exported inputs are in [provenance.json](provenance.json); checks in a standalone Python environment are in [VALIDATION.json](VALIDATION.json).

## Citing a fixed version

The first public research release is `thesis-repro-v1.0.0`; `thesis-repro-v1.0.1` added a Traditional Chinese landing page and reproducibility guide while keeping the same research code, data and verification results. Please cite the specific release and commit you used, not just the continuously updated main branch. [CITATION.cff](CITATION.cff) provides software citation information. There is no DOI yet.

## License and sources

Code and reproducibility material written for this project are licensed under [Apache-2.0](LICENSE). Ported validation code keeps its [AutoCtrl source record](THIRD_PARTY_NOTICES.md) and the original licenses in `licenses/`. Third-party packages, ROS, models and Isaac assets remain under their own terms and are not relicensed by this release.

The current small-sample results do not support claims of general navigation reliability, real Ackermann-vehicle performance, certified safety, or a statistically significant advantage for language models.

Research-host paths in `configs` are first rewritten to the current checkout by `configure_local_paths.py`; the adjustments are recorded in `local-path-adaptations.json`, and engineering thresholds are unchanged. External models and Isaac assets still need to be installed and their actual paths configured.
