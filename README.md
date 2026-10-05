# JenLLM 論文重現資料庫

本資料庫保存中文碩士論文所使用的高階ROS 2任務系統程式及選定實驗紀錄，研究重點為AI Agent技能選擇與根據執行證據判定任務結果。研究程式逐位元匯出自commit `a3a38c76215540ebe01bc8289c9e55e7619f87f7`；各歷史run仍保留原有版本與雜湊。

完整論文及開發資料庫維持private。公開包不包含論文全文、學號、模型權重或Isaac原始USD。AutoCtrl動作技能整合、阿克曼Nav2及VLM行為是後續研究，尚非本版本已完成成果。

## 可以重現的範圍

| 層級 | 已提供 | 證據界線 |
|---|---|---|
| 軟體檢查 | Python程式、測試及uv lockfile | 確定性契約與合成後端，不使用模型或車輛 |
| 任務狀態重算 | 五方法案例與封存報告 | 建構案例、故障注入與實際觀測分開解讀 |
| 語言結果重算 | 固定20句資料、模型事件與共同防護分析 | 重算既有預測，不重新執行模型推論 |
| 停止確認時序 | 正常與取消各三回的選定原始事件 | 重算時間戳，不重跑物理模擬 |
| 新導航實驗 | Nav2轉接器與本機模擬腳本 | 需另備ROS 2 Jazzy、Isaac Sim 5.1及場景，公開版未完成外部獨立導航重現 |

## 快速開始

使用Python 3.12與[uv](https://docs.astral.sh/uv/)，在本資料庫根目錄執行：

```bash
uv sync --frozen
uv run --frozen pytest -q
uv run --frozen ruff check src tests scripts
uv run --frozen jenllm demo
```

上述命令只驗證軟體與合成任務。詳細重算命令與限制見[重現說明](REPRODUCIBILITY.md)，來源與218份匯出輸入雜湊見[provenance.json](provenance.json)，獨立Python環境的檢查見[VALIDATION.json](VALIDATION.json)。

## 固定版本引用

研究首次公開版本為`thesis-repro-v1.0.0`；`thesis-repro-v1.0.1`提供繁體中文首頁與重現說明，沿用相同研究程式、資料與驗證結果。請引用使用的固定Release及commit，不只引用持續更新的主分支。[CITATION.cff](CITATION.cff)提供程式引用資訊。目前尚無DOI。

## 授權與來源

專案自行撰寫的程式與重現材料採[Apache-2.0](LICENSE)，移植的驗證程式保留[AutoCtrl來源紀錄](THIRD_PARTY_NOTICES.md)及`licenses/`原授權。第三方套件、ROS、模型及Isaac資產依各自條款，不因本版本而重新授權。

目前小樣本結果不支持一般導航可靠性、阿克曼實車效果、認證安全性或語言模型統計顯著優勢。
