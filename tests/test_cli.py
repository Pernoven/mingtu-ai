from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
from contextlib import contextmanager, redirect_stderr
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mingtu_ai import AppConfig, NamingSuggestion
from mingtu_ai.app import ApplicationCoordinator, ProcessingError, SuggestionProposal
from mingtu_ai.cli import _config_from_args, _watch_directories, build_parser, main
from mingtu_ai.ui import NativeUiUnavailable
from mingtu_ai.desktop_paths import load_user_settings
from mingtu_ai.diagnostics import CheckResult, CheckStatus, DoctorReport
from mingtu_ai.history import EventStatus, EventType, HistoryStore
from mingtu_ai.notifications import NotificationReceipt, NotificationService
from mingtu_ai.watcher import PolledWatcher


class FakeCoordinator:
    proposal: SuggestionProposal | None = None
    error: Exception | None = None
    ran_forever = False
    closed = False
    watch_directories = [Path("/tmp")]

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        type(self).closed = True

    def analyze_once(self, _path):
        if type(self).error:
            raise type(self).error
        assert type(self).proposal is not None
        return type(self).proposal

    def run_forever(self):
        type(self).ran_forever = True
        raise KeyboardInterrupt


class RecordingNotificationBackend:
    def __init__(self) -> None:
        self.notifications = []
        self.callbacks = []
        self.closed = False

    def send(self, notification, on_action=None):
        self.notifications.append(notification)
        self.callbacks.append(on_action)
        return NotificationReceipt(True, "recording")

    def close(self):
        self.closed = True


class StaticProvider:
    def analyze(self, _request):
        return NamingSuggestion(
            suggested_stem="CUDA_Error",
            detected_language="zh-Hant",
            category="software_error",
            keywords=["CUDA"],
            confidence=0.9,
        )


