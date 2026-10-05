# 重現封存分析

本版本提供固定來源程式與資料重算。程式及案例維持原始內容；產生的報告路徑可能不同，但判定、預測與指標應與封存參考一致。每次建立新的輸出目錄，不覆寫`docs/evidence/`。

## 五種任務狀態判定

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

前兩組是建構的契約／故障注入案例，第三組是八筆選定實際觀測，並非隨機抽樣或獨立真值。參考報告依序位於`docs/evidence/task-verification-ablation-v2/`、`task-verification-fault-injection-v1/`與`thesis-v1-validation/verifier-ablation-v2.json`。

## 共同防護的技能選擇比較

```bash
uv run --frozen python scripts/analyze_skill_guard.py \
  docs/evidence/skill-selection-heldout-v1/frozen/cases.json \
  docs/evidence/skill-selection-heldout-v1/evaluation/report.json \
  docs/evidence/skill-selection-heldout-v1/evaluation/events.jsonl \
  --output reports/reproduced-shared-guard.json
```

預期原始提案為Agent 19/20、規則15/20；相同防護後為20/20與16/20，配對exact McNemar的p值為0.125。資料是跨模型合成語句、外部AI標註與契約仲裁的小型測試，不是完整可稽核的人類盲測。作者模型身分依提供資料記錄。本命令不呼叫模型；看過此資料後，它只能作未來修改的回歸資料。

## 同回合停止確認時序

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

已附上述六回所需的24份原始檔，保持條件額外等待平均約0.568秒與0.479秒。六回沒有模型呼叫。原研究另有送目標前拒絕的嘗試與事後額外取消回合，依原先條件未列入主分母；其完整資料留在private原始庫，公開包只列選定輸入。本次發布沒有用額外成功替換原排程。

歷史方法允許由仍新鮮的低速樣本推定持續時間，不能宣稱多筆樣本覆蓋完整保持區間。多筆觀測保持若另行實作，需視為新版方法重新驗證。

## 重現限制

- 軟體檢查通過不等於Carter或實車導航。
- 重算封存觀測不等於獨立重跑模擬器或語言模型。
- Agent端到端固定路線為兩回成功與一回UNKNOWN；其他早期3/3 Demo或確定性驗證回合的版本與入口不同，不合併分母。
- 沒有附JenAI.usd、外部場景資產、模型權重或實車硬體。腳本保留原本環境路徑；實際導航需另建環境及驗收計畫。
- 歷史報告的來源雜湊指向各自run版本，不能用本版基準回填成同一次程式來源。
- `docs/evidence/`是選定歷史資料，不是完整private紀錄鏡像；公開檔案由`provenance.json`列出。

發布本身不支持統計顯著性、一般可靠性、安全認證、阿克曼Nav2完成或視覺物體導航。
