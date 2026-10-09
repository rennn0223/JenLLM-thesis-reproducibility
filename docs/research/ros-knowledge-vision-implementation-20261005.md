# ROS 2 知識檢索、MCP 與單張視覺功能：官方來源查核

查核日期：2026-10-05（Asia/Taipei）。本文件是來源研究與實作建議，不代表程式已完成、模型已執行或 Isaac Sim／實車已驗收。僅查閱公開官方文件與唯讀本地設定；未操作設備。

## 實作方向

保留 AutoCtrl 動作與 JenLLM Nav2 的既有邊界，新增兩個唯讀能力：ROS 2 知識查詢及相機單張描述。MCP 是接入這兩個能力的協定，不需再造一個會決策的 MCP Agent。知識檢索回傳來源、版本與命中片段；回答階段不能把文件描述寫成現場系統事實。視覺回傳影像來源、擷取時間、hash、模型與描述，不取得車輛動作權。

## ROS 2 官方來源與版本

車端盤點目前是 Humble；知識庫先以 `humble` 為明確預設，另可逐步加入 `jazzy`，檢索前依發行版篩選。共通概念不代表套件 API 或參數跨版本一致。不使用 Rolling 網頁回答指定 Humble 的操作細節。

本次 `docs.ros.org` 的部分直接網頁受到 Anubis 防爬阻擋，因此內容查核使用官方 `ros2/ros2_documentation` 的 Humble／Jazzy 分支。這是同一官方文件的原始來源，不是繞過登入或使用第三方教學。分支 URL 仍會變動；正式收錄應保存檢索日期、原始來源、內容 hash，必要時固定來源 commit。

## 建議的 10 張中文知識卡

以下摘要由本專案自行撰寫，可作為小型離線知識庫的起始材料，不宣稱是完整 ROS 2 文件。每張建議保存 `id/title/text/keywords/ros_distro/source_url/checked_on`，並記錄實際內容 hash。查詢超出卡片範圍時回傳資料不足，不自動猜測。

### 1. 節點與 graph：`ros2-nodes`

節點是具有明確責任的 ROS 2 元件，一個可執行程式可以包含多個節點。`ros2 node list` 查看目前發現的節點；`ros2 node info /節點名稱` 查看其 publisher、subscriber、service 與 action 關係。節點可見不代表導航或實車任務已成功。

關鍵字：node、節點、graph、查節點。版本：Humble。

來源：[官方 Nodes 教學原始文件](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Tutorials/Beginner-CLI-Tools/Understanding-ROS2-Nodes/Understanding-ROS2-Nodes.rst)。

### 2. Topic 檢查：`ros2-topics`

Topic 使用發布／訂閱模式傳遞資料。`ros2 topic list -t` 查看名稱與型別；`ros2 topic info /名稱 --verbose` 查看端點及 QoS；`ros2 topic echo /名稱` 觀察收到的訊息。Topic 在清單中不代表有新鮮資料，還需確認實際 publisher、subscriber 與接收紀錄。

關鍵字：topic、主題、echo、info、沒資料。版本：Humble。

