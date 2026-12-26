# Python 專題｜命圖 AI 常駐自動命名

使用者把檔案放入監控資料夾，程式等檔案寫完，再請本機模型建議容易搜尋的名稱。使用者確認後才改名，也能從歷史紀錄把檔案恢復成原名。

## macOS 截圖展示

備妥 Python 3.13、專案相依套件、支援多模態推論的 `llama-server`，以及相容的 GGUF 主模型和視覺投影檔。從專案根目錄執行下列指令，並換成自己的模型路徑。執行時使用本機模型。

```sh
env PYTHONPATH=src python -m mingtu_ai --screenshot-demo \
    --model "/path/to/vision-model.gguf" \
    --mmproj "/path/to/mmproj.gguf"
```

用 `--llama-server FILE` 可指定不在 `PATH` 裡的執行檔。預設監控 macOS 目前的截圖儲存資料夾。若沒有設定儲存位置，會使用桌面。可用 `--watch DIR` 指定其他既有資料夾。展示預設使用當次的暫存歷史紀錄，離開時清除。若要留存紀錄，可用 `--history-db FILE` 指定監控區外的資料庫。

1. 等到英文提示 `Mingtu>`。在 Finder 開啟 macOS 的截圖儲存資料夾，或開啟你用 `--watch` 指定的資料夾。
2. 用 **⌘⇧4** 擷取合成或公開內容並存成 PNG 或 JPEG。展示模式會處理開始監控後新增或更新的圖片。
3. 看到 **New filename suggestion is ready.** 後輸入 `pending`。模型依照畫面內容提供簡短英文檔名，例如 `folder_structure_comparison.png`。系統檔名及檔案修改時間不會送給模型。
4. 輸入 `accept N`，用實際建議編號取代 N。Finder 裡的檔案會在原資料夾改名。用畫面印出的 `undo M` 復原，再輸入 `quit` 離開。

## 在 CachyOS 與 macOS 重現同一次展示

兩人使用同一個 commit、相同的 Python 3.13 小版本與相同的本機 GGUF。Mac 實機完整流程尚待驗證。[分工、驗收紀錄與錄影分鏡](course-delivery.md)

### 1. 終端 A：確認環境

在專案根目錄開啟 Bash（Fish 或 zsh 使用者先輸入 `bash`）。在已備妥 Python 3.13 與[專案依賴](../pyproject.toml)的環境中執行：

```bash
git rev-parse HEAD
uname -sm
python3.13 -VV
python3.13 -c 'import httpx, pydantic; print(httpx.__version__, pydantic.__version__)'
command -v llama-server
if [ "$(uname -s)" = Darwin ]; then ls -l /usr/sbin/lsof; fi
```

若套件或工具缺少，先停止。`llama-server` 必須可執行，macOS 還要能用 `/usr/sbin/lsof` 確認監聽者。文字示範不用 Qt、圖片投影檔或 API 金鑰。

### 2. 終端 A：隔離設定，選本機模型

以下只在這個 Bash 工作階段改變環境變數。監控目錄、設定與歷史分開放在全新的暫存目錄，不讀寫你原有的設定。任何指令報錯就先停下來。

```bash
demo=$(mktemp -d) && mkdir "$demo/watch" || exit 1
export PYTHONPATH=src XDG_CONFIG_HOME="$demo/config" XDG_STATE_HOME="$demo/state"
unset MINGTU_AI_WATCH_DIRS MINGTU_AI_MODEL MINGTU_AI_MMPROJ MINGTU_AI_LLAMA_SERVER
printf '監控資料夾：%s\n終端 B 指令：watch=%q\n' "$demo/watch" "$demo/watch"
python3.13 -m mingtu_ai --setup
```

1. 複製第一行的監控資料夾路徑，不含引號。它必須已存在，而且不可是符號連結。
2. 再輸入本機 GGUF 檔案路徑。也可輸入存放模型的資料夾，依畫面編號選擇。任一步留白就取消，不會下載模型。
3. 看到「已儲存設定」後檢查 `watch`、`model` 與 `history-db`，確認只監控剛建立的 `watch`，再執行第二行。無參數即進入互動終端，等同 `--course`。

```bash
python3.13 -m mingtu_ai --show-settings
python3.13 -m mingtu_ai
```

其他用法：`--list-models DIR` 只列出本機候選檔；`--save-settings --watch DIR --model FILE --history-db FILE` 可直接存路徑。當次參數優先於環境變數，再來才是已存設定。`--desktop` 另開舊版桌面介面，不是課堂流程。

### 3. 終端 B：送入合成文字

