"""Command-line entry point for Mingtu AI."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import partial
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Sequence, TextIO

from mingtu_ai import AppConfig, LlamaServerConfig, __version__
from mingtu_ai.app import ApplicationCoordinator, ProcessingError
from mingtu_ai.config import resolve_llama_server_path
from mingtu_ai.course import CourseNotificationBackend, EnglishCourseNotifications, run_course_console
from mingtu_ai.desktop_paths import (
    home_directory,
    load_user_settings,
    load_user_watch_directories,
    macos_default_screenshot_directory,
    macos_screencapture_location,
    macos_screenshot_directory,
    update_user_settings,
    spectacle_screenshot_directory,
)
from mingtu_ai.diagnostics import CheckStatus, run_doctor
from mingtu_ai.diagnostics.doctor import check_mmproj, check_model
from mingtu_ai.history import HistoryStore
from mingtu_ai.notifications import NotificationService
from mingtu_ai.runtime.instance import ResidentAlreadyRunning, resident_lock
from mingtu_ai.screenshot_demo import ScreenshotProvider, screenshot_monitor
from mingtu_ai.ui import NativeUiUnavailable, run_native_ui
from mingtu_ai.watcher import OwnedMoveSuppressor


def _default_watch_directories(environ: dict[str, str] | os._Environ[str], *, course: bool = False) -> list[Path]:
    configured = environ.get("MINGTU_AI_WATCH_DIRS", "")
    if configured:
        home = home_directory(environ)
        return [
            _expand_path(item, home)
            for item in configured.split(os.pathsep)
            if item
        ]
    saved = load_user_watch_directories(environ)
    if saved:
        return saved
    if course:
        return []
    if sys.platform == "darwin":
        return [macos_screenshot_directory(environ)]
    return [spectacle_screenshot_directory(environ)]


def _ensure_macos_default_screenshot_directory(
    watches: Sequence[Path],
    environ: dict[str, str] | os._Environ[str],
) -> None:
    """Create the dedicated macOS screenshot folder right before watching.

    Only that exact default folder is ever created. Other commands such as
    ``--doctor``, ``--once`` and ``--batch`` never create directories.
    """

    for directory in _macos_default_watch_directories(watches, environ):
        directory.mkdir(parents=True, exist_ok=True)


def _macos_default_watch_directories(
    watches: Sequence[Path],
    environ: dict[str, str] | os._Environ[str],
) -> list[Path]:
    """Return the watch folders that are the dedicated macOS default folder."""

    if sys.platform != "darwin":
        return []
    default = macos_default_screenshot_directory(home_directory(environ)).absolute()
    return [directory for directory in watches if directory == default]


def _default_history_path(environ: dict[str, str] | os._Environ[str]) -> Path:
    home = home_directory(environ)
    configured = environ.get("XDG_STATE_HOME")
    root = Path(configured) if configured else None
    if root is None or not root.is_absolute():
        root = home / ".local" / "state"
        if sys.platform == "darwin":
            root = home / "Library" / "Application Support"
    return root / "mingtu-ai" / "history.sqlite3"


def _expand_path(value: str | os.PathLike[str], home: Path) -> Path:
    text = os.fspath(value)
    if text == "~":
        return home
    if text.startswith("~/"):
        return home / text[2:]
    return Path(text)


def build_parser(
    environ: dict[str, str] | os._Environ[str] = os.environ,
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mingtu-ai",
        description="命圖 AI：本機檔案命名助手",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", metavar="FILE", type=Path, help="分析一個檔案後結束")
    mode.add_argument("--batch", "--batch-dir", metavar="DIR", type=Path, help="批次重命名指定資料夾內的所有檔案")
    mode.add_argument("--doctor", action="store_true", help="檢查本地執行環境")
    mode.add_argument("--course", action="store_true", help="啟動終端操作介面（預設）")
    mode.add_argument("--screenshot-demo", action="store_true", help="用本機視覺模型為 Mac 截圖建議簡短檔名")
    mode.add_argument("--desktop", action="store_true", help="明確開啟舊版桌面介面")
    mode.add_argument("--setup", action="store_true", help="互動選擇監控資料夾與本機模型")
    mode.add_argument("--list-models", metavar="DIR", type=Path, help="列出資料夾內可讀的本機 GGUF")
    mode.add_argument("--save-settings", action="store_true", help="驗證並儲存本次指定的設定")
    mode.add_argument("--show-settings", action="store_true", help="顯示目前生效的設定")
    mode.add_argument(
        "--resolve-ollama",
        metavar="MODEL",
        help="唯讀顯示 Ollama 模型對應的本機 GGUF blob",
    )
    parser.add_argument("--recursive", action="store_true", help="批次處理時包含子資料夾")
    parser.add_argument(
        "--preset",
        choices=["default", "photo_date", "category_ai"],
        default="default",
        help="命名策略範本 (default, photo_date, category_ai)",
    )
    parser.add_argument("--hint", type=str, default=None, help="批次命名的 AI 提示語")
    parser.add_argument("--dry-run", action="store_true", help="批次處理時僅顯示建議不實際寫入/改名")
    parser.add_argument("-y", "--yes", action="store_true", help="批次處理時一鍵自動套用所有改名建議")
    parser.add_argument(
        "--model",
        type=Path,
        help="本地 GGUF 模型路徑（或 MINGTU_AI_MODEL）",
    )
    parser.add_argument(
        "--mmproj-offload", choices=("auto", "gpu", "cpu"), default="auto",
        help="僅設定本次圖片編碼方式（預設 auto），不改變語言模型的 GPU 層數",
    )
    projector = parser.add_mutually_exclusive_group()
    projector.add_argument(
        "--mmproj",
        type=Path,
        help="選用的 llama.cpp multimodal projector",
    )
    projector.add_argument(
        "--clear-mmproj",
        action="store_true",
        help="搭配 --save-settings 或 --setup 清除已儲存的投影檔路徑，不刪除檔案",
    )
    parser.add_argument(
        "--llama-server",
        type=Path,
        help="llama-server 可執行檔（預設讀取 MINGTU_AI_LLAMA_SERVER 或搜尋 PATH）",
    )
    parser.add_argument(
        "--watch",
        action="append",
        type=Path,
        default=None,
        metavar="DIR",
        help="監控目錄（可重複）",
    )
    parser.add_argument("--history-db", type=Path, default=None, help="SQLite 歷史路徑")
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 輸出 --doctor/--once/--resolve-ollama 結果",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="不啟動選用的 Qt6 系統匣與視窗",
    )
    parser.add_argument("--start-minimized", action="store_true", help="啟動至系統匣，不開啟主視窗")
    parser.add_argument("--single-instance", action="store_true", help="常駐模式只允許一個監視程式")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _setting_path(value, key, environ, variable="") -> Path | None:
    if value is None:
        saved = load_user_settings(environ).get(key)
        value = environ.get(variable) or (saved if isinstance(saved, str) else None)
    return _expand_path(value, home_directory(environ)).absolute() if value else None


def _config_from_args(
    args: argparse.Namespace, environ: dict[str, str] | os._Environ[str],
) -> AppConfig:
    return AppConfig(
        llama=LlamaServerConfig(
            binary=resolve_llama_server_path(
                _setting_path(args.llama_server, "llama_server", environ, "MINGTU_AI_LLAMA_SERVER"),
                environ=environ,
            ),
            model_path=_setting_path(args.model, "model", environ, "MINGTU_AI_MODEL"),
            mmproj_offload={"auto": "auto", "gpu": True, "cpu": False}[args.mmproj_offload],
            mmproj_path=_setting_path(args.mmproj, "mmproj", environ, "MINGTU_AI_MMPROJ"),
        )
    )


def _watch_directories(
    args: argparse.Namespace,
    environ: dict[str, str] | os._Environ[str],
) -> list[Path]:
    home = home_directory(environ)
    if args.watch is not None:
        selected = args.watch
    elif args.screenshot_demo:
        screenshot_path = macos_screencapture_location(home, key="location-screenshot")
        selected = [screenshot_path or macos_screencapture_location(home) or home / "Desktop"]
    else:
        selected = _default_watch_directories(environ, course=args.course)
    return [_expand_path(path, home).absolute() for path in selected]


def _history_path(args: argparse.Namespace, environ: dict[str, str] | os._Environ[str]) -> Path:
    return _setting_path(args.history_db, "history_db", environ) or _default_history_path(environ)


def _validate_history_location(
    history_path: Path,
    watch_directories: Sequence[Path],
) -> None:
    """Reject a database whose DB/WAL/SHM churn would re-enter the watcher."""

    canonical_history = history_path.resolve(strict=False)
    for watch_directory in watch_directories:
        canonical_watch = watch_directory.resolve(strict=False)
        if canonical_history.is_relative_to(canonical_watch):
            raise ValueError(
                "history database must be outside every watch directory; "
                "otherwise SQLite DB/WAL/SHM updates can recursively enqueue work "
                f"({history_path} is inside {watch_directory})"
            )


def _validate_server(path: Path | None, *, english: bool = False) -> None:
    if path is None or not path.is_file() or not os.access(path, os.X_OK):
        location = path if path is not None else "PATH"
        if english:
            raise ValueError(f"Cannot find an executable llama-server in {location}. Use --llama-server to set its path.")
        raise ValueError(f"找不到可執行的 llama-server（{location}）。請用 --llama-server 指定執行檔。")


def _is_projector(path: Path) -> bool:
    # Projectors are GGUF files too, but cannot serve as the main model.
    return path.name.casefold().startswith("mmproj")


def _validate_model(path: Path | None, *, projector: bool = False, english: bool = False) -> None:
    if projector:
        if path is None:
            return
        result = check_mmproj(path)
        if result.status == CheckStatus.FAIL:
            if english:
                raise ValueError(f"Cannot read a valid projector GGUF at {path}. Check --mmproj.")
            raise ValueError(
                f"{result.summary}。請用 --mmproj 指定有效的投影檔，"
                "或用 --save-settings --clear-mmproj 清除已儲存的路徑。"
            )
        return
    if path is not None and _is_projector(path):
        if english:
            raise ValueError("Set the main GGUF with --model and the projector with --mmproj.")
        raise ValueError("請用 --model 指定主模型，投影檔請另用 --mmproj 指定。")
    result = check_model(path)
    if result.status == CheckStatus.FAIL:
        if english:
            if path is None:
                raise ValueError("Set the main GGUF with --model.")
            raise ValueError(f"Cannot read a valid model GGUF at {path}. Check --model.")
        raise ValueError(f"{result.summary}。請用 --setup 重新選擇本機 GGUF。")
    if result.status == CheckStatus.WARN and path is not None:
        # Ollama blobs have no .gguf suffix, so check_model skips the header.
        with path.open("rb") as stream:
            if stream.read(4) != b"GGUF":
                if english:
                    raise ValueError(f"Invalid GGUF header in {path}. Check --model.")
                raise ValueError(f"GGUF 檔頭無效：{path}。請用 --setup 重新選擇本機 GGUF。")


def create_coordinator(
    args: argparse.Namespace,
    *,
    environ: dict[str, str] | os._Environ[str] = os.environ,
    notifications: NotificationService | None = None,
    watch_directories: Sequence[Path] | None = None,
) -> ApplicationCoordinator:
    """Build the coordinator; pass ``watch_directories`` already resolved by the caller."""

    if watch_directories is None:
        watch_directories = _watch_directories(args, environ)
    watch_directories = list(watch_directories)
    config = _config_from_args(args, environ)
    if args.course:
        if not watch_directories:
            raise ValueError("首次使用請執行 --setup，或用 --watch 指定監控資料夾")
        _validate_model(config.llama.model_path, english=args.screenshot_demo)
        _validate_model(config.llama.mmproj_path, projector=True, english=args.screenshot_demo)
        _validate_server(config.llama.binary, english=args.screenshot_demo)
    history_path = _history_path(args, environ)
    _validate_history_location(history_path, watch_directories)
    options = {}
    if args.screenshot_demo:
        if config.llama.mmproj_path is None:
            raise ValueError("The screenshot demo needs a vision projector. Use --mmproj to set its path.")
        for path in watch_directories:
            if not path.is_dir() or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
                raise ValueError(f"The screenshot folder is missing or inaccessible ({path}).")
        owned_moves = OwnedMoveSuppressor()
        options = {
            "provider_factory": partial(ScreenshotProvider, config=config.provider, english_errors=True),
            "monitor_factory": partial(screenshot_monitor, owned_moves=owned_moves),
            "owned_moves": owned_moves,
            "english_errors": True,
        }
    return ApplicationCoordinator(
        config=config,
        watch_directories=watch_directories,
        history=HistoryStore(history_path),
        notifications=notifications or NotificationService(),
        **options,
    )


def _local_models(directory: Path) -> list[Path]:
    return [
        path for path in sorted(directory.iterdir())
        if path.suffix.casefold() == ".gguf" and not _is_projector(path)
        and check_model(path).status == CheckStatus.PASS
    ]


def _prompt_course_setup(args: argparse.Namespace, environ, stdin: TextIO, out: TextIO) -> None:
    """Collect paths only; --save-settings shares the same validation and write."""

    def prompt(label: str) -> str:
        print(f"{label}（空白取消）：", end=" ", file=out, flush=True)
        answer = stdin.readline().strip()
        if not answer:
            raise EOFError
        return answer

    if args.watch is None:
        args.watch = [Path(prompt("監控資料夾"))]
    selection = args.model or prompt("GGUF 模型檔或存放模型的資料夾")
    model = _expand_path(selection, home_directory(environ)).absolute()
    if model.is_dir():
        choices = {str(i): path for i, path in enumerate(_local_models(model), 1)}
        if not choices:
            raise ValueError("此資料夾沒有可讀的 GGUF 主模型")
        for number, candidate in choices.items():
            print(f"{number}. {candidate.name!r}", file=out)
        choice = prompt("選擇模型編號")
        if choice not in choices:
            raise ValueError("請輸入列表中的模型編號")
        model = choices[choice]
    if model.suffix.casefold() != ".gguf":
        raise ValueError("請選擇 .gguf 主模型；投影檔請另用 --mmproj 指定")
    args.model = model


def _settings_command(args, environ, out: TextIO) -> bool:
    if args.list_models is not None:
        directory = _expand_path(args.list_models, home_directory(environ)).absolute()
        print("\n".join(map(str, _local_models(directory))) or "找不到可讀的 GGUF。", file=out)
        return True
    if args.setup or args.save_settings:
        values = {"mmproj": None} if args.clear_mmproj else {}
        watches = _watch_directories(args, environ)
        if args.watch is not None:
            if any(not path.is_dir() or path.is_symlink() for path in watches):
                raise ValueError("--watch 必須是已存在且不是符號連結的資料夾")
            values["watch_directories"] = list(dict.fromkeys(map(str, watches)))
        _validate_history_location(_history_path(args, environ), watches)
        for key in ("model", "mmproj", "llama_server", "history_db"):
            raw = getattr(args, key)
            if raw is None:
                continue
            path = _expand_path(raw, home_directory(environ)).absolute()
            if key in ("model", "mmproj"):
                _validate_model(path, projector=key == "mmproj")
            elif key == "llama_server":
                _validate_server(path)
            elif key == "history_db" and path.is_dir():
                raise ValueError("--history-db 必須是檔案路徑")
            values[key] = str(path)
        if not values:
            raise ValueError("請搭配 --watch、--model 或其他路徑參數")
        print(f"已儲存設定：{update_user_settings(values, environ)}", file=out)
        if args.setup:
            print("再次啟動時不需加參數，即可開始監控。", file=out)
        return True
    if args.show_settings:
        llama = _config_from_args(args, environ).llama
        for name, value in (
            ("watch", ", ".join(map(str, _watch_directories(args, environ)))),
            ("model", llama.model_path),
            ("mmproj", llama.mmproj_path),
            ("llama-server", llama.binary),
            ("n-gpu-layers", llama.n_gpu_layers),
            ("mmproj-offload", args.mmproj_offload),
            ("history-db", _history_path(args, environ)),
        ):
            print(f"{name}: {value or '未設定'}", file=out)
        return True
    return False


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    environ: dict[str, str] | os._Environ[str] = os.environ,
) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    input_stream = stdin or sys.stdin
    parser = build_parser(environ)
    args = parser.parse_args(argv)
    if args.screenshot_demo and sys.platform != "darwin":
        parser.error("--screenshot-demo requires macOS")
    if args.clear_mmproj and not (args.save_settings or args.setup):
        parser.error("--clear-mmproj 必須搭配 --save-settings 或 --setup")

    if args.resolve_ollama is not None:
        # Keep Ollama optional for normal startup and share one implementation
        # with the standalone ``python -m ...model_sources.ollama`` entry point.
        from mingtu_ai.model_sources.ollama import main as ollama_source_main

        resolver_arguments = [args.resolve_ollama]
        if args.json:
            resolver_arguments.append("--json")
        return ollama_source_main(
            resolver_arguments,
            stdout=out,
            stderr=err,
            environ=environ,
        )

    if args.screenshot_demo or not (
        args.once or args.batch or args.doctor or args.desktop or args.headless or args.start_minimized
    ):
        args.course = True

    try:
        if args.setup:
            try:
                _prompt_course_setup(args, environ, input_stream, out)
            except (EOFError, KeyboardInterrupt):
                print("已取消，設定未變更。", file=out)
                return 0
        if _settings_command(args, environ, out):
            return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"命圖 AI 設定錯誤：{exc}", file=err)
        return 1

    if args.doctor:
        llama = _config_from_args(args, environ).llama
        doctor_watches = _watch_directories(args, environ)
        report = run_doctor(
            model_path=llama.model_path,
            mmproj_path=llama.mmproj_path,
            llama_server_path=llama.binary,
            mmproj_offload=llama.mmproj_offload,
            n_gpu_layers=llama.n_gpu_layers,
            watch_directories=doctor_watches,
            created_on_start=_macos_default_watch_directories(doctor_watches, environ),
            host="127.0.0.1",
            port=3001,
            environ=environ,
        )
        if args.json:
            print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), file=out)
        else:
            print(report.render_text(), file=out)
        return report.exit_code

    try:
        with ExitStack() as stack:
            if args.single_instance and not (args.once or args.batch):
                stack.enter_context(resident_lock(environ))
            # Resolve the watch folders once per start so that the folder we
            # create, the folder the coordinator watches and the folder shown
            # to the user are always the same (issue #8).
            if args.once or args.batch:
                watch_kwargs = {}
            else:
                watches = _watch_directories(args, environ)
                if not args.screenshot_demo:
                    _ensure_macos_default_screenshot_directory(watches, environ)
                watch_kwargs = {"watch_directories": watches}
            if args.course:
                if args.screenshot_demo and args.history_db is None:
                    session = stack.enter_context(TemporaryDirectory(prefix="mingtu-screenshot-demo-"))
                    args.history_db = Path(session) / "history.sqlite3"
                notifications = (
                    EnglishCourseNotifications(out) if args.screenshot_demo
                    else NotificationService(CourseNotificationBackend(out))
                )
                coordinator = stack.enter_context(
                    create_coordinator(
                        args,
                        environ=environ,
                        notifications=notifications,
                        **watch_kwargs,
                    )
                )
                run_course_console(
                    coordinator, stdin=input_stream, stdout=out,
                    english=args.screenshot_demo, compact_intro=args.screenshot_demo,
                )
                return 0

            coordinator = stack.enter_context(
                create_coordinator(args, environ=environ, **watch_kwargs)
            )
            if args.once is not None:
                proposal = coordinator.analyze_once(args.once)
                payload = {
                    "source_path": str(proposal.source_path),
                    "suggested_filename": proposal.suggested_filename,
                    "suggestion": proposal.suggestion.model_dump(mode="json"),
                    "history_event_id": proposal.history_event_id,
                }
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, indent=2), file=out)
                else:
                    print(f"建議檔名：{proposal.suggested_filename}", file=out)
                return 0

            if args.batch is not None:
                batch_res = coordinator.analyze_batch(
                    args.batch,
                    recursive=args.recursive,
                    preset=args.preset,
                    hint=args.hint,
                )
                if args.json:
                    output_data = batch_res.model_dump(mode="json")
                    if args.yes and not args.dry_run:
                        renamed = coordinator.accept_batch(batch_res.batch_id)
                        output_data["renamed_count"] = len(renamed)
                    print(json.dumps(output_data, ensure_ascii=False, indent=2), file=out)
                else:
                    print(f"資料夾批次分析完成 (Batch ID: {batch_res.batch_id})", file=out)
                    print(f"目錄：{batch_res.directory}", file=out)
                    print(f"總檔案數：{batch_res.total_files} | 成功：{batch_res.processed_files} | 失敗：{batch_res.failed_files}", file=out)
                    for item in batch_res.items:
                        print(f"  [原檔] {item.source_path.name}  ==>  [建議] {item.suggested_filename}", file=out)

                    if args.dry_run:
                        print("\n[Dry Run] 試執行模式：未實施實際檔案改名。", file=out)
                    elif args.yes:
                        renamed_events = coordinator.accept_batch(batch_res.batch_id)
                        print(f"\n[一鍵改名] 已成功套用 {len(renamed_events)} 個檔案的批次改名！", file=out)
                    else:
                        print("\n提示：加上 `-y` / `--yes` 可一鍵自動套用上述改名建議，或加上 `--dry-run` 進行試執行。", file=out)
                return 0

            if not args.headless:
                try:
                    if args.start_minimized:
                        return run_native_ui(coordinator, show_windows=False)
                    return run_native_ui(coordinator)
                except NativeUiUnavailable as exc:
                    print(f"命圖 AI 原生 UI 不可用：{exc}；改以 headless 模式執行。", file=err)

            print("命圖 AI 開始監控（headless）：" + ", ".join(map(str, coordinator.watch_directories)), file=out)
            try:
                coordinator.run_forever()
            except KeyboardInterrupt:
                print("\n命圖 AI 已停止。", file=out)
            return 0
    except KeyboardInterrupt:
        print("\nMingtu AI stopped." if args.screenshot_demo else "\n命圖 AI 已停止。", file=out)
        return 0
    except ResidentAlreadyRunning as exc:
        print(str(exc), file=out)
        return 0
    except (ProcessingError, OSError, ValueError, RuntimeError) as exc:
        print(f"Mingtu AI error: {exc}" if args.screenshot_demo else f"命圖 AI 錯誤：{exc}", file=err)
        return 1
