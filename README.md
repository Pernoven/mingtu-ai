# Mingtu AI (命圖 AI)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20macOS-blue.svg)](#platform-status)
[![CI Status](https://github.com/Pernoven/mingtu-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/Pernoven/mingtu-ai/actions/workflows/ci.yml)

> Local-first AI file naming assistant powered by Gemma 4 & llama.cpp.

English | [繁體中文說明](README.zh-TW.md)

**Mingtu AI** watches a folder and suggests searchable English names using a local model. The default Python console lets you review, accept or ignore a suggestion, then undo a rename from history.

## Platform Status

The course targets the Python CLI on **CachyOS and macOS**. Both use the same naming, confirmation and history logic; the platform-specific watchers differ. The [CachyOS/KDE validation](docs/validation/resident/validation.md) covers the older desktop workflow. [PR #11](https://github.com/Pernoven/mingtu-ai/pull/11) reports real-model rename and undo on an earlier Mac revision. Complete same-commit, same-model, Python 3.13.18 acceptance on both physical machines is still pending. The legacy Qt desktop and Windows are outside course acceptance. [GitHub Actions](https://github.com/Pernoven/mingtu-ai/actions) tests Ubuntu, macOS and Windows; consult the current matrix results. CI is not a substitute for physical-machine acceptance.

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
  ├──► Strict JSON Schema (English filename stem)
  │
  └──► Python console (Review / Accept / Ignore)
            └──► Confirmed rename → SQLite history → Undo
```

---

## ✨ Key Features

- 🔒 **Local Inference**. Files are processed on your machine using a GGUF model.
- ⚡ **On-Demand Inference**. The app starts `llama-server` when it needs to analyze a file and shuts it down after processing.
- 🛡️ **Safe Rename and Undo**. The app records operations in SQLite and uses OS-specific no-replace rename calls: `renameat2(RENAME_NOREPLACE)` on Linux and `renameatx_np(RENAME_EXCL)` on macOS. Existing destination files are not replaced; unsupported atomic operations fail safely.
- 🔤 **English AI Suggestions**. The JSON schema limits AI-generated stems to ASCII letters, digits, spaces and selected separators (_ + # . -), starting with a letter or digit, with a 120-character limit. The original extension is retained. Translation and romanization can still be semantically wrong; review every suggestion before accepting it.
- 🔁 **Bounded Inference Retry**. Malformed model responses or connection-establishment failures share one retry opportunity; other failures are reported without renaming the source.
- 📊 **Multiple File Formats**. Bounded local previews cover text, documents, images and media/archives, subject to model, tools and platform limits (see below).

---

## Quick Start

### Python 3.13 environment

From the repository root, activate a Python 3.13 environment. Use **Python 3.13.18** on both machines for the course acceptance; the package and CI otherwise specify Python 3.13.x. Verify the active interpreter rather than assuming `python` points to it. The source checkout runs without building Qt.

```sh
python -VV
```

If needed, install the Python dependencies in that environment (this downloads packages). `setuptools>=77` is also needed for the packaging test.

```sh
python -m pip install 'httpx>=0.28,<1' 'pydantic>=2.12,<3' 'setuptools>=77'
env PYTHONPATH=src python -m mingtu_ai --help
env PYTHONPATH=src python -m unittest discover -s tests -v
```

A compatible executable `llama-server` and local GGUF model are required for real inference; use a matching optional projector (`--mmproj`) for images when the model requires it. Text-only course operation needs neither Qt nor a projector, API key or cloud service. The application does not download models.

### Start the console (CachyOS and macOS)

Put `llama-server` on your `PATH` or specify its path with `--llama-server FILE`. Have a compatible local GGUF ready. Use an existing empty test folder, not a symlink or your personal files. Setup saves your choices to your normal user settings. If you already use Mingtu AI, or only want to experiment without changing your settings, use the [isolated demo](docs/python-course.md). The managed server needs port 3001 free; do not run another Mingtu AI inference session concurrently.

```sh
env PYTHONPATH=src python -m mingtu_ai --setup
```

Enter an existing watch folder, then a GGUF file or a directory containing models. For a directory, select a number. Projector files are not main-model candidates. A blank answer cancels setup without changing settings. Nothing is downloaded.

After setup reports success, inspect the effective paths:

```sh
env PYTHONPATH=src python -m mingtu_ai --show-settings
```

Once the paths match your choices, start the course console:

```sh
env PYTHONPATH=src python -m mingtu_ai --course
```

Running it without `--course` also opens the console.

Configuration precedence is command-line paths, applicable `MINGTU_AI_*` environment variables, then saved settings. The history database must be outside watched folders. Use `--save-settings --clear-mmproj` to clear a saved projector path without deleting its file (an environment override may still apply). Image encoding mode `--mmproj-offload auto|gpu|cpu` applies to the current run only, not the language model's GPU layers.

Once monitoring starts, add a synthetic text file and enter `pending`, `accept N`, `history`, `undo M`, then `quit`. Use the suggestion ID for N and the successful rename ID for M. `ignore N` dismisses a proposal. A blank Enter does not repeat the preceding command.

On macOS, [the screenshot demo](docs/python-course.md#macos-截圖展示) watches the system screenshot folder and uses a local vision model to suggest short English filenames. Review the suggestion in the console and confirm it to rename the image in place.

### Optional example: analyze one generated file

Use an existing `llama-server` and a compatible local GGUF model. Replace the example model path with your own. For screenshots, pass the matching projector with `--mmproj` when the model requires it. [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [Google's Gemma GGUF files](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf)

Use `--mmproj-offload auto|gpu|cpu` to choose how images are encoded for this run. Run `--doctor` with the same model and projector to see available devices and the proposed selection. [Device selection and fallback](docs/operations.md#圖片編碼與-gpu-選擇)

Run this block in Bash after quitting any active Mingtu AI session. The subshell uses new temporary settings, history and sample files; it does not change your normal configuration. Replace `/path/to/model.gguf` with your local model path. Ensure the server executable is on `PATH` (or add `--llama-server FILE` to both commands).

```bash
(
    set -e
    demo_dir=$(mktemp -d)
    mkdir "$demo_dir/watch"
    export XDG_CONFIG_HOME="$demo_dir/config" XDG_STATE_HOME="$demo_dir/state"
    unset MINGTU_AI_WATCH_DIRS MINGTU_AI_MODEL MINGTU_AI_MMPROJ MINGTU_AI_LLAMA_SERVER
    model="/path/to/model.gguf"
    printf '%s\n' 'Python class project meeting notes' 'Agenda: file watching, rename preview, and undo.' > "$demo_dir/watch/notes.txt"

    env PYTHONPATH=src python -m mingtu_ai --doctor --watch "$demo_dir/watch" --model "$model"
    env PYTHONPATH=src python -m mingtu_ai --once "$demo_dir/watch/notes.txt" \
        --watch "$demo_dir/watch" --model "$model" --history-db "$demo_dir/history.sqlite3" --json
)
```

A successful run prints JSON with `suggested_filename`, for example `Python_Project_Meeting_Notes.txt`. The exact suggestion depends on the model. The AI-generated stem must follow the English-only ASCII schema even if the file content is in another language. The model's `detected_language` describes the source language, and `keywords` can retain original-language terms for translation and romanization. The command records the suggestion in SQLite and leaves the file named `notes.txt`.

`llama-server` is found in this order: `--llama-server /path/to/llama-server`, `MINGTU_AI_LLAMA_SERVER`, a saved server path, then `PATH` for the CLI.

### Monitoring and legacy resident modes

Start the console as in Quick Start, or use the [isolated monitoring demo](docs/python-course.md). After the CLI starts, copy a new file into the watched folder. The watcher runs in the background while the terminal reads commands; `quit` stops it. It monitors direct child files (not recursively), skips hidden files, incomplete downloads and symlinks, and does not backfill files already present at startup. The watcher suppresses its own rename/undo events; a manual rename within a watched folder may still generate a proposal. This is not a macOS login service.

`--headless` runs continuous monitoring without Qt or the interactive course console; use Ctrl+C to stop. Desktop notifications depend on the KDE/Freedesktop backend, with terminal output on failure. `--desktop` selects the optional legacy Qt interface; `--start-minimized` requests the tray. For KDE, build the optional extension with `python scripts/build_native_ui.py` in the same Python 3.13 environment. If it is unavailable the app falls back to headless mode. The Fish launcher `./run` is a Linux resident launcher that reads your model settings and limits resident mode to one instance. [Operations and troubleshooting](docs/operations.md)

---

## 🛠️ Diagnostics & CLI Commands

```text
mingtu-ai --setup                # Select a watch folder and local model
mingtu-ai                        # Open the terminal console with saved settings
mingtu-ai --list-models DIR      # List local GGUF candidates without downloading
mingtu-ai --show-settings        # Inspect effective paths
mingtu-ai --save-settings --watch DIR --model FILE # Persist explicit paths
mingtu-ai --save-settings --clear-mmproj # Clear saved projector path, not its file
mingtu-ai --mmproj FILE          # Select a matching optional projector
mingtu-ai --mmproj-offload MODE  # Image encoding only: auto, gpu or cpu
mingtu-ai --desktop              # Open the legacy desktop interface explicitly
                                 # On macOS, legacy modes with no explicit/env/saved watch path
                                 # use the configured screenshot location, else
                                 # ~/Pictures/Screenshots (created on start)
mingtu-ai --watch DIR            # Watch custom directory (can be passed multiple times)
mingtu-ai --once FILE            # Analyze a single file instantly
mingtu-ai --course --watch DIR   # Watch, review, rename, and undo in the terminal
mingtu-ai --batch DIR --dry-run   # Preview without renaming; records suggestions in history
mingtu-ai --batch DIR -y         # One-click batch rename folder (--preset photo_date)
mingtu-ai --doctor               # Check the GPU, model, local port, and desktop tools
mingtu-ai --doctor --json        # Output diagnostic results as JSON
mingtu-ai --resolve-ollama MODEL # Resolve GGUF blob path from local Ollama model reference
mingtu-ai --resolve-ollama MODEL --json
mingtu-ai --headless             # Monitor continuously without Qt or course console
mingtu-ai --single-instance --start-minimized # Start one resident in the system tray
```

Optional **KDE login startup**: run `python scripts/install-autostart.py --model /path/to/model.gguf --mmproj /path/to/mmproj.gguf` with the working Python 3.13 environment (omit `--mmproj` for text-only models without a saved projector). This pins the interpreter path and uses saved watch folders. Use `--dry-run` to preview or `--remove` to disable future login startup. The XDG/KDE autostart and systemd user-service assets are Linux-specific, opt-in alternatives; do not enable both. There is no macOS `launchd` login installer in this repository. [Startup setup](docs/packaging.md#開發-checkout-的-kde-登入啟動)

---

## 🛡️ Security & Privacy Boundaries

- **No LAN Exposure**: `llama-server` is explicitly bound to `127.0.0.1:3001` only.
- **Port Safety**: Port 3000 is reserved for other services; Mingtu AI does not use, stop, or clean it. If port 3001 is occupied, the app reports an error without killing external processes. It stops only model processes it started and owns.
- **Explicit Renaming**. CLI and resident monitoring create proposals, not immediate renames. CLI batch mode only applies renames when explicitly requested with `-y` / `--yes` (and not `--dry-run`).
- **No Overwriting**. Linux and macOS use no-replace operations. When a suggested name is taken, rename tries a numbered name; undo refuses an occupied original name. The original extension (including known compound extensions) is preserved. Manually edited names in the desktop interface may use Unicode; filename safety rules still apply.
- **Local History**. SQLite retains filenames, paths and naming metadata, including keywords that may contain original-language names and places. Pending proposals are held in memory, so restarting does not restore previously pending actions.
- **No Cloud Upload**. File contents stay local; no API key or cloud inference fallback.

For threat model details, see [Privacy & Threat Model](docs/privacy-and-threat-model.md).

---

## 📁 Supported Formats Overview

| Category | Processing Pipeline |
|---|---|
| **Images** (PNG, JPEG, WebP) | Passed directly to local multimodal vision LLM |
| **PDF** | Extracts up to 12 pages of text preview + 1st page visual thumbnail |
| **Text / Code** (TXT, MD, PY, JSON, CSV) | Local bounded text preview |
| **Documents** (DOCX, PPTX, XLSX, ODF) | Bounded ZIP/XML text extraction, without recreating layout |
| **Video** | `ffprobe` metadata + FFmpeg representative keyframe |
| **Audio** | `ffprobe` metadata preview |
| **Archives** (ZIP, TAR) | Bounded member listing without unpacking |
| **Other binary files** | MIME type, size and original filename metadata fallback |

External PDF and media parsing paths require Poppler / FFmpeg and Linux `/proc/self/fd` support; these paths can fail on macOS. Image decoding depends on the model and llama.cpp build. Audio is not transcribed. See [Supported Formats Document](docs/supported-formats.md) for complete bounds.

---

## 📖 Documentation Index

- [Packaging, systemd and KDE autostart](docs/packaging.md)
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
