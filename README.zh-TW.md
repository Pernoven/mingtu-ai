# 命圖 AI (Mingtu AI)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue.svg)](https://www.python.org/)
[![平台](https://img.shields.io/badge/Platform-Linux%20%7C%20macOS-blue.svg)](#目前狀態)
[![CI Status](https://github.com/Pernoven/mingtu-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/Pernoven/mingtu-ai/actions/workflows/ci.yml)

> 在檔案誕生的那一刻，用你自己電腦裡的 AI 讀懂它，再給它一個以後找得到的名字。

[English README](README.md) | 繁體中文說明

命圖 AI 監控指定資料夾，由本機模型建議容易搜尋的英文檔名。預設使用 Python 互動式終端。你可以接受或忽略建議，再從歷史紀錄復原已確認的改名。

[隔離測試與程式碼導讀](docs/python-course.md) · [功能分工與 15 分鐘影片分鏡](docs/course-delivery.md)

在 macOS 可用[截圖展示模式](docs/python-course.md#macos-截圖展示)。本機視覺模型會根據畫面內容建議簡短的英文檔名，確認後在 Finder 的原資料夾即可看到新檔名。

## 工作流程示意

```text
監控資料夾收到新檔案（Linux：inotify；macOS：輪詢）
  │
  ├──► 穩定性偵測與單一佇列 (Single Worker Queue)
  │
  ├──► 本地預覽處理 (圖片 / PDF 頁面 / 文字 / 影格)
  │
  ├──► 按需啟動 llama-server (:3001) 本地多模態 AI 推論
  │
  ├──► 嚴格 JSON schema（英文檔名主體）
  │
  └──► Python 終端操作（查看、接受、忽略）
            └──► 確認改名 → SQLite 歷史 → 復原
```

## 目前狀態

課堂交付目標為 **CachyOS 與 macOS 的 Python CLI**。兩平台共用命名、確認及歷史邏輯，監控器依平台選擇。[既有 CachyOS／KDE 驗證](docs/validation/resident/validation.md)涵蓋舊版桌面流程；[PR #11](https://github.com/Pernoven/mingtu-ai/pull/11) 記錄較早版本在 Mac 實機以真模型完成改名及復原。同一提交、相同模型及 Python 3.13.18 的雙平台完整實機驗收尚待完成。舊 Qt 桌面與 Windows 不列入課堂驗收。[GitHub Actions](https://github.com/Pernoven/mingtu-ai/actions) 保留 Ubuntu、macOS、Windows 測試，請查看當前矩陣結果；CI 不等同實機驗收。

## 命名語言

JSON schema 限制 AI 產生的檔名主體只能使用 ASCII 英文字母、數字、空白與指定分隔符號（_ + # . -），以字母或數字開頭且最長 120 字元。原始副檔名保留。翻譯或音譯仍可能不準確，接受建議前務必核對。

## 快速開始

### 準備 Python 3.13

在專案根目錄啟用 Python 3.13 環境。課堂驗收兩台電腦均使用 **Python 3.13.18**；專案套件及 CI 規定為 Python 3.13.x。先確認當前 interpreter，別假設 `python` 已指向指定版本。由 source checkout 執行不需編譯 Qt。

```sh
python -VV
```

若缺少依賴，在該環境執行下列指令（會下載套件）。打包測試另需 `setuptools>=77`。

```sh
python -m pip install 'httpx>=0.28,<1' 'pydantic>=2.12,<3' 'setuptools>=77'
env PYTHONPATH=src python -m mingtu_ai --help
env PYTHONPATH=src python -m unittest discover -s tests -v
```

真正推論另需相容且可執行的 `llama-server` 與本機 GGUF。若圖片模型需要 projector，請備妥對應的 `--mmproj`。課堂文字流程不需 Qt、projector、API key 或雲端服務，程式不會自動下載模型。

### 啟動互動終端（CachyOS 與 macOS）

請先備妥相容的本機 GGUF，確認 `PATH` 找得到 `llama-server`，或用 `--llama-server FILE` 指定執行檔。選已存在且不是符號連結的空測試資料夾，不要放入私人檔案。以下設定會保存至一般使用者設定；若你已有命圖 AI 設定，或只想測試且保留原設定，請用[隔離設定及歷史的操作步驟](docs/python-course.md)。受管理的伺服器需要空閒的 3001 連接埠，請勿同時啟動其他命圖 AI 推論工作階段。

```sh
env PYTHONPATH=src python -m mingtu_ai --setup
```

依序輸入監控資料夾和 GGUF 檔案。若第二步輸入模型資料夾，請再選編號；projector 不列為主模型候選。留白會取消且不更改設定，不會自動下載。

確認已儲存設定後，檢查實際生效的路徑：

```sh
env PYTHONPATH=src python -m mingtu_ai --show-settings
```

路徑正確後，啟動課堂互動終端：

```sh
env PYTHONPATH=src python -m mingtu_ai --course
```

不加 `--course` 也會進入互動終端。

路徑設定優先順序為當次指令參數、適用的 `MINGTU_AI_*` 環境變數、已存設定。歷史資料庫必須位於監控資料夾以外。`--save-settings --clear-mmproj` 可清除已存 projector 路徑，不刪檔（環境變數仍可能覆蓋）。`--mmproj-offload auto|gpu|cpu` 只設定當次圖片編碼方式，不改變語言模型 GPU 層數。

監控啟動後才放入合成文字檔，依序輸入 `pending`、`accept N`、`history`、`undo M`、`quit`。N 是建議編號，M 是成功改名的紀錄編號。`ignore N` 可略過建議，空白 Enter 不會重做上一個指令。

### 選用範例：單次分析合成文字檔

準備已安裝的 `llama-server` 和相容的本機 GGUF 模型，把範例的模型路徑換成自己的路徑。分析截圖時，若模型需要 projector，可另外傳入 `--mmproj`。 [llama.cpp 官方伺服器文件](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [Google 官方 Gemma GGUF](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf)

用 `--mmproj-offload auto|gpu|cpu` 選擇本次圖片編碼方式。搭配同一組模型與 projector 執行 `--doctor`，可查看裝置清單、預計使用的顯卡及選擇原因。詳見[圖片編碼與 GPU 選擇](docs/operations.md#圖片編碼與-gpu-選擇)。

結束其他命圖 AI 工作階段後，在 Bash 執行此區塊。子 Shell 使用新的暫存設定、歷史紀錄及測試檔，不會變更原設定。將 `/path/to/model.gguf` 換成本機模型路徑。確認 `PATH` 找得到伺服器執行檔（或在兩個指令加上 `--llama-server FILE`）。

```bash
(
    set -e
    demo_dir=$(mktemp -d)
    mkdir "$demo_dir/watch"
    export XDG_CONFIG_HOME="$demo_dir/config" XDG_STATE_HOME="$demo_dir/state"
    unset MINGTU_AI_WATCH_DIRS MINGTU_AI_MODEL MINGTU_AI_MMPROJ MINGTU_AI_LLAMA_SERVER
    model="/path/to/model.gguf"
    printf '%s\n' 'Python 專題會議紀錄' '議程：資料夾監控、改名預覽與復原。' > "$demo_dir/watch/notes.txt"

    env PYTHONPATH=src python -m mingtu_ai --doctor --watch "$demo_dir/watch" --model "$model"
    env PYTHONPATH=src python -m mingtu_ai --once "$demo_dir/watch/notes.txt" \
        --watch "$demo_dir/watch" --model "$model" --history-db "$demo_dir/history.sqlite3" --json
)
```

成功時會印出含有 `suggested_filename` 的 JSON，例如 `Python_Project_Meeting_Notes.txt`，實際名稱由模型決定。不論內容語言，AI 建議的檔名主體皆須通過英文 ASCII schema；模型的 `detected_language` 仍記錄來源語言，`keywords` 可保留原文詞語供翻譯及音譯。建議會寫入 SQLite，原檔依然叫 `notes.txt`。

CLI 依序從 `--llama-server`、`MINGTU_AI_LLAMA_SERVER`、已存設定、`PATH` 尋找伺服器。

### 監控與舊版常駐模式

依照快速開始啟動互動終端，或使用[隔離監控示範](docs/python-course.md)。互動終端啟動後，再複製新檔案進監控資料夾。監控在背景執行，主執行緒讀取操作指令；輸入 `quit` 結束。僅監控直屬檔案、不遞迴，略過隱藏檔、未完成下載及符號連結，亦不會補掃啟動前已存在的檔案。監控會抑制程式自己造成的改名／復原事件；在監控資料夾內手動改名仍可能產生建議。這不是 macOS 登入自啟動服務。

`--headless` 持續監控但不啟動 Qt 或互動終端，按 Ctrl+C 結束；通知依賴 KDE/Freedesktop backend，失敗時改印終端。`--desktop` 選用舊版 Qt 介面，`--start-minimized` 啟動至系統匣。在 KDE 上請先以同一個 Python 3.13 執行 `python scripts/build_native_ui.py`；原生介面不可用時降級為 headless。Fish 的 `./run` 為 Linux 常駐啟動器，沿用模型設定並限制常駐單一執行個體。[運行與故障排除](docs/operations.md)

## CLI

```text
mingtu-ai --setup                # 選監控資料夾與本機模型
mingtu-ai                        # 使用已存設定，進入互動式終端
mingtu-ai --list-models DIR      # 列出本機 GGUF，不下載
mingtu-ai --show-settings        # 查看生效中的路徑
mingtu-ai --save-settings --watch DIR --model FILE # 保存指定路徑
mingtu-ai --save-settings --clear-mmproj # 清除已存 projector 路徑，不刪檔
mingtu-ai --mmproj FILE          # 選用相容 projector
mingtu-ai --mmproj-offload MODE  # 僅圖片編碼：auto、gpu 或 cpu
mingtu-ai --desktop              # 明確開啟舊版桌面介面
                                 # macOS 舊版常駐模式未提供指令、環境或已存監控路徑時
                                 # 依設定的截圖位置，否則使用
                                 # ~/Pictures/Screenshots（監控啟動時建立）
mingtu-ai --watch DIR            # 指定監控目錄，可重複
mingtu-ai --once FILE            # 單檔分析與現場 demo 備援
mingtu-ai --course --watch DIR   # 在終端監控、查看建議、改名及復原
mingtu-ai --batch DIR --dry-run   # 批次預覽，不改檔名；建議仍記錄於歷史
mingtu-ai --batch DIR -y         # 資料夾一鍵批次改名（可加 --preset photo_date）
mingtu-ai --doctor               # 診斷 GPU、模型、桌面通知、連接埠與工具
mingtu-ai --doctor --json        # 結構化診斷
mingtu-ai --resolve-ollama MODEL # 唯讀檢查 Ollama reference 與 blob
mingtu-ai --resolve-ollama MODEL --json
mingtu-ai --headless             # 常駐監控，不啟動 Qt 或互動終端
mingtu-ai --single-instance --start-minimized # 僅啟動一個系統匣監視器
```

選用 **KDE 登入後自動啟動**：以目前可用的 Python 3.13 執行 `python scripts/install-autostart.py --model /path/to/model.gguf --mmproj /path/to/mmproj.gguf`（純文字模型且沒有已存 projector 時可省略 `--mmproj`）。腳本固定 Python 路徑、沿用已儲存監控資料夾，並提供 `--dry-run` 預覽與 `--remove` 停用。XDG/KDE autostart 與 systemd user service 為 Linux 選用方案，擇一啟用；本 repo 沒有 macOS `launchd` 登入自啟動的安裝工具。詳見[登入啟動設定](docs/packaging.md#開發-checkout-的-kde-登入啟動)。

## 不變的安全界線

- 只在 `127.0.0.1:3001` 啟動受管理的 `llama-server`；不對 LAN 開放。
- `localhost:3000` 保留給其他服務；命圖 AI 永遠不使用、停止或清理它。
- `3001` 被占用時只報錯，不根據名稱、PID 或連接埠終止他人行程。
- 只終止命圖 AI 自己建立且持有 handle 的 model 子行程。
- 互動終端與常駐監控只產生建議，需使用者確認才改名；CLI 批次模式明確指定 `-y` / `--yes`（且非 `--dry-run`）才會套用改名。
- Linux 使用 `renameat2(RENAME_NOREPLACE)`，macOS 使用 `renameatx_np(RENAME_EXCL)`；不覆寫既有目的檔案，命名衝突會加編號，復原時原名被占用則拒絕。原子改名機制不支援時安全失敗。保留原始副檔名（包含已知複合副檔名）；桌面介面由使用者自行編輯的檔名仍可使用 Unicode，但須遵守安全規則。
- SQLite 持久保存檔名、路徑及命名 metadata，其中 keywords 可能包含原文人名、地名。待決建議留在記憶體，重新啟動後不會恢復舊待決操作。
- 模型回覆格式不符或建立連線失敗共用一次重試機會；其他失敗會回報，不會擅自改名。
- 預設不上傳檔案內容，不需 API key，也沒有雲端 fallback。

更完整的資料處理與攻擊面請看 [隱私與威脅模型](docs/privacy-and-threat-model.md)。

## 格式支援摘要

| 類型 | 目前處理 |
|---|---|
| PNG、JPEG、WebP 等圖片 | 直接傳給本地 multimodal provider |
| PDF | 最多 12 頁本地文字預覽 + 第一頁代表圖 |
| TXT、Markdown、程式碼、JSON、CSV | 受限大小的本地文字預覽 |
| DOCX、PPTX、XLSX、ODF | 受限的 ZIP/XML 文字擷取，不完整還原版面 |
| 影片 | ffprobe metadata + FFmpeg 代表影格 |
| 音訊 | ffprobe metadata |
| ZIP、TAR | 只列出受限數量的成員名，不解壓 |
| 其他二進位檔 | MIME、大小、原檔名 metadata fallback |

PDF 與影音外部解析依賴 Poppler / FFmpeg 及 Linux `/proc/self/fd`，這些流程在 macOS 上可能失敗；圖片解碼取決於模型及 llama.cpp 版本。音訊不做語音轉文字。完整限制與數值在[支援格式](docs/supported-formats.md)。

## 架構

```text
Watcher (inotify / polling) -> stable/dedupe policy -> single worker queue
       -> bounded local adapter -> on-demand llama-server :3001
       -> strict NamingSuggestion JSON -> Python console
       -> accept/ignore -> safe rename + SQLite history -> undo
```

細節見 [架構說明](docs/architecture.md)。

## 文件索引

- [架構](docs/architecture.md)
- [隱私與威脅模型](docs/privacy-and-threat-model.md)
- [支援格式](docs/supported-formats.md)
- [運行與故障排除](docs/operations.md)
- [2026-09-05 開發與驗收狀態](docs/development-status-2026-09-05.md)
- [systemd / autostart 資產](docs/packaging.md)
- [貢獻指南](CONTRIBUTING.md)
- [安全政策](SECURITY.md)

## License

本專案採用 [MIT License](LICENSE) 授權發行。
