# 任務狀態故障注入 v1

本資料集以凍結觀測注入資料過期、停止保持不足、Navigation 2失敗終態及驗證逾時。目的在隔離五種判定方法的軟體語意，不啟動ROS 2或模擬車，也不估計故障在實際系統中的發生率。

```bash
cd /home/nvidia/JenLLM
uv run --frozen jenllm verify-study \
  experiments/task-verification-fault-injection-v1/cases.json \
  --output docs/evidence/task-verification-fault-injection-v1/report.json
```

每筆標籤由事先定義的任務狀態契約決定。這可驗證程式是否實作契約，但不是獨立感測真值或Nova Carter可靠度證據。
