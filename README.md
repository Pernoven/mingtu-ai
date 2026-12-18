# Mingtu AI (命圖 AI)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Linux-brightgreen.svg)](#platform-status)
[![CI Status](https://github.com/Pernoven/mingtu-ai/actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

> Instant, local-first AI file auto-naming assistant powered by Gemma 4 & llama.cpp.

English | [繁體中文說明](README.zh-TW.md)

**Mingtu AI** watches a folder and suggests searchable names using a local model. The default Python console lets you review, accept or ignore a suggestion, then undo a rename from history.

## Platform Status

The course targets CachyOS and macOS. The [CachyOS/KDE validation](docs/validation/resident/validation.md) covers the older desktop workflow. The full CLI workflow with a local model on a physical Mac still needs verification. CI alone does not establish that it works.

[Isolated CLI demo and code walkthrough](docs/python-course.md) · [Team roles and 15-minute recording plan](docs/course-delivery.md) (Traditional Chinese)

---

## 💡 How It Works

```text
New file in a watched folder (Linux: inotify; macOS: polling)
  │
  ├──► Stability Check & Single-Worker Queue (Deduplication)
  │
  ├──► Local Content Preview (Images / PDF Pages / Code / Video Frames)
  │
  ├──► On-demand local llama-server (:3001) Multimodal AI Inference
  │
  ├──► Strict JSON Naming Schema Validation
  │
  └──► Python console (Review / Accept / Ignore / Undo)
```

---

## ✨ Key Features

- 🔒 **Local Inference**. Files are processed on your machine using a GGUF model.
- ⚡ **On-Demand Inference**. The app starts `llama-server` when it needs to analyze a file and shuts it down after processing.
- 🛡️ **Atomic Renames on Linux**. The app records changes in SQLite and uses `renameat2(RENAME_NOREPLACE)` to protect existing files during rename and undo.
- 📊 **Multiple File Formats**. The app can use images, PDF previews, text, video keyframes, and archive metadata.

---

## Quick Start

### Python 3.13 environment

From the repository root, use Python 3.13 with `httpx` and `pydantic` installed. The source checkout runs in the terminal without building Qt.

```sh
python --version
env PYTHONPATH=src python -m mingtu_ai --help
env PYTHONPATH=src python -m unittest discover -s tests -v
```

If you need the Python dependencies, run the following in your Python 3.13 environment. This command downloads packages.

```sh
python -m pip install 'httpx>=0.28,<1' 'pydantic>=2.12,<3'
```

### Start the console (CachyOS and macOS)

Put `llama-server` on your `PATH` and have a compatible local GGUF ready. Use an empty test folder, not your personal files. Setup saves your choices; for a disposable configuration use the [isolated demo](docs/python-course.md) instead.

```sh
env PYTHONPATH=src python -m mingtu_ai --setup
env PYTHONPATH=src python -m mingtu_ai --show-settings
env PYTHONPATH=src python -m mingtu_ai
```

Enter an existing watch folder, then a GGUF file or a directory containing models. For a directory, select a number. A blank answer cancels setup. Nothing is downloaded. Once monitoring starts, add a synthetic text file and enter `pending`, `accept N`, `history`, `undo M`, then `quit`. Use the suggestion ID for N and the successful rename ID for M.

### Optional Linux example: analyze one generated file

Use an existing `llama-server` and a compatible local GGUF model. Replace the example model path with your own. For screenshots, pass the matching projector with `--mmproj` when the model requires it. [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [Google's Gemma GGUF files](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf)

Use `--mmproj-offload auto|gpu|cpu` to choose how images are encoded for this run. Run `--doctor` with the same model and projector to see available devices and the proposed selection. [Device selection and fallback](docs/operations.md#圖片編碼與-gpu-選擇)

In Fish, create a temporary watch directory and an example file with an uninformative name.

```fish
set -l demo_dir (mktemp -d)
mkdir "$demo_dir/watch"
printf '%s\n' 'Python class project meeting notes' 'Agenda: file watching, rename preview, and undo.' > "$demo_dir/watch/notes.txt"
set -x MINGTU_AI_MODEL "/path/to/model.gguf"

env PYTHONPATH=src python -m mingtu_ai --doctor --watch "$demo_dir/watch"
env PYTHONPATH=src python -m mingtu_ai --once "$demo_dir/watch/notes.txt" \
    --watch "$demo_dir/watch" --history-db "$demo_dir/history.sqlite3" --json
```

In Bash, create the variable with `demo_dir=$(mktemp -d)` and set the model with `export MINGTU_AI_MODEL="/path/to/model.gguf"`. A successful run prints JSON with `suggested_filename`, for example `Python_Project_Meeting_Notes.txt`. The exact suggestion depends on the model. The command records the suggestion in SQLite and leaves the file named `notes.txt`.

`llama-server` is found in this order: `--llama-server /path/to/llama-server`, `MINGTU_AI_LLAMA_SERVER`, a saved server path, then `PATH` for the CLI.

### Watch for new files

```fish
env PYTHONPATH=src python -m mingtu_ai --headless \
    --watch "$demo_dir/watch" --history-db "$demo_dir/history.sqlite3"
```

Once the watcher starts, copy a new file into the watch directory. Press Ctrl+C to stop. The watcher handles direct child files and skips hidden files, incomplete downloads, and symlinks. To use the KDE window and tray, build the optional extension with `python scripts/build_native_ui.py` using the same Python 3.13 environment, then replace `--headless` with `--desktop`. [Operations and troubleshooting](docs/operations.md)

The Fish launcher `./run` accepts the same options, reads your model settings, and limits resident mode to one instance.

---

## 🛠️ Diagnostics & CLI Commands

```text
mingtu-ai --setup                # Select a watch folder and local model
mingtu-ai                        # Open the terminal console with saved settings
mingtu-ai --list-models DIR      # List local GGUF candidates without downloading
mingtu-ai --show-settings        # Inspect effective paths
mingtu-ai --desktop              # Open the legacy desktop interface explicitly
                                 # On macOS, --desktop/--headless/--start-minimized without --watch
                                 # use the configured screenshot location, else
                                 # ~/Pictures/Screenshots (created on start)
mingtu-ai --watch DIR            # Watch custom directory (can be passed multiple times)
mingtu-ai --once FILE            # Analyze a single file instantly
mingtu-ai --course --watch DIR   # Watch, review, rename, and undo in the terminal
mingtu-ai --batch DIR --dry-run   # Preview batch folder renaming without modifying files
mingtu-ai --batch DIR -y         # One-click batch rename folder (--preset photo_date)
mingtu-ai --doctor               # Check the GPU, model, local port, and desktop tools
mingtu-ai --doctor --json        # Output diagnostic results as JSON
mingtu-ai --resolve-ollama MODEL # Resolve GGUF blob path from local Ollama model reference
mingtu-ai --headless             # Run daemon in headless terminal mode
mingtu-ai --single-instance --start-minimized # Start one resident in the system tray
```

For KDE login startup, run `python scripts/install-autostart.py --model /path/to/model.gguf --mmproj /path/to/mmproj.gguf` with the working Python 3.13 environment. This pins the interpreter path and uses saved watch folders. Use `--dry-run` to preview or `--remove` to disable future login startup. See [startup setup](docs/packaging.md#開發-checkout-的-kde-登入啟動).

---

## 🛡️ Security & Privacy Guarantees

- **No LAN Exposure**: `llama-server` is explicitly bound to `127.0.0.1:3001` only.
- **Port Safety**: If port `3001` is occupied by another process, Mingtu AI logs an error without killing external processes.
- **Explicit Renaming**. The resident assistant asks you before applying a suggestion.
- **No Overwriting on Linux**. Rename and undo preserve existing files. When a suggested name is taken, rename tries a numbered name.

For threat model details, see [Privacy & Threat Model](docs/privacy-and-threat-model.md).

---

## 📁 Supported Formats Overview

| Category | Processing Pipeline |
|---|---|
| **Images** (PNG, JPEG, WebP) | Passed directly to local multimodal vision LLM |
| **PDF** | Extracts up to 12 pages of text preview + 1st page visual thumbnail |
| **Text / Code** (TXT, MD, PY, JSON, CSV) | Local bounded text preview |
| **Documents** (DOCX, PPTX, XLSX) | Bounded XML text extraction |
| **Video** | `ffprobe` metadata + FFmpeg representative keyframe |
| **Audio** | `ffprobe` metadata preview |
| **Archives** (ZIP, TAR) | Member listing without unpacking |

See [Supported Formats Document](docs/supported-formats.md) for complete bounds.

---

## 📖 Documentation Index

- [Architecture Overview](docs/architecture.md)
- [Privacy & Threat Model](docs/privacy-and-threat-model.md)
- [Supported Formats & Limits](docs/supported-formats.md)
- [Operations & Troubleshooting](docs/operations.md)
- [Development & Verification Status](docs/development-status-2026-09-05.md)
- [Contributing Guidelines](CONTRIBUTING.md)
- [Security Policy](SECURITY.md)

---

## 📄 License

Distributed under the [MIT License](LICENSE).
