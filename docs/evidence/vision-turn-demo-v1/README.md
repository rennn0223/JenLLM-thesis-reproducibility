# 視覺觸發原地右轉 Demo 實測

2026-10-08；分支 `codex/vision-turn-demo`。使用者要求看到障礙、輸出 JSON、實際轉向及回授。不是完整繞障或學習式 VLA，也沒有 Nav2／實車致動。

## 最終同版回歸

| 固定案例 | VLM JSON 決策 | ROS 回授 | PhysX 交叉核對 |
|---|---|---|---|
| [有障礙物](raw/final-obstacle/report.html) | `turn_right`，90° | 右轉約 85.53°；停止成立 | 右轉 85.49°，平移約 0.02375 m |
| [無障礙物](raw/final-clear/report.html) | `hold`，0° | 未發非零速度；停止成立 | 朝向變化約 0.00074° |

兩回 sources／model／config 相同，輸入原圖與 ROI 的 hash、實際命令與原 USD hash 已核對，見 [validation.json](validation.json)。有障礙物不是 VLM 文字宣告成功：另保存 ROS odom、速度命令及 PhysX 位姿。單回工程案例，不代表一般辨識率或控制精度。角度誤差容許 ±5°、平移上限 0.10 m，未因結果放寬門檻。

[pytest](pytest.txt)：31 passed、1 skipped；[ruff](ruff.txt)：通過。跳過的獨立 ROS 測試未算通過，真 ROS／相機／車輛證據來自上述模擬回合。

## 範圍與失敗

原始回合全部存於 `raw/`，詳見 [操作與診斷](../../vision-turn-demo.md)：相機焦距失誤導致不確定、全圖無新增箱子但誤判背景、ROI 裁切丟失箱子輪廓導致漏判均保留；沒有將舊失敗換成成功。最終完整圖＋ROI 的設計使用這些開發案例修正，不是 held-out 正確率評估。`perception-readonly` 是保存影像的模型診斷，不算新 ROS 相機或致動。

每回僅觸發一次，靜態場景推論時保持停止，轉動由回授追蹤而不是固定時間。原工作台與 AutoCtrl 弧線右彎不變；本回生成的是獨立結果頁，尚未接工作台自動入口。

## 來源與重現

本分支從已有未提交整合修改的工作目錄建立，`dirty-before-test.txt` 保留測試前盤點（含本輪新檔）。不宣稱 base commit 包含完整執行來源；[source/](source/) 凍結所有本地 Python 模組、必要腳本、model.toml、uv.lock、pyproject 及 AutoCtrl 移植來源紀錄，hash 見 [source-hashes.json](source-hashes.json)。各 run 保留自身來源 hash；早期不同版本不可冒充最終同版結果。

原始現用工作目錄執行命令見操作文件。若乾淨 checkout 缺少既有未提交整合模組，使用封存來源重現：

```bash
cd /home/nvidia/JenLLM
uv sync --project docs/evidence/vision-turn-demo-v1/source --frozen
source /opt/ros/jazzy/setup.bash
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export PYTHONPATH="$PWD/docs/evidence/vision-turn-demo-v1/source/src:${PYTHONPATH:-}"
docs/evidence/vision-turn-demo-v1/source/.venv/bin/python -m jenllm.vision_turn_demo \
  --model-config "$PWD/docs/evidence/vision-turn-demo-v1/source/configs/model.toml" \
  --scenario obstacle --output "$PWD/runs/vision-turn-replay" --enable-sim-motion
```

需要既有 uv 環境、本機模型及固定 Isaac／USD 資產。Domain 214 必須沒有其他工作；這份封存重現命令尚未另外執行，不把來源保存當作獨立重現通過。
