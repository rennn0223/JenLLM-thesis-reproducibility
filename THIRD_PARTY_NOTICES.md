# AutoCtrl 來源與修改紀錄

`src/jenllm/skills.py` 的遞迴有限數字檢查及 JSON Schema 驗證改寫自 AutoCtrl：

- Repository: https://github.com/rennn0223/autoctrl
- Commit: `f9aef2bf60b136e3824fae5000075081e0ef91ec`
- 原始檔案：`src/autoctrl/skills/registry.py`，`_validate_arguments`
- 授權：Apache License 2.0，全文保存在 `licenses/AutoCtrl-Apache-2.0.txt`。
- 修改：改為導航工具的參數驗證，使用一般 ValueError；保留拒絕 NaN、Infinity、超大整數及額外欄位的行為。

其他任務狀態、LangGraph、Ollama、Nav2 adapter 及紀錄模組為本專案新建。未搬入 AutoCtrl launcher、控制器或 tracker；本專案不依賴 AutoCtrl 啟動。

## AutoCtrl 有限動作核心（2026-10-06）

來源 `https://github.com/rennn0223/autoctrl`，現封存核心 commit `f590412ae4df3e5e63a90ac1f4b569c0e3fb6635`，Apache-2.0。選擇性移植至 `src/jenllm/autoctrl_core/`：完整 `motion.py` 與 `domain.py` 第1–86行；授權原文與來源hash見該目錄 LICENSE、ORIGIN.json。原專案未修改。
