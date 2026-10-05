# Skill 選擇未見資料集 v1

此目錄定義正式自然語言Skill評估的資料建立與凍結流程。現有40句資料已參與系統開發，只能作先導與回歸；不得再用它估計修正後系統的泛化表現。

2026-10-02已收到20筆跨模型語句，四類指定意圖各5筆，初步重複檢查通過；外部AI標註、兩筆契約仲裁、凍結資料與一次主要評測均已保存於[證據包](../../docs/evidence/skill-selection-heldout-v1/README.md)。標註來源的確切模型版本及盲化狀態未驗證，不能稱獨立人工盲測。下列模板維持原樣，後續修正須另建v2未見資料。

## 建立流程

1. 在不查看原40句逐句內容的前提下，由未參與目標模型提示詞與歧義防護開發的來源，依`scenario-cards.json`撰寫自然語言要求。可由另一個AI模型使用`generator-prompt.md`填寫已平衡且順序打散的20題`author-packet.csv`；`assigned_intent`是給撰寫來源的任務意圖，不是受測模型答案。
2. 使用`prepare-heldout`從作者檔產生不含`assigned_intent`的標註表。另一位標註者只根據該表的自然語句，獨立標註預期Skill、參數與理由。多個導航目的地以`|`分隔；分歧先保存，再由第三方或預先指定仲裁者處理。
3. 去除與原40句完全相同或僅替換標點的案例；語意相近案例不因模型可能答錯而刪除。
4. 使用下列命令檢查作者與標註者分離、類別平衡、目的地及重複內容，產生唯讀用途的`cases.json`與`dataset-manifest.json`。輸出已存在時工具會拒絕覆寫；修改資料必須建立新版本。

```bash
mkdir -p /tmp/skill-selection-heldout-v1-freeze
# 撰寫者填妥author-packet.csv後，由研究者建立盲化標註表：
UV_CACHE_DIR=/tmp/jenai-uv-cache uv run jenllm prepare-heldout \
  /path/to/completed-author-packet.csv \
  --output /tmp/skill-selection-heldout-v1-freeze/annotation.csv
# 另一位人員填妥annotation.csv後執行：
UV_CACHE_DIR=/tmp/jenai-uv-cache uv run jenllm freeze-heldout \
  /path/to/completed-author-packet.csv \
  --output /tmp/skill-selection-heldout-v1-freeze
```

成功時，將整個凍結目錄原樣保存至證據目錄，再以`cases.json`執行既有`skill-study`。模型digest、提示詞與Skill schema由評估run另行保存，不能回填後改動凍結案例。
5. 凍結後只執行一次主要評估。若看過結果後修正系統，原v1結果保留，修正後只能在新v2未見資料上作主要比較。

資料集平衡`navigate`、`status`、`cancel`與`clarify`四種Skill，並跨類別涵蓋同義改寫、口語省略、多目的地、未知目標、歧義與不支援底層控制要求。正式數量在收集前依可取得標註資源固定；不預先把100或200句寫成既定需求。

`author-template.csv`與`annotation-template.csv`目前只有欄位；`author-packet.csv`只有題目分配，不含自然語句或結果；`scenario-cards.json`只描述應覆蓋的語意現象。這些是收集工具，不是已完成資料集。標註者只可收到`case_id`與`instruction`，不可看到`assigned_intent`。撰寫來源不可兼任標註者或仲裁者；`agreed`表示無須仲裁，`adjudicated`必須填入`adjudicator_id`。

若使用另一個AI模型產生語句，`author_id`必須記錄模型名稱與版本，並保存原始輸出。此資料只能稱為「跨模型合成未見資料」，可檢查目標模型是否只記住開發句型，但不能代表一般人類使用者的語言分布。研究者可在不查看目標模型預測的前提下擔任盲化標註者；角色限制及生成提示雜湊會寫入凍結清單。

## 收斂條件

- 四種Skill案例數相同且皆非零。
- 每筆案例均有合法現象、最終標籤與理由；導航參數只能使用已登錄的`A點`與`B點`。
- 正規化後不得與開發集或保留集內其他案例完全相同；語意相近案例仍保留。
- 凍結後主要評估只執行一次。看到結果後的修改只能列為回歸，下一次主要比較必須使用新版未見資料。