來源：[官方 Topics 教學原始文件](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Tutorials/Beginner-CLI-Tools/Understanding-ROS2-Topics/Understanding-ROS2-Topics.rst)。另核對 [Jazzy 同題教學](https://raw.githubusercontent.com/ros2/ros2_documentation/jazzy/source/Tutorials/Beginner-CLI-Tools/Understanding-ROS2-Topics/Understanding-ROS2-Topics.rst)，本卡仍保留 Humble 標記。

### 3. Service 請求與回應：`ros2-services`

Service 使用請求／回應模式，與持續串流的 topic 不同。`ros2 service list -t` 查看名稱和型別；`ros2 service type /名稱` 查單一服務型別；執行前用 `ros2 interface show 套件/srv/型別` 檢查欄位。知識功能只解說命令，不代使用者呼叫可能改變設備的 service。

關鍵字：service、服務、request、response。版本：Humble。

來源：[官方 Services 教學原始文件](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Tutorials/Beginner-CLI-Tools/Understanding-ROS2-Services/Understanding-ROS2-Services.rst)。

### 4. Action 與長任務：`ros2-actions`

Action 適合較長任務，包含 goal、feedback 與 result，支援取消。`ros2 action list -t` 找名稱和型別；`ros2 action info /名稱` 查 client/server。Goal 受理、取消受理及任務終態是不同事件；不同 server 收到新 goal 時也可能採取不同策略。

關鍵字：action、goal、feedback、cancel、長任務。版本：Humble。

來源：[官方 Actions 教學原始文件](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Tutorials/Beginner-CLI-Tools/Understanding-ROS2-Actions/Understanding-ROS2-Actions.rst)。

### 5. QoS 為何收不到資料：`ros2-qos`

相同 topic 與型別仍可能因 QoS 不相容而收不到訊息。Best effort publisher 無法滿足要求 reliable 的 subscriber；reliable publisher 可服務 best effort subscriber。感測資料常使用 best effort 與小佇列以取得較新的樣本。先檢查端點 QoS，不能把 echo 無輸出直接判成感測器故障。

關鍵字：QoS、reliable、best effort、sensor、相機沒資料。版本：Humble。

來源：[官方 QoS 文件原始來源](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)。

### 6. TF 座標轉換：`ros2-tf`

tf2 保存隨時間變化的座標框架關係，供查詢不同 frame 間的轉換。位置與方向必須連同來源 frame 及時間理解，不能直接比較 map 座標和 odom 座標。單張影像的左右描述也不能直接替代物件在 map 中的位置。

關鍵字：TF、tf2、frame、map、odom、base_link。版本：Humble。

來源：[官方 tf2 概念原始文件](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Concepts/Intermediate/About-Tf2.rst)。

### 7. 模擬時間：`ros2-sim-time`

節點啟用 `use_sim_time` 後使用 ROS 時間來源，通常來自 `/clock`；尚未收到時鐘時可能為零。模擬時間可以暫停或倒退，不能和作業系統時間直接相減。外部呼叫逾時與接收等待可另用 monotonic 時鐘，以免模擬暫停後永久等待。

關鍵字：use_sim_time、clock、時間戳、Isaac Sim、時間為零。版本：ROS 2 共通概念；實際 node 參數仍須核對。

來源：[ROS 2 官方 Clock and Time 設計](https://raw.githubusercontent.com/ros2/design/gh-pages/articles/130_ros_time.md)。Monotonic 等待策略是本專案建議，不是對 Isaac Sim 已完成驗證的敘述。

### 8. Domain 與發現：`ros2-domain`

一般 DDS ROS 2 節點使用相同 domain 才能互相發現；預設 domain 為 0。檢查 `ROS_DOMAIN_ID` 可排查環境分離，但相同 domain 並不保證網路、QoS 或 bridge 設定正確。跨網域 bridge 是另外的拓撲，不能只憑 SSH 連線或 topic 清單判定成功。

關鍵字：ROS_DOMAIN_ID、DDS、發現、跨主機。版本：Humble。

來源：[官方 Domain ID 概念原始文件](https://raw.githubusercontent.com/ros2/ros2_documentation/humble/source/Concepts/Intermediate/About-Domain-ID.rst)。Bridge 查核要求為本專案驗證原則。

### 9. Nav2 任務取消：`nav2-cancel`

Humble BasicNavigator 的 `cancelTask()` 送出 goal cancel 請求；`isTaskComplete()` 檢查結果，`getResult()` 區分成功、失敗、取消或未知。取消呼叫回來不代表已證實車輛靜止；本專案還需檢查新鮮里程計與停止保持條件。

關鍵字：Nav2、cancelTask、取消導航、停止、UNKNOWN。版本：Nav2 Humble。

來源：[Nav2 Humble 官方 BasicNavigator 原碼](https://raw.githubusercontent.com/ros-navigation/navigation2/humble/nav2_simple_commander/nav2_simple_commander/robot_navigator.py)。停止驗證屬本專案契約，不是官方 API 自帶保證。

### 10. 相機 Image 訊息：`ros2-camera-image`

`sensor_msgs/msg/Image` 包含 header、尺寸、encoding、step 與像素資料。Header stamp 應是取得影像的時間，frame_id 應是相機光學框架；step 是一整列的 byte 數，不能假設每列沒有 padding。轉 RGB 時需依 encoding 處理色彩順序及 stride。

關鍵字：camera、Image、rgb8、bgr8、step、frame_id、相機。版本：Humble。

來源：[官方 Image.msg](https://raw.githubusercontent.com/ros2/common_interfaces/humble/sensor_msgs/msg/Image.msg)。

## MCP 的實作查核

官方 SDK main 現在以 v2 的 `MCPServer`／`Client` 示範；v1.x 是維護線，仍有 `FastMCP`／`ClientSession`／`stdio_client`。不得把兩版範例混用。若選 v1 介面，官方要求 `<2` 上界，確切版本再由 uv lock 固定；若從零採 v2，就使用 v2 文件並測完整 client/server。[SDK main](https://github.com/modelcontextprotocol/python-sdk)、[官方 v1.x README](https://raw.githubusercontent.com/modelcontextprotocol/python-sdk/v1.x/README.md)。

第一版建議本機 stdio，固定程式啟動參數。協定以 subprocess stdin/stdout 傳 JSON-RPC，stdout 不得混入日誌，日誌放 stderr。驗收要真正完成 initialize → list_tools → call_tool；直接呼叫 Python 函式不等於 MCP 串接成功。[MCP transport 規格](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)、[官方 v1 stdio client 範例](https://raw.githubusercontent.com/modelcontextprotocol/python-sdk/v1.x/examples/snippets/clients/stdio_client.py)。

建議只暴露 `search_ros_knowledge` 和 `describe_camera_snapshot`。不得暴露 arbitrary shell、任意檔案讀取或車輛動作。這是本次功能範圍建議，不是 MCP 協定強制限制。

## Ollama 單張視覺查核

Ollama vision 接受文字和影像，REST `/api/chat` 的 messages 可附 `images`，內容為 base64 影像資料；Python SDK 另支援檔案路徑或 bytes。不能只把圖片路徑放進文字 content。[Ollama 官方 Vision 文件](https://docs.ollama.com/capabilities/vision)。

本地 `configs/model.toml` 已設定 `http://127.0.0.1:11439` 與 `qwen3.6:35b`。本次研究沒有查詢該服務的模型能力，也沒有執行推理；模型名稱不能代替 capability 查核。

建議流程為：註冊相機來源 → 在期限內收取新張 → 檢查 ROS stamp 和接收 monotonic 時間 → 解碼並保存 hash → 單次 VLM 呼叫 → 回傳有限描述與不確定處。舊快取、模擬 clock 不前進、未知 encoding、超尺寸、推理逾時都應回傳明確失敗；第一版描述不能決定是否可安全行駛。

## 驗證層級

1. 本地檢索與版本篩選、無命中回覆：純軟體驗證。
2. 真實 stdio MCP 初始化及工具呼叫：協定驗證，仍非 ROS。
3. Image encoding／padding／時效反例：合成訊息測試，仍非相機。
4. 本機 Ollama 真圖片描述：真模型驗證，需保存模型標記、輸入 hash、耗時及描述。
5. Isaac Sim 發布相機圖 → ROS 接收 → VLM 描述：模擬端到端視覺驗證。沒有需要導航才能驗證的功能，避免把其他運動任務引入此次驗收。

截至本文件建立時，本研究僅完成官方來源查核；上列測試未由本研究工作執行。
