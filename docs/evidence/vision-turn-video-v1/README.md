# 視覺轉向實錄 v1（2026-10-08）

[影片：27.6 秒、H.264、原速](raw/recorded-success/vision-turn-demo.mp4)；[成功結果](raw/recorded-success/result.json)。

成功回合 `9842c646b12f4b8f9438a4436180a60c`：相機→真本機 VLM→turn_right/90 JSON→ROS 右轉 −85.2369°→停止成立；PhysX −85.2228°、位移 0.02408 m。影片左右為此次模擬的外部觀察相機及車載相機；疊字依同回合 monotonic 時間對齊。影片不是生成動畫，也不是先前回合的照片切換。

擷取至多 2 Hz（實際有間隔），觀察相機 320×240、車載 640×480；JPEG quality=90。匯出 1280×800、10 fps，保持最近已擷取幀，不補造畫面或加速；外部畫面放大至 640×480。原始 JPEG、時間戳、JSON、里程計與匯出 metadata 隨附，影片解碼檢查 276 幀、27.6 秒，已檢視開始／中段／結尾。

失敗回合 `dbc003d8974d4e748f60dbd516fa79db`：首版兩視角 640×480、PNG、高頻寫入使轉向超過 30 秒，保留 UNKNOWN、PhysX −81.37°。降低觀察相機解析度與擷取頻率、改 JPEG 後重新測試，沒有放寬 30 秒、±5° 或停止門檻。失敗影格 123 MB 保留原 runs 路徑，封存其 SHA256 清單及全部非影格紀錄，未覆寫。

基礎 commit 188f508、分支 codex/vision-turn-demo；原有 dirty 修改保留。source 是本次執行來源快照，來源 hash 另見每回 manifest；相較前一版新增選用錄影及離線匯出。31 passed、1 skipped，ruff 通過。獨立凍結來源重現未另外執行。此證據支持固定場景的一次視覺觸發轉向，不支持完整繞障、Nav2、學習式 VLA、實車或未知場景準確率。

操作與前置條件見 [Demo 文件](../../vision-turn-demo.md)。匯出工具需要現有系統 OpenCV H.264、numpy、Pillow，不新增主系統依賴或外部 API。SHA256SUMS 涵蓋封存檔案，保留前版 evidence。
