[English](README.md) | 繁體中文

# 整合機器人系統重現資料庫

目前版本 **thesis-repro-v2.0.0**。本庫公開高階操作與任務驗證程式，以及共用工作台、有限底盤動作、ROS 2 文件檢索、單張影像觀察與獨立視覺引導轉向。完整論文與原始 JenLLM 不在公開範圍。

## 快速開始

```bash
uv sync --frozen
uv run --frozen python scripts/configure_local_paths.py
uv run --frozen pytest
uv run --frozen ruff check src tests scripts
uv run --frozen jenllm-web --help
```

工作台啟動參數與ROS／模型／模擬前置條件見 [整合操作說明](INTEGRATED_REPRODUCIBILITY.md)。[授權範圍](LICENSE_SCOPE.md)／[第三方來源](THIRD_PARTY_NOTICES.md)／[軟體引用](CITATION.cff)。Python 3.12；ROS 相機測試在沒有 rclpy 的環境會明確跳過，不算 ROS 驗證通過。

中央工作台依使用者入口派發；導航內部 Agent 選擇工具。導航與動作互斥範圍是同一工作台實例。視覺轉向為獨立模擬實驗，未自動接入導航或持續同車交接。模擬及模型需使用者自行安裝，場景路徑須依環境調整。

## 歷史版本與固定資料

[歷史導航 v1.0.1](https://github.com/rennn0223/JenLLM-thesis-reproducibility/releases/tag/thesis-repro-v1.0.1)及v1.0.0保留。舊版五組分析的固定程式與輸入以舊Release為準，本版新增功能不回填舊實驗來源。封存觀測重算流程見[歷史分析](REPRODUCIBILITY.md)，本版軟體檢查見 VALIDATION.json，新增輸出來源見 provenance-v2.json。

---

以下保留 v1.0.1 的歷史版本說明；其中驗證數量及資料範圍屬舊版：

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
uv run --frozen python scripts/configure_local_paths.py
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

configs 的研究主機路徑先以 configure_local_paths.py 改為目前 checkout；調整記錄見 local-path-adaptations.json，工程門檻不變。外部模型／Isaac資產仍需安裝並調整實際路徑。
