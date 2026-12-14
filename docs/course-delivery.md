# 命圖 AI｜課堂交付與錄影

交付的是用 Python 操作的本地檔案命名 CLI。CachyOS 和同學的 macOS 必須用同一個 Git 提交、相同 Python 3.13 版本、同一批合成文字檔跑完。Windows 和舊版 Qt 桌面介面不列入課堂驗收；現有 Windows CI 保留。不要用真實下載檔、個資、憑證或模型快取畫面錄影。

## 功能分工

以下路徑相對於 [src/mingtu_ai](../src/mingtu_ai/)。開工前由組員各自認領一列，在 PR 記下姓名與交叉審查人。每位負責人同時講解自己維護的功能。

| 負責人 | 維護範圍 | 交接與驗收 |
|---|---|---|
| A：終端與設定 | `cli.py`、`course.py`、`desktop_paths.py` | `--setup` 選監控目錄和本機模型，重開不必再輸入。終端只把指令交給協調器；空白 Enter 不重做上一步。 |
| B：模型與命名 | `adapters/registry.py`、`runtime/llama_server.py`、`providers/local_gemma.py`、`naming/prompt.py`、`naming/sanitize.py` | 從文字預覽產生結構化建議，保留副檔名，不直接改檔。模型不可用時說明原因，原檔不動。 |
| C：監控、改名與復原 | `watcher/`、`app/coordinator.py`、`naming/files.py`、`history/store.py` | 兩平台共用協調器；每份新檔只出現一筆建議，確認後才改名，復原不覆寫他人檔案。 |

## 錄影前驗收

1. 在兩台電腦各跑一次[隔離操作流程](python-course.md)。A 展示設定，B 核對本機推論，C 比對復原內容。若設定或模型失敗，記下錯誤，不要把手動改名當成成功。
2. 在原本的終端 A 用下面的[歷史紀錄測試](../tests/test_history.py)驗證兩個衝突案例：目的檔被占用時加編號、復原時原名被占用就拒絕。測試自己建立暫存檔，不用個人的下載資料夾。
3. 在 PR 貼上以下紀錄。只有兩邊都取得實機結果後才剪成跨平台成功案例；尚未取得 Mac 實測。

```bash
PYTHONPATH=src:tests python3.13 -m unittest -v \
    test_history.HistoryStoreTests.test_rename_adds_suffix_and_never_overwrites \
    test_history.HistoryStoreTests.test_undo_conflict_does_not_overwrite_and_is_recorded
```

| 實機 | 提交、OS 版本／架構、Python、GGUF | 設定與建議 | 確認、復原與 cmp | 兩項衝突測試 | 證據或阻礙 |
|---|---|---|---|---|---|
| CachyOS | 待填 | 待填 | 待填 | 待填 | 待填 |
| macOS | 待填 | 待填 | 待填 | 待填 | 待填 |

## 影片 A：Demo（5:00）

| 時間 | 畫面／台詞提示 |
|---|---|
| 0:00–0:30 | 說明痛點：檔名難找；由本機模型提名，只有使用者確認才真的改名。 |
| 0:30–1:15 | CachyOS 執行 `--setup`，輸入臨時監控資料夾與模型資料夾，選一個本地模型。 |
| 1:15–3:00 | 放入 `notes.txt`、預覽建議、確認改名、查 SQLite 歷史、復原並比對內容。 |
| 3:00–4:15 | Mac 用相同提交跑同一流程。未在 Mac 實跑前，保留這段，不用 Linux 畫面代替。 |
| 4:15–5:00 | 顯示同名不覆寫的驗證，再交代不需把文件送往雲端。 |

## 影片 B：程式碼講解（10:00）

| 時間 | 負責模組／要講的重點 |
|---|---|
| 0:00–3:00 | CLI：從 `main()` 到 `CourseConsole`。設定如何儲存、如何轉交 `accept`、如何讓同一條命令不會因空白 Enter 被重跑。 |
| 3:00–6:00 | 模型：從新檔的文字預覽到本機模型 JSON，再到經過驗證的檔名建議。只展示實際會跑的路徑。 |
| 6:00–9:15 | 檔案：Linux inotify／macOS 輪詢如何共用後段，SQLite 怎麼記成功改名，復原前如何檢查路徑和檔案身分。 |
| 9:15–10:00 | 跟著 `notes.txt` 再指一次入口、資料與輸出，最後秀實際測試結果與尚未支援的範圍。 |

剪輯檢核：兩支影片分開輸出，片頭片尾計入 5:00 與 10:00。遮住個人路徑，保留命令、編號、原檔名和比對結果；跳過模型等待時間時標示快轉。
