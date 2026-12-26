import io
import json
from contextlib import nullcontext
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mingtu_ai import AnalysisInput, NamingSuggestion
from mingtu_ai.cli import _watch_directories, build_parser, main
from mingtu_ai.course import CourseConsole
from mingtu_ai.providers import LocalGemmaProvider
from mingtu_ai.screenshot_demo import ScreenshotMonitor, ScreenshotProvider
from mingtu_ai.watcher import FileEventMonitor


class ScreenshotDemoTests(unittest.TestCase):
    def test_screenshot_location_precedence(self):
        args = build_parser().parse_args(["--screenshot-demo"])
        home = Path.home()
        configured = home / "Custom Screenshots"
        with patch("mingtu_ai.cli.macos_screencapture_location", return_value=configured) as location:
            self.assertEqual(_watch_directories(args, {"HOME": str(home)}), [configured])
            location.assert_called_once_with(home, key="location-screenshot")
            args.watch = [home / "Explicit"]
            location.reset_mock()
            self.assertEqual(_watch_directories(args, {"HOME": str(home)}), args.watch)
            location.assert_not_called()
        args.watch = None
        with patch("mingtu_ai.cli.macos_screencapture_location", side_effect=(None, configured)):
            self.assertEqual(_watch_directories(args, {"HOME": str(home)}), [configured])
        with patch("mingtu_ai.cli.macos_screencapture_location", return_value=None):
            self.assertEqual(_watch_directories(args, {"HOME": str(home)}), [home / "Desktop"])

    def test_mode_requires_macos(self):
        with patch("mingtu_ai.cli.sys.platform", "linux"), patch("sys.stderr", new=io.StringIO()) as error:
            with self.assertRaises(SystemExit) as result:
                main(["--screenshot-demo"])
            self.assertEqual(result.exception.code, 2)
            self.assertIn("requires macOS", error.getvalue())

    def test_cli_shows_only_the_english_hints_and_prompt_at_startup(self):
        def run_forever(stop, *, on_ready):
            on_ready()
            stop.wait(2)

        coordinator = SimpleNamespace(run_forever=run_forever, watch_directories=[Path.home()])
        output = io.StringIO()
        with (
            patch("mingtu_ai.cli.sys.platform", "darwin"),
            patch("mingtu_ai.cli.create_coordinator", return_value=nullcontext(coordinator)),
        ):
            self.assertEqual(
                main(["--screenshot-demo", "--watch", str(Path.home())],
                     stdin=io.StringIO("quit\n"), stdout=output, environ={}),
                0,
            )
        self.assertEqual(
            output.getvalue(),
            "Type pending to review suggestions or help for all commands.\n"
            "Type undo <rename ID> to restore an original filename.\n"
            "Mingtu> ",
        )

    def test_accept_shows_the_undo_command_for_the_actual_rename_id(self):
        rename = SimpleNamespace(id=42, target_path=Path("folder_structure_comparison.png"))
        coordinator = SimpleNamespace(accept_proposal=lambda *_args, **_kwargs: rename)
        output = io.StringIO()
        console = CourseConsole(
            coordinator, stdin=io.StringIO(), stdout=output,
            monitor_failed=threading.Event(), english=True,
        )
        console.onecmd("accept 1")
        self.assertEqual(
            output.getvalue(),
            "Renamed to 'folder_structure_comparison.png'.\n"
            "Type undo 42 to restore the original filename.\n",
        )

    def test_image_request_omits_filename_and_metadata(self):
        path = Path("Original Screenshot 2030-01-01 101010.png")
        item = AnalysisInput(
            source_path=path, mime_type="image/png", kind="image",
            metadata={"timestamp": "source_timestamp"}, image_paths=(path,),
        )
        runtime = SimpleNamespace(config=SimpleNamespace(model_alias="local"))
        with ScreenshotProvider(runtime) as provider:
            with patch.object(provider, "_image_data_url", return_value="data:image/png;base64,AAAA"):
                payload = provider._build_payload(item)
        self.assertNotIn(path.name, json.dumps(payload))
        self.assertNotIn("source_timestamp", json.dumps(payload))
        self.assertEqual(payload["messages"][1]["content"][1]["type"], "image_url")
        schema = payload["response_format"]["json_schema"]["schema"]["properties"]["suggested_stem"]
        self.assertEqual(schema["maxLength"], 40)
        self.assertRegex("folder_structure_comparison", schema["pattern"])
        self.assertNotRegex("folder_2030_01_01", schema["pattern"])

    def test_short_name_is_enforced_when_server_ignores_schema(self):
        suggestion = NamingSuggestion(
            suggested_stem="Folder_Structure_Comparison_2030_01_01_PM_Folder_PNG",
            detected_language="en", category="software", keywords=["folder"], confidence=0.9,
        )
        examples = {
            suggestion.suggested_stem: "folder_structure_comparison",
            "four_distinct_subject_words_extra": "four_distinct_subject_words",
            "a" * 50: "a" * 40,
        }
        with ScreenshotProvider(object()) as provider:
            for value, expected in examples.items():
                with self.subTest(value=value), patch.object(
                    LocalGemmaProvider, "analyze", return_value=suggestion.model_copy(update={"suggested_stem": value}),
                ):
                    self.assertEqual(provider.analyze(None).suggested_stem, expected)

    def test_monitor_only_passes_supported_images(self):
        screenshot = Path("Screenshot.PNG")
        photo = Path("Screenshot.jpeg")
        with patch.object(FileEventMonitor, "poll", return_value=[screenshot, Path("Recording.mov"), photo]):
            self.assertEqual(ScreenshotMonitor(object()).poll(), [screenshot, photo])
