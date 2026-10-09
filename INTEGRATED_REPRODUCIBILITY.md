# 整合版重現方法

## 軟體與歷史分析

先依 README 在獨立環境執行 frozen 安裝、pytest 與 ruff。歷史資料及原始程式請使用 v1.0.1 Release；本版新增程式、測試與知識卡以 provenance-v2.json 固定。測試替代元件的成功不當作模擬車／實車成功。

## 工作台、文件及影像

```bash
uv run --frozen jenllm-web --help
uv run --frozen jenllm support --help
uv run --frozen python -m jenllm.vision_turn_demo --help
```

依 help 選擇 mock／實際ROS導航與本機模型。configs/model.toml 保存研究模型設定，Ollama 預設研究服務位址為本機11439，需按自己的服務調整。知識庫為作者撰寫的12張中文卡，來源與版本列於 knowledge/ros2/；MCP 提供文件搜尋，不發起車輛運動。相機影像需正確 Domain、topic、QoS 與 rclpy。

## Isaac Sim 視覺引導動作

完整前置條件、允許右轉／保持停止的流程與原始證據見 docs/evidence/vision-turn-demo-v1/README.md 及 vision-turn-video-v1/README.md。原 README 的 source/ 指向私有歷史來源快照，該快照未匯出；使用本版程式是新版重跑，不能宣稱與封存run逐檔來源相同。完整USD資產、模型權重與車廠CAD未附。原始raw報告中的來源路徑及hash保留原義，不承諾所有來源檔均在公開包。

本次匯出兩組raw工程紀錄，保留障礙／無障礙案例、錄影及其失敗；不由小型案例推算一般辨識率。本版發布驗證只重跑軟體與離線分析，沒有新模型、ROS相機、Isaac車輛或實車測試。

configs 的研究主機路徑先以 configure_local_paths.py 改為目前 checkout；調整記錄見 local-path-adaptations.json，工程門檻不變。外部模型／Isaac資產仍需安裝並調整實際路徑。
