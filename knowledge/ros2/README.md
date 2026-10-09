# ROS 2 知識庫

2026-10-05首版：12張本專案自行撰寫的中文摘要卡，11張Humble及1張Jazzy topic卡；不是完整ROS文件鏡像。官方來源與查核內容見[研究筆記](../../docs/research/ros-knowledge-vision-implementation-20261005.md)。概觀卡來源為[Humble概念索引](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Concepts.rst)。

`cards.json`為離線檢索語料，使用BM25與中文二字切詞，不需嵌入服務、API金鑰或向量資料庫。先依distro篩選，再檢索；命中內容仍可能只涵蓋問題的一部分。模型整理回答不等於內容經自動事實驗證。

每卡格式：`id/title/distros/keywords/text/url`。id唯一、distros只允許humble／jazzy、url為https、內容與關鍵字非空。新增內容時先核對對應版本的官方來源，摘要用自己的文字撰寫，並更新研究來源／查核日期。可複製cards.json加入設備SOP後以`--corpus /absolute/path/cards.json`指定；設備經驗與官方說明應分卡且明列來源，勿放密碼或完整環境變數。

操作時保存整份語料snapshot及SHA256，讓之後資料擴充不改變歷史run。官方分支URL會更新；本次中文摘要以本地hash固定，沒有把URL宣稱為永遠不變的官方原文版本。