@contextmanager
def fake_runtime():
    yield object()


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeCoordinator.proposal = None
        FakeCoordinator.error = None
        FakeCoordinator.ran_forever = False
        FakeCoordinator.closed = False

    def test_once_outputs_validated_suggestion_json(self) -> None:
        suggestion = NamingSuggestion(
            suggested_stem="CUDA_Error",
            detected_language="zh-Hant",
            category="software_error",
            keywords=["CUDA"],
            confidence=0.9,
        )
        FakeCoordinator.proposal = SuggestionProposal(
            Path("/tmp/input.png"),
            "CUDA_Error.png",
            suggestion,
            7,
        )
        output = io.StringIO()
        error = io.StringIO()
        with patch("mingtu_ai.cli.create_coordinator", return_value=FakeCoordinator()):
            code = main(["--once", "/tmp/input.png", "--json"], stdout=output, stderr=error)

        self.assertEqual(code, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["suggested_filename"], "CUDA_Error.png")
        self.assertEqual(payload["history_event_id"], 7)
        self.assertTrue(FakeCoordinator.closed)
        self.assertEqual(error.getvalue(), "")

    def test_once_failure_is_reported_without_traceback(self) -> None:
        FakeCoordinator.error = ProcessingError("model failed safely")
        output = io.StringIO()
        error = io.StringIO()
        with patch("mingtu_ai.cli.create_coordinator", return_value=FakeCoordinator()):
            code = main(["--once", "/tmp/input.png"], stdout=output, stderr=error)

        self.assertEqual(code, 1)
        self.assertIn("model failed safely", error.getvalue())
        self.assertNotIn("Traceback", error.getvalue())

    def test_doctor_uses_only_fixed_loopback_port_3001(self) -> None:
        report = DoctorReport((CheckResult("port", CheckStatus.PASS, "free"),))
        output = io.StringIO()
        with patch("mingtu_ai.cli.run_doctor", return_value=report) as doctor:
            code = main(
                [
                    "--doctor",
                    "--json",
                    "--model",
                    "/tmp/model.gguf",
                    "--mmproj",
                    "/tmp/mmproj.gguf",
                    "--watch",
                    "/tmp",
                ],
                stdout=output,
                environ={},
            )

        self.assertEqual(code, 0)
        self.assertTrue(json.loads(output.getvalue())["healthy"])
        kwargs = doctor.call_args.kwargs
        self.assertEqual((kwargs["host"], kwargs["port"]), ("127.0.0.1", 3001))
        self.assertEqual(kwargs["model_path"], Path("/tmp/model.gguf"))
        self.assertEqual(kwargs["mmproj_path"], Path("/tmp/mmproj.gguf"))

    def test_llama_server_uses_cli_override_then_environment_then_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bin_directory = root / "custom tools"
            bin_directory.mkdir()
            executable = bin_directory / "llama-server.exe"
            executable.touch(mode=0o700)
            environment = {"PATH": str(bin_directory)}
            parser = build_parser(environment)
            args = parser.parse_args([])

            self.assertEqual(_config_from_args(args, environment).llama.binary, executable)
            self.assertIsNone(_config_from_args(args, {"PATH": str(root)}).llama.binary)

            env_override = root / "env server"
            environment["MINGTU_AI_LLAMA_SERVER"] = str(env_override)
            self.assertEqual(_config_from_args(args, environment).llama.binary, env_override)

            cli_override = root / "cli server"
            args = parser.parse_args(["--llama-server", str(cli_override)])
            self.assertEqual(_config_from_args(args, environment).llama.binary, cli_override)

    def test_resolve_ollama_is_a_main_cli_mode(self) -> None:
        output = io.StringIO()
        error = io.StringIO()
        environment = {"XDG_DATA_HOME": "/tmp/mingtu-test-data"}
        with patch(
            "mingtu_ai.model_sources.ollama.main",
            return_value=7,
        ) as resolver:
            code = main(
                ["--resolve-ollama", "gemma:latest", "--json"],
                stdout=output,
                stderr=error,
                environ=environment,
            )

        self.assertEqual(code, 7)
        resolver.assert_called_once_with(
            ["gemma:latest", "--json"],
            stdout=output,
            stderr=error,
            environ=environment,
        )

    def test_daemon_mode_dispatches_monitor_and_closes(self) -> None:
        output = io.StringIO()
        with patch("mingtu_ai.cli.create_coordinator", return_value=FakeCoordinator()):
            code = main(["--watch", "/tmp", "--headless"], stdout=output, environ={})

        self.assertEqual(code, 0)
        self.assertTrue(FakeCoordinator.ran_forever)
        self.assertTrue(FakeCoordinator.closed)
        self.assertIn("/tmp", output.getvalue())

    def test_daemon_mode_prefers_native_ui_and_preserves_its_exit_code(self) -> None:
        coordinator = FakeCoordinator()
        with patch("mingtu_ai.cli.create_coordinator", return_value=coordinator):
            with patch("mingtu_ai.cli.run_native_ui", return_value=9) as native:
                code = main(["--desktop", "--watch", "/tmp"], environ={})

        self.assertEqual(code, 9)
        native.assert_called_once_with(coordinator)
        self.assertFalse(FakeCoordinator.ran_forever)
        self.assertTrue(FakeCoordinator.closed)

    def test_course_console_watches_accepts_and_restores_a_file(self) -> None:
        self._check_course_console()

    def test_course_console_with_polling_watcher(self) -> None:
        with patch("mingtu_ai.app.coordinator.create_watcher", PolledWatcher):
            self._check_course_console()

    def _check_course_console(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            watched = root / "watched"
            watched.mkdir()
            source = watched / "notes.txt"
            target = watched / "CUDA_Error.txt"
            database = root / "history.sqlite3"
            model = root / "test.gguf"
            model.write_bytes(b"GGUF")
            suggestion_ready = threading.Event()
            content = "CUDA out of memory"

            class Output(io.StringIO):
                def write(self, text):
                    written = super().write(text)
                    if "收到新的檔名建議" in text:
                        suggestion_ready.set()
                    return written

            def script():
                # The console reads its first command after registering the watch.
                source.write_text(content, encoding="utf-8")
                self.assertTrue(suggestion_ready.wait(timeout=5))
                self.assertTrue(source.exists())
                self.assertFalse(target.exists())
                yield "unknown\n"
                yield "pending\n"
                yield "accept 1\n"
                self.assertTrue(target.exists())
                self.assertFalse(source.exists())
                yield "\n"
                yield "history\n"
                yield "undo 2\n"
                self.assertEqual(source.read_text(encoding="utf-8"), content)
                self.assertFalse(target.exists())
                yield "quit\n"

            commands = script()

            class Input(io.StringIO):
                def readline(self, _size=-1):
                    return next(commands, "")

            def make_coordinator(**options):
                return ApplicationCoordinator(
                    **options, runtime_factory=fake_runtime,
                    provider_factory=lambda _runtime: StaticProvider(),
                )

            output = Output()
            with patch("mingtu_ai.cli.ApplicationCoordinator", side_effect=make_coordinator):
                code = main(
                    ["--watch", str(watched), "--model", str(model), "--history-db", str(database)],
                    stdin=Input(), stdout=output, environ={"MINGTU_AI_LLAMA_SERVER": sys.executable},
                )

            self.assertEqual(code, 0)
            self.assertIn("#1 'notes.txt' → 'CUDA_Error.txt'", output.getvalue())
            self.assertIn("#2 rename success", output.getvalue())
            self.assertIn("不認得指令", output.getvalue())
            self.assertEqual(output.getvalue().count("復原完成 'notes.txt'"), 1)
            history = HistoryStore(database).list_recent()
            self.assertEqual([event.event_type for event in history],
                             [EventType.UNDO, EventType.RENAME, EventType.SUGGESTION])

    def test_missing_native_ui_falls_back_to_headless(self) -> None:
        output = io.StringIO()
        error = io.StringIO()
        with patch("mingtu_ai.cli.create_coordinator", return_value=FakeCoordinator()):
            with patch(
                "mingtu_ai.cli.run_native_ui",
                side_effect=NativeUiUnavailable("module missing"),
            ):
                code = main(["--desktop", "--watch", "/tmp"], stdout=output, stderr=error, environ={})

        self.assertEqual(code, 0)
        self.assertTrue(FakeCoordinator.ran_forever)
        self.assertIn("headless", error.getvalue())

    @patch.object(sys, "platform", "linux")
    def test_watch_precedence_is_cli_then_environment_then_spectacle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / ".config"
            spectacle_directory = home / "圖片" / "螢幕截圖"
            spectacle_directory.mkdir(parents=True)
            config.mkdir()
            (config / "user-dirs.dirs").write_text(
                'XDG_PICTURES_DIR="$HOME/圖片"\n', encoding="utf-8"
            )
            (config / "spectaclerc").write_text(
                "[ImageSave]\ntranslatedScreenshotsFolder=螢幕截圖\n",
                encoding="utf-8",
            )

            base_environment = {"HOME": str(home), "XDG_CONFIG_HOME": str(config)}
            parser = build_parser(base_environment)
            default_args = parser.parse_args([])
            self.assertEqual(
                _watch_directories(default_args, base_environment),
                [spectacle_directory],
            )

            environment_directory = home / "env-captures"
            environment = {
                **base_environment,
                "MINGTU_AI_WATCH_DIRS": str(environment_directory),
            }
            environment_args = build_parser(environment).parse_args([])
            self.assertEqual(
                _watch_directories(environment_args, environment),
                [environment_directory],
            )

            cli_directory = home / "cli-captures"
            cli_args = build_parser(environment).parse_args(
                ["--watch", str(cli_directory)]
            )
            self.assertEqual(
                _watch_directories(cli_args, environment),
                [cli_directory],
            )

    def test_once_and_doctor_are_mutually_exclusive(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["--once", "file", "--doctor"])

        with self.assertRaises(SystemExit):
            parser.parse_args(["--doctor", "--resolve-ollama", "gemma"])

    def test_settings_persist_and_allow_explicit_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            watched = home / "watch"
            watched.mkdir()
            model = home / "tiny.gguf"
            model.write_bytes(b"GGUF")
            (home / "invalid.gguf").write_bytes(b"oops")
            env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / "config")}
            output = io.StringIO()
            self.assertEqual(main(["--list-models", str(home)], stdout=output, environ=env), 0)
            self.assertEqual(output.getvalue().strip(), str(model))
            self.assertEqual(main(
                ["--save-settings", "--watch", "~/watch", "--model", "~/tiny.gguf"],
                stdout=io.StringIO(), environ=env,
            ), 0)
            state = io.StringIO()
            self.assertEqual(main(["--show-settings"], stdout=state, environ=env), 0)
            self.assertIn(f"model: {model}", state.getvalue())
            self.assertIn(f"watch: {watched}", state.getvalue())
            args = build_parser(env).parse_args(["--model", "override.gguf"])
            self.assertEqual(_config_from_args(args, env).llama.model_path, Path("override.gguf").absolute())
            error = io.StringIO()
            self.assertEqual(main(
                ["--save-settings", "--model", "~/invalid.gguf"], stderr=error, environ=env,
            ), 1)
            self.assertIn("GGUF", error.getvalue())
            self.assertEqual(_config_from_args(build_parser(env).parse_args([]), env).llama.model_path, model)

    def test_setup_chooses_model_by_number_without_starting_monitor(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            watched, models = root / "watch", root / "models"
            watched.mkdir()
            models.mkdir()
            (models / "MMProj-f16.gguf").write_bytes(b"GGUF")
            (models / "broken.gguf").write_bytes(b"oops")
            model = models / "small.gguf"
            model.write_bytes(b"GGUF")
            env = {"HOME": str(root), "XDG_CONFIG_HOME": str(root / "config")}
            with patch("mingtu_ai.cli.run_course_console") as run:
                self.assertEqual(main(
                    ["--setup"], stdin=io.StringIO(f"{watched}\n{models}\n1\n"),
                    stdout=io.StringIO(), environ=env,
                ), 0)
                run.assert_not_called()
            self.assertEqual(_config_from_args(build_parser(env).parse_args([]), env).llama.model_path, model)

    def test_bare_launch_reuses_setup_and_rejects_a_stale_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            watched = root / "測試 watch"
            watched.mkdir()
            model = root / "tiny model.gguf"
            model.write_bytes(b"GGUF")
            env = {"HOME": str(root), "XDG_CONFIG_HOME": str(root / "config")}
            env["MINGTU_AI_LLAMA_SERVER"] = sys.executable
            output = io.StringIO()
            self.assertEqual(main(["--show-settings"], stdout=output, environ=env), 0)
            self.assertIn("watch: 未設定", output.getvalue())
            self.assertEqual(main(
                ["--setup"], stdin=io.StringIO("~/測試 watch\n~/tiny model.gguf\n"),
                stdout=output, environ=env,
            ), 0)
            self.assertEqual(main([], stdin=io.StringIO("quit\n"), stdout=output, environ=env), 0)
            self.assertIn(f"正在監控 {str(watched)!r}", output.getvalue())
            with patch("mingtu_ai.cli.run_course_console") as run:
                model.write_bytes(b"oops")
                for state in ("invalid", "deleted"):
                    if state == "deleted":
                        model.unlink()
                    error = io.StringIO()
                    self.assertEqual(main([], stderr=error, environ=env), 1)
                    self.assertIn("--setup", error.getvalue())
                    self.assertIn(model.name, error.getvalue())
                run.assert_not_called()

    def test_course_preflight_checks_saved_paths_without_starting_a_process(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "watch").mkdir()
            blob = root / "sha256-abc"
            blob.write_bytes(b"GGUF")
            projector = root / "MMProj-f16.gguf"
            projector.write_bytes(b"GGUF")
            env = {"HOME": directory, "PATH": directory}
            settings = ["--save-settings", "--watch", "~/watch", "--model", str(blob),
                        "--mmproj", str(projector)]
            self.assertEqual(main(settings, stdout=io.StringIO(), environ=env), 0)

            def rejected(args, hint):
                error = io.StringIO()
                self.assertEqual(main(args, stderr=error, environ=env), 1)
                self.assertIn(hint, error.getvalue())

            with patch("subprocess.Popen") as process, patch("mingtu_ai.cli.run_course_console") as run:
                rejected([], "--llama-server")
                env["MINGTU_AI_LLAMA_SERVER"] = sys.executable
                with patch("mingtu_ai.cli.os.access", side_effect=lambda path, mode: mode != os.X_OK):
                    rejected([], "--llama-server")
                for action in ("--save-settings", "--course"):
                    rejected([action, "--model", str(projector)], "--mmproj")
                projector.write_bytes(b"oops")
                rejected([], "--mmproj")
                projector.write_bytes(b"GGUF")
                blob.write_bytes(b"oops")
                rejected([], "GGUF")
                run.assert_not_called()
                blob.write_bytes(b"GGUF")
                self.assertEqual(main([], environ=env), 0)
                run.assert_called_once()
                process.assert_not_called()

    def test_clear_mmproj_requires_explicit_settings_mode_and_no_new_projector(self) -> None:
        for args in (["--clear-mmproj"], ["--setup", "--clear-mmproj", "--mmproj", "new.gguf"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main(args, environ={})
            self.assertEqual(error.exception.code, 2)

    def test_explicit_clear_recovers_from_deleted_projector_without_losing_settings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "watch").mkdir()
            (root / "main.gguf").write_bytes(b"GGUF")
            projector = root / "mmproj.gguf"
            env = {"HOME": directory}
            paths = ["--watch", "~/watch", "--model", "~/main.gguf"]
            output = io.StringIO()
            for action in (["--save-settings"], ["--setup", *paths]):
                with self.subTest(action=action), patch("mingtu_ai.cli.run_course_console") as run:
                    projector.write_bytes(b"GGUF")
                    save = ["--save-settings", *paths, "--llama-server", sys.executable,
                            "--mmproj", str(projector)]
                    self.assertEqual(main(save, stdout=output, environ=env), 0)
                    before = load_user_settings(env)
                    projector.unlink()
                    self.assertEqual(main(["--setup", *paths], stdout=output, environ=env), 0)
                    self.assertEqual(load_user_settings(env), before)
                    error = io.StringIO()
                    self.assertEqual(main([], stderr=error, environ=env), 1)
                    self.assertIn("--save-settings --clear-mmproj", error.getvalue())
                    run.assert_not_called()
                    self.assertEqual(main([*action, "--clear-mmproj"], stdout=output, environ=env), 0)
                    self.assertEqual(load_user_settings(env), before | {"mmproj": None})
                    self.assertEqual(main([], environ=env), 0)
                    run.assert_called_once()

    def test_setup_cancel_and_out_of_range_leave_settings_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "model.gguf").write_bytes(b"GGUF")
            config = root / "config"
            env = {"HOME": str(root), "XDG_CONFIG_HOME": str(config)}
            for user_input, expected in (
                ("\n", 0), (f"{root}\n", 0), (f"{root}\n{root}\n\n", 0),
                (f"{root}\n{root}\n9\n", 1), (f"{root}\n{root}\nabc\n", 1),
                (f"{root}\n{root}/invalid.txt\n", 1),
            ):
                with self.subTest(user_input=user_input):
                    self.assertEqual(main(
                        ["--setup"], stdin=io.StringIO(user_input),
                        stdout=io.StringIO(), stderr=io.StringIO(), environ=env,
                    ), expected)
                    self.assertFalse(config.exists())

    def test_course_requires_an_explicit_or_saved_watch_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = {"HOME": directory, "XDG_CONFIG_HOME": str(Path(directory) / "config")}
            error = io.StringIO()
            self.assertEqual(main(["--course"], stderr=error, environ=env), 1)
            self.assertIn("--watch", error.getvalue())

    def test_real_coordinator_once_accept_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Screenshot.txt"
            source.write_text("CUDA out of memory", encoding="utf-8")
            occupied = root / "CUDA_Error.txt"
            occupied.write_text("must remain", encoding="utf-8")
            store = HistoryStore(root / "history.sqlite3")
            backend = RecordingNotificationBackend()

            with ApplicationCoordinator(
                config=AppConfig(),
                watch_directories=[root],
                history=store,
                notifications=NotificationService(backend),
                runtime_factory=fake_runtime,
                provider_factory=lambda _runtime: StaticProvider(),
            ) as coordinator:
                proposal = coordinator.analyze_once(source)
                self.assertEqual(proposal.suggested_filename, "CUDA_Error_2.txt")
                rename = coordinator.accept(proposal)
                self.assertIsNotNone(rename)
                assert rename is not None and rename.target_path is not None
                self.assertFalse(source.exists())
                self.assertTrue(rename.target_path.exists())
                self.assertEqual(rename.target_path.name, "CUDA_Error_2.txt")
                self.assertEqual(occupied.read_text(encoding="utf-8"), "must remain")

                undo = coordinator.undo(rename.id)
                self.assertIsNotNone(undo)
                self.assertTrue(source.exists())
                self.assertEqual(source.read_text(encoding="utf-8"), "CUDA out of memory")
                self.assertEqual(occupied.read_text(encoding="utf-8"), "must remain")

            event_types = [event.event_type for event in store.list_recent()]
            self.assertIn(EventType.SUGGESTION, event_types)
            self.assertIn(EventType.RENAME, event_types)
            self.assertIn(EventType.UNDO, event_types)
            self.assertTrue(backend.closed)

    def test_real_coordinator_daemon_submits_monitor_events(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Screenshot.txt"
            source.write_text("CUDA", encoding="utf-8")
            store = HistoryStore(root / "history.sqlite3")
            backend = RecordingNotificationBackend()
            stopper = threading.Event()

            class OneEventMonitor:
                def poll(self, timeout=None):
                    stopper.set()
                    return [source]

            @contextmanager
            def monitor_factory(_directories):
                yield OneEventMonitor()

            with ApplicationCoordinator(
                config=AppConfig(),
                watch_directories=[root],
                history=store,
                notifications=NotificationService(backend),
                runtime_factory=fake_runtime,
                provider_factory=lambda _runtime: StaticProvider(),
                monitor_factory=monitor_factory,
            ) as coordinator:
                coordinator.run_forever(stopper)

            suggestions = [
                event for event in store.list_recent() if event.event_type is EventType.SUGGESTION
            ]
            self.assertEqual(len(suggestions), 1)

    def test_paused_daemon_discards_monitor_events_without_stopping_queue(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Screenshot.txt"
            source.write_text("CUDA", encoding="utf-8")
            store = HistoryStore(root / "history.sqlite3")
            backend = RecordingNotificationBackend()
            stopper = threading.Event()

            class OnePausedEventMonitor:
                def poll(self, timeout=None):
                    stopper.set()
                    return [source]

            @contextmanager
            def monitor_factory(_directories):
                yield OnePausedEventMonitor()

            with ApplicationCoordinator(
                config=AppConfig(),
                watch_directories=[root],
                history=store,
                notifications=NotificationService(backend),
                runtime_factory=fake_runtime,
                provider_factory=lambda _runtime: StaticProvider(),
                monitor_factory=monitor_factory,
            ) as coordinator:
                coordinator.pause()
                coordinator.run_forever(stopper)
                self.assertTrue(coordinator.is_paused)
                self.assertFalse(coordinator.toggle_paused())

            suggestions = [
                event for event in store.list_recent() if event.event_type is EventType.SUGGESTION
            ]
            self.assertEqual(suggestions, [])

    def test_accept_refuses_a_file_replaced_after_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Screenshot.txt"
            source.write_text("original CUDA error", encoding="utf-8")
            store = HistoryStore(root / "history.sqlite3")
            backend = RecordingNotificationBackend()

            with ApplicationCoordinator(
                config=AppConfig(),
                watch_directories=[root],
                history=store,
                notifications=NotificationService(backend),
                runtime_factory=fake_runtime,
                provider_factory=lambda _runtime: StaticProvider(),
            ) as coordinator:
                proposal = coordinator.analyze_once(source)
                source.unlink()
                source.write_text("replacement must remain untouched", encoding="utf-8")
                rename = coordinator.accept(proposal)

            self.assertIsNone(rename)
            self.assertEqual(
                source.read_text(encoding="utf-8"),
                "replacement must remain untouched",
            )
            failures = [
                event for event in store.list_recent() if event.event_type is EventType.FAILURE
            ]
            self.assertTrue(failures)

    def test_accept_ledger_insert_failure_cannot_leave_an_untracked_move(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Screenshot.txt"
            source.write_text("original", encoding="utf-8")
            store = HistoryStore(root / "history.sqlite3")
            backend = RecordingNotificationBackend()

            with ApplicationCoordinator(
                config=AppConfig(),
                watch_directories=[root],
                history=store,
                notifications=NotificationService(backend),
                runtime_factory=fake_runtime,
                provider_factory=lambda _runtime: StaticProvider(),
            ) as coordinator:
                proposal = coordinator.analyze_once(source)
                original_insert = store._insert

                def fail_rename_insert(event_type, *args, **kwargs):
                    if event_type is EventType.RENAME:
                        raise sqlite3.OperationalError("injected rename insert failure")
                    return original_insert(event_type, *args, **kwargs)

                with patch.object(store, "_insert", side_effect=fail_rename_insert):
                    result = coordinator.accept(proposal)

            self.assertIsNone(result)
            self.assertEqual(source.read_text(encoding="utf-8"), "original")
            self.assertFalse((root / "CUDA_Error.txt").exists())
            self.assertFalse(
                any(event.event_type is EventType.RENAME for event in store.list_recent())
            )

    def test_accept_finalization_failure_keeps_pending_ledger_and_owned_move(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Screenshot.txt"
            source.write_text("original", encoding="utf-8")
            store = HistoryStore(root / "history.sqlite3")
            backend = RecordingNotificationBackend()

            with ApplicationCoordinator(
                config=AppConfig(),
                watch_directories=[root],
                history=store,
                notifications=NotificationService(backend),
                runtime_factory=fake_runtime,
                provider_factory=lambda _runtime: StaticProvider(),
            ) as coordinator:
                proposal = coordinator.analyze_once(source)
                register = coordinator._owned_moves.register
                with (
                    patch.object(
                        store,
                        "_set_status",
                        side_effect=sqlite3.OperationalError("injected finalization failure"),
                    ),
                    patch.object(
                        store,
                        "record_failure",
                        side_effect=sqlite3.OperationalError("database still unavailable"),
                    ),
                    patch.object(
                        coordinator._owned_moves,
                        "register",
                        wraps=register,
                    ) as registered,
                ):
                    result = coordinator.accept(proposal)

            self.assertIsNone(result)
            target = root / "CUDA_Error.txt"
            self.assertFalse(source.exists())
            self.assertEqual(target.read_text(encoding="utf-8"), "original")
            registered.assert_called_once_with(source, target)
            rename_events = [
                event
                for event in store.list_recent()
                if event.event_type is EventType.RENAME
            ]
            self.assertEqual(len(rename_events), 1)
            self.assertEqual(rename_events[0].status, EventStatus.PENDING)
            self.assertEqual(rename_events[0].target_path, target)
            self.assertEqual(backend.notifications[-1].summary, "命圖 AI 處理失敗")
            self.assertIn("history logging also failed", backend.notifications[-1].body)


if __name__ == "__main__":
    unittest.main()
