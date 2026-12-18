# 命圖 AI (Mingtu AI)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue.svg)](https://www.python.org/)
[![平台](https://img.shields.io/badge/Platform-Linux-brightgreen.svg)](#目前狀態)
[![CI Status](https://github.com/Pernoven/mingtu-ai/actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

> 在檔案誕生的那一刻，用你自己電腦裡的 AI 讀懂它，再給它一個以後找得到的名字。

[English README](README.md) | 繁體中文說明

命圖 AI 監控指定資料夾，由本機模型建議容易搜尋的檔名。預設使用 Python 互動式終端。你可以接受或忽略建議，再從歷史紀錄復原已確認的改名。

[隔離測試與程式碼導讀](docs/python-course.md) · [功能分工與 15 分鐘影片分鏡](docs/course-delivery.md)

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
  ├──► 嚴格 JSON 結構化檔名建議
  │
  └──► Python 終端操作（查看、接受、忽略、復原）
```

## 目前狀態

課堂目標為 CachyOS 與 macOS。[既有 CachyOS／KDE 驗證](docs/validation/resident/validation.md)涵蓋舊版桌面流程。Mac 實機搭配本地模型的完整 CLI 流程尚未驗收，CI 通過不等同實測。

## 快速開始

### 準備 Python 3.13

在專案根目錄執行下列指令。終端模式只需要 Python 3.13 及已安裝的 `httpx`、`pydantic`。

```sh
python --version
env PYTHONPATH=src python -m mingtu_ai --help
env PYTHONPATH=src python -m unittest discover -s tests -v
```

若缺少 Python 依賴，請在自己的 Python 3.13 環境執行以下下載指令。

```sh
python -m pip install 'httpx>=0.28,<1' 'pydantic>=2.12,<3'
```

### 啟動互動終端（CachyOS 與 macOS）

請先備妥相容的本機 GGUF，確認 `PATH` 找得到 `llama-server`。選空的測試資料夾，不要放入私人檔案。以下設定會保存；課堂展示請改用[不影響個人設定的操作步驟](docs/python-course.md)。

```sh
env PYTHONPATH=src python -m mingtu_ai --setup
env PYTHONPATH=src python -m mingtu_ai --show-settings
env PYTHONPATH=src python -m mingtu_ai
```

依序輸入監控資料夾和 GGUF 檔案。若第二步輸入模型資料夾，請再選編號。留白可取消，不會自動下載。監控啟動後才放入合成文字檔，依序輸入 `pending`、`accept N`、`history`、`undo M`、`quit`。N 是建議編號，M 是成功改名的紀錄編號。

### Linux 選用範例：單次分析合成文字檔

準備已安裝的 `llama-server` 和相容的本機 GGUF 模型，把範例的模型路徑換成自己的路徑。分析截圖時，若模型需要 projector，可另外傳入 `--mmproj`。 [llama.cpp 官方伺服器文件](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [Google 官方 Gemma GGUF](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf)

用 `--mmproj-offload auto|gpu|cpu` 選擇本次圖片編碼方式。搭配同一組模型與 projector 執行 `--doctor`，可查看裝置清單、預計使用的顯卡及選擇原因。詳見[圖片編碼與 GPU 選擇](docs/operations.md#圖片編碼與-gpu-選擇)。

用 Fish 建立暫存資料夾和一個名稱簡單的測試檔。

```fish
set -l demo_dir (mktemp -d)
mkdir "$demo_dir/watch"
printf '%s\n' 'Python 專題會議紀錄' '議程：資料夾監控、改名預覽與復原。' > "$demo_dir/watch/notes.txt"
set -x MINGTU_AI_MODEL "/path/to/model.gguf"

env PYTHONPATH=src python -m mingtu_ai --doctor --watch "$demo_dir/watch"
env PYTHONPATH=src python -m mingtu_ai --once "$demo_dir/watch/notes.txt" \
    --watch "$demo_dir/watch" --history-db "$demo_dir/history.sqlite3" --json
```

Bash 用 `demo_dir=$(mktemp -d)` 建立變數，並用 `export MINGTU_AI_MODEL="/path/to/model.gguf"` 設定模型。成功時會印出含有 `suggested_filename` 的 JSON，例如 `Python_Project_Meeting_Notes.txt`，AI 建議的檔名只用英文，實際名稱由模型決定。建議會寫入 SQLite，原檔依然叫 `notes.txt`。

CLI 依序從 `--llama-server`、`MINGTU_AI_LLAMA_SERVER`、已存設定、`PATH` 尋找伺服器。

### 開始監控新檔案

```fish
env PYTHONPATH=src python -m mingtu_ai --headless \
    --watch "$demo_dir/watch" --history-db "$demo_dir/history.sqlite3"
```

啟動後再複製一個新檔案進監控資料夾，按 Ctrl+C 結束。監控涵蓋該資料夾的直屬檔案，會略過隱藏檔、下載中的暫存檔及符號連結。若要在 KDE 用視窗操作改名和復原，先以同一個 Python 3.13 執行 `python scripts/build_native_ui.py`，把啟動指令的 `--headless` 換成 `--desktop`。 [運行與故障排除](docs/operations.md)

用 Fish 啟動也可以把 `env PYTHONPATH=src python -m mingtu_ai` 換成 `./run`。它接受相同參數，沿用你的模型設定，並限制只能啟動一個常駐監視器。

## CLI

```text
mingtu-ai --setup                # 選監控資料夾與本機模型
mingtu-ai                        # 使用已存設定，進入互動式終端
mingtu-ai --list-models DIR      # 列出本機 GGUF，不下載
mingtu-ai --show-settings        # 查看生效中的路徑
mingtu-ai --desktop              # 明確開啟舊版桌面介面
mingtu-ai --watch DIR            # 指定監控目錄，可重複
mingtu-ai --once FILE            # 單檔分析與現場 demo 備援
mingtu-ai --course --watch DIR   # 在終端監控、查看建議、改名及復原
mingtu-ai --batch DIR --dry-run   # 資料夾批次預覽（不寫入檔案）
mingtu-ai --batch DIR -y         # 資料夾一鍵批次改名（可加 --preset photo_date）
mingtu-ai --doctor               # 診斷 GPU、模型、桌面通知、連接埠與工具
mingtu-ai --doctor --json        # 結構化診斷
mingtu-ai --resolve-ollama MODEL # 唯讀檢查 Ollama reference 與 blob
mingtu-ai --resolve-ollama MODEL --json
mingtu-ai --headless             # 常駐監控，強制不用原生 Qt UI
mingtu-ai --single-instance --start-minimized # 僅啟動一個系統匣監視器
```

KDE 登入後自動啟動：以目前可用的 Python 3.13 執行 `python scripts/install-autostart.py --model /path/to/model.gguf --mmproj /path/to/mmproj.gguf`。腳本固定 Python 路徑、沿用已儲存監控資料夾，並提供 `--dry-run` 預覽與 `--remove` 停用。詳見 [登入啟動設定](docs/packaging.md#開發-checkout-的-kde-登入啟動)。

## 不變的安全界線

- 只在 `127.0.0.1:3001` 啟動受管理的 `llama-server`；不對 LAN 開放。
- `localhost:3000` 是使用者預留服務；命圖 AI 永遠不使用、停止或清理它。
- `3001` 被占用時只報錯，不根據名稱、PID 或連接埠終止他人行程。
- 只終止命圖 AI 自己建立且持有 handle 的 model 子行程。
- 常駐模式需要使用者確認才會改名。Linux 上的改名與復原會保護既有檔案，建議檔名被占用時會嘗試加上編號。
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

完整限制與數值在 [支援格式](docs/supported-formats.md)。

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
