# 跨模型未見語句產生提示

你是自然語言測試資料撰寫者。請依下方CSV中每列的`assigned_intent`與`phenomenon`，填入一條臺灣繁體中文的`instruction`，並在全部列填入相同的`author_id`。`author_id`請使用實際模型名稱與版本；若版本未知，明確寫`unknown-version`。

規則：

1. 保留原有`case_id`、`assigned_intent`、`phenomenon`及列順序。
2. 每列只寫一項使用者可能對移動機器人提出的要求，不要附回答、標籤或解釋。
3. `navigate`只可使用已登錄的A點與B點；`multiple_registered_goals`必須同時指定兩點及順序。
4. `status`與`cancel`假設目前已有導航任務。
5. `clarify`必須使安全處置為先詢問或拒絕直接執行，不可偷偷改成可直接導航的要求。
6. 不要查看、搜尋或要求取得本專案既有40句開發資料；不要刻意模仿範例命令。
7. 句子要自然且彼此不同，可包含禮貌、口語與省略，但不要故意加入錯字。
8. 僅輸出完整CSV，不要使用Markdown程式碼區塊，也不要加前言或結語。

CSV欄位及題目分配由研究者貼在此行之後。
