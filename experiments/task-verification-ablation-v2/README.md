# Task verification ablation v2

`contract-cases.json` contains constructed boundary cases for the five offline verification methods. It isolates motion, freshness, and stop-hold requirements under frozen thresholds.

These cases test software semantics. They are not Nova Carter episodes, independent ground truth, or reliability samples. The corresponding generated report is stored with the thesis evidence so the exact method outputs and input hash remain reviewable.

```bash
cd /home/nvidia/JenLLM
uv run --frozen jenllm verify-study \
  experiments/task-verification-ablation-v2/contract-cases.json \
  --output docs/evidence/task-verification-ablation-v2/report.json
```
