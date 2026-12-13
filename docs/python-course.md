# Python 專題｜命圖 AI 常駐自動命名

使用者把檔案放入監控資料夾，程式等檔案寫完，再請本機模型建議容易搜尋的名稱。使用者確認後才改名，也能從歷史紀錄把檔案恢復成原名。

## Linux 展示

使用 Python 3.13、已安裝的 `llama-server` 和相容的本機 GGUF 模型。文字檔可以直接測試。 [Linux 快速開始](../README.zh-TW.md#linux-快速開始)

在專案根目錄以 Fish 啟動專題模式。替換下面的模型路徑。SQLite 放在監控資料夾外面，避免資料庫的寫入也被當成新檔案。

```fish
set -l demo_dir (mktemp -d)
mkdir "$demo_dir/watch"
env PYTHONPATH=src python -m mingtu_ai --course \
    --model "/path/to/model.gguf" \
    --watch "$demo_dir/watch" --history-db "$demo_dir/history.sqlite3"
```

看到「正在監控」後，開第二個終端，把下方的資料夾換成剛顯示的路徑，再建立合成測試檔。

```fish
set -l watch_dir "/替換成剛顯示的監控資料夾"
printf '%s\n' 'Python 專題會議紀錄' '議程：資料夾監控、改名預覽與復原。' > "$watch_dir/notes.txt"
ls "$watch_dir"
```

回到專題模式的終端。出現新建議通知後，逐步輸入下列指令。編號以畫面顯示為準。

| 指令 | 展示時確認的結果 |
|---|---|
| `pending` | 顯示原檔名、建議檔名和建議編號。第二個終端仍看得到 `notes.txt`。 |
| `accept 1` | 確認第 1 筆建議。檔案改名，畫面會印出對應的復原指令。 |
| `history` | 找到 `rename success` 及它的紀錄編號。 |
| `undo 2` | 如果改名紀錄是第 2 筆，這個指令會恢復 `notes.txt`。 |
| `history` | 顯示 `undo success`。再用 `ls` 確認原名已出現。 |
| `quit` | 停止監控並關閉程式。 |

可以用 `ignore 建議編號` 放棄建議。`pending` 顯示目前程序中還能確認的建議。`history` 顯示 SQLite 保存的事件紀錄，包括原本提出建議以及後續的改名和復原。

## 列出和儲存本機設定

用 --list-models DIR 列出已有的 GGUF（不下載）。用 --save-settings 搭配
--watch DIR、--model FILE 或 --history-db FILE 儲存，--show-settings 確認值。
之後 --course 可以直接使用設定，或用當次參數覆蓋。優先順序為當次參數、
環境變數、已存設定。專題模式不會在沒指定資料夾時自行監控整個圖片目錄。

## 順著程式碼講解

1. **啟動與分工。** `main()` 讀取 `--course`、監控路徑和模型設定，建立 `ApplicationCoordinator`。`run_course_console()` 在背景執行監控，等資料夾註冊完成後才讓主執行緒讀取指令。 [cli.py](../src/mingtu_ai/cli.py) · [course.py](../src/mingtu_ai/course.py)
2. **偵測新檔。** `InotifyWatcher.read_events()` 接收 Linux 的檔案事件。`FileEventMonitor.poll()` 檢查檔案大小和修改時間是否穩定，同時排除下載暫存檔與重複事件。穩定的路徑交給 `ApplicationCoordinator.run_forever()` 放入單一工作佇列。 [watcher/inotify.py](../src/mingtu_ai/watcher/inotify.py) · [app/coordinator.py](../src/mingtu_ai/app/coordinator.py)
3. **產生檔名建議。** `_analyze_watched()` 將路徑交給 `_analyze()`。`adapt_file()` 擷取文字預覽，`LocalGemmaProvider.analyze()` 透過本機推論取得並驗證 JSON。協調器清理建議的檔名主體、保留副檔名，寫入一筆 `suggestion` 紀錄並保留待處理建議。 [app/coordinator.py](../src/mingtu_ai/app/coordinator.py) · [adapters/registry.py](../src/mingtu_ai/adapters/registry.py) · [providers/local_gemma.py](../src/mingtu_ai/providers/local_gemma.py)
4. **確認改名。** `CourseConsole.do_accept()` 把建議編號交給 `accept_proposal()`。協調器確認原檔仍是分析過的版本，`HistoryStore.rename_file()` 先在 SQLite 寫入待完成紀錄，再執行不覆寫既有檔案的改名，成功後更新狀態。 [course.py](../src/mingtu_ai/course.py) · [app/coordinator.py](../src/mingtu_ai/app/coordinator.py) · [history/store.py](../src/mingtu_ai/history/store.py)
5. **從歷史復原。** `CourseConsole.do_undo()` 交出的是改名紀錄編號。`HistoryStore.undo_rename()` 從 SQLite 取得改名前後的路徑，核對目前檔案，安全移回原名。監控會辨認程式自己造成的改名與復原事件，避免重複送出建議。 [course.py](../src/mingtu_ai/course.py) · [history/store.py](../src/mingtu_ai/history/store.py) · [watcher/policy.py](../src/mingtu_ai/watcher/policy.py)

口頭報告可以用同一個例子貫穿：「程式先收到 `notes.txt`，判斷何時可讀，再根據內容給出名字。建議編號用來確認改名，改名紀錄編號用來從資料庫找回原名。」

## macOS 驗收與跨平台分工

專題終端使用 Python 標準函式庫，透過協調器查閱建議、改名及復原。後續平台可以共用終端指令、資料模型、工作佇列和 SQLite 歷史。 [Python `cmd` 文件](https://docs.python.org/3.13/library/cmd.html)

| 要接入的功能 | 現有入口 |
|---|---|
| 監控資料夾 | Linux 保留 inotify；macOS 用既有的輪詢監控，定期比較同一資料夾兩次看到的檔案。兩者共用穩定性檢查、去重和改名／復原過濾。 |
| 安全改名和復原 | `naming/files.py` 的 `rename_noreplace()`。各平台都要驗證目標存在時能保護既有檔案。 |
| 本機推論和檔案處理 | `LlamaServerRuntime` 管理伺服器和連線，`adapt_file()` 負責讀取預覽。Windows 和 macOS 須補上平台適用的連線所有權驗證，以及部分外部工具的安全檔案存取方式。 |

每個平台用同一個文字檔驗收「偵測、建議、確認改名、復原」，再擴大到圖片、PDF 與其他格式。

小練習：預覽後按 accept，再按 undo。確認原檔名恢復、內容不變，而且沒有出現第二筆命名建議。改動後的 macOS 實機結果須和 Linux 分開記錄。