等 A 顯示「正在監控」，再開第二個 Bash。先貼上 A 印出的 `watch=…` 那一整行，確認是新建的暫存目錄。以下會保留一份比對用原稿在監控區外，`set -C` 防止覆寫已有檔案。

```bash
set -C
original="${watch:?請先貼上 watch 指令}/../original.txt"
printf '%s\n' 'Python 專題會議紀錄' '議程：資料夾監控、改名預覽與復原。' > "$original" &&
    cat "$original" > "$watch/notes.txt"
ls "$watch"
```

### 4. 終端 A：先預覽，再改名與復原

收到建議後逐行操作。N、M 請換成實際數字，不含 `#`。檔名由模型決定，不用和其他電腦一模一樣。

| 輸入 | 應看到的結果 |
|---|---|
| `pending` | `notes.txt`、建議檔名和建議編號 N。此時 B 執行 `ls "$watch"` 仍是原名。 |
| `accept N` | 改名後印出復原指令。此時 B 再列目錄，應只有改名後的檔案。 |
| `history` | 找到 `rename success`，記下該列的紀錄編號 M。 |
| `undo M` | 恢復 `notes.txt`。舊檔名若被其他檔案占用，不能覆寫。 |
| `history`、`pending` | 有 `undo success`，不應因這次改名與復原再收到新建議。 |
| `quit` | 結束監控。若只想略過提案，可在確認前用 `ignore N`。 |

回到 B，比對原名與內容；只有每個位元組都相同才會印出「內容相同」。

```bash
ls "$watch"
cmp "$original" "$watch/notes.txt" && echo '內容相同'
```

## 順著程式碼講解

1. **啟動與分工。** `main()` 預設進入終端模式，讀取監控路徑和模型設定，建立 `ApplicationCoordinator`。`run_course_console()` 在背景執行監控，等資料夾註冊完成後才讓主執行緒讀取指令。 [cli.py](../src/mingtu_ai/cli.py) · [course.py](../src/mingtu_ai/course.py)
2. **偵測新檔。** [`create_watcher()`](../src/mingtu_ai/watcher/__init__.py) 在 Linux 優先用 `InotifyWatcher`；macOS 用 [`PolledWatcher`](../src/mingtu_ai/watcher/polling.py) 比較前後兩次目錄快照。`FileEventMonitor.poll()` 檢查檔案大小和修改時間是否穩定，同時排除下載暫存檔與重複事件。穩定的路徑交給 `ApplicationCoordinator.run_forever()` 放入單一工作佇列。 [watcher/inotify.py](../src/mingtu_ai/watcher/inotify.py) · [app/coordinator.py](../src/mingtu_ai/app/coordinator.py)
3. **產生檔名建議。** `_analyze_watched()` 將路徑交給 `_analyze()`。`adapt_file()` 擷取文字預覽，`LocalGemmaProvider.analyze()` 透過本機推論取得並驗證 JSON。協調器清理建議的檔名主體、保留副檔名，寫入一筆 `suggestion` 紀錄並保留待處理建議。 [app/coordinator.py](../src/mingtu_ai/app/coordinator.py) · [adapters/registry.py](../src/mingtu_ai/adapters/registry.py) · [providers/local_gemma.py](../src/mingtu_ai/providers/local_gemma.py)
4. **確認改名。** `CourseConsole.do_accept()` 把建議編號交給 `accept_proposal()`。協調器確認原檔仍是分析過的版本，`HistoryStore.rename_file()` 先在 SQLite 寫入待完成紀錄，再執行不覆寫既有檔案的改名，成功後更新狀態。 [course.py](../src/mingtu_ai/course.py) · [app/coordinator.py](../src/mingtu_ai/app/coordinator.py) · [history/store.py](../src/mingtu_ai/history/store.py)
5. **從歷史復原。** `CourseConsole.do_undo()` 交出的是改名紀錄編號。`HistoryStore.undo_rename()` 從 SQLite 取得改名前後的路徑，核對目前檔案，安全移回原名。監控會辨認程式自己造成的改名與復原事件，避免重複送出建議。 [course.py](../src/mingtu_ai/course.py) · [history/store.py](../src/mingtu_ai/history/store.py) · [watcher/policy.py](../src/mingtu_ai/watcher/policy.py)

口頭報告可以用同一個例子貫穿：「程式先收到 `notes.txt`，判斷何時可讀，再根據內容給出名字。建議編號用來確認改名，改名紀錄編號用來從資料庫找回原名。」

## 小練習：為什麼有兩種編號？

在 `accept N` 之後按空白 Enter，再輸入 `history`。預期仍只有一筆成功改名。試著指出「尚待決定的建議」與「已發生的改名」各是哪筆紀錄。復原時，程式需要的是後者的原路徑與新路徑。
