from __future__ import annotations

from pathlib import Path
import io
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mingtu_ai.cli import (
    main,
    _ensure_macos_default_screenshot_directory,
    _watch_directories,
    build_parser,
)
from mingtu_ai.desktop_paths import (
    macos_screencapture_location,
    macos_screenshot_directory,
    pictures_directory,
    spectacle_screenshot_directory,
    xdg_config_home,
)


class DesktopPathTests(unittest.TestCase):
    def setUp(self) -> None:
        # These cover Linux XDG and KDE Spectacle files, so run that branch on
        # every host (macOS would otherwise read ~/Library/Application Support).
        patcher = patch.object(sys, "platform", "linux")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_localized_xdg_and_spectacle_folder_are_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / ".config"
            screenshots = home / "圖片" / "螢幕截圖"
            screenshots.mkdir(parents=True)
            config.mkdir()
            (config / "user-dirs.dirs").write_text(
                'XDG_PICTURES_DIR="$HOME/圖片"\n', encoding="utf-8"
            )
            (config / "spectaclerc").write_text(
                "[ImageSave]\n"
                f"lastImageSaveLocation={screenshots.as_uri()}/capture.png\n"
                "translatedScreenshotsFolder=螢幕截圖\n",
                encoding="utf-8",
            )
            environ = {"HOME": str(home), "XDG_CONFIG_HOME": str(config)}

            self.assertEqual(pictures_directory(environ), home / "圖片")
            self.assertEqual(spectacle_screenshot_directory(environ), screenshots)

    def test_translated_folder_falls_back_below_xdg_pictures(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / "custom-config"
            screenshots = home / "Pictures Local" / "Screenshots Local"
            screenshots.mkdir(parents=True)
            config.mkdir()
            (config / "user-dirs.dirs").write_text(
                'XDG_PICTURES_DIR="$HOME/Pictures Local"\n', encoding="utf-8"
            )
            (config / "spectaclerc").write_text(
                "[ImageSave]\n"
                "lastImageSaveLocation=file:///missing/location/old.png\n"
                "translatedScreenshotsFolder=Screenshots Local\n",
                encoding="utf-8",
            )
            environ = {"HOME": str(home), "XDG_CONFIG_HOME": str(config)}

            self.assertEqual(xdg_config_home(environ), config)
            self.assertEqual(spectacle_screenshot_directory(environ), screenshots)

    def test_shell_substitution_is_never_evaluated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / ".config"
            config.mkdir()
            marker = home / "must-not-exist"
            (config / "user-dirs.dirs").write_text(
                f'XDG_PICTURES_DIR="$(touch {marker})"\n', encoding="utf-8"
            )

            self.assertEqual(pictures_directory({"HOME": str(home)}), home / "Pictures")
            self.assertFalse(marker.exists())

    def test_non_file_spectacle_url_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / ".config"
            pictures = home / "Pictures"
            pictures.mkdir()
            config.mkdir()
            (config / "spectaclerc").write_text(
                "[ImageSave]\nlastImageSaveLocation=https://example.test/capture.png\n",
                encoding="utf-8",
            )
            self.assertEqual(
                spectacle_screenshot_directory({"HOME": str(home)}), pictures
            )


    def test_user_watch_directories_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / ".config"
            watch_dir = home / "Pictures" / "MyScreenshots"
            watch_dir.mkdir(parents=True)
            environ = {"HOME": str(home), "XDG_CONFIG_HOME": str(config)}

            from mingtu_ai.desktop_paths import (
                load_user_watch_directories,
                save_user_watch_directories,
                user_config_path,
            )

            self.assertEqual(load_user_watch_directories(environ), [])
            save_user_watch_directories([watch_dir], environ)

            self.assertTrue(user_config_path(environ).is_file())
            loaded = load_user_watch_directories(environ)
            self.assertEqual(loaded, [watch_dir.absolute()])


def _defaults_result(returncode: int, stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


class MacOSScreenshotFolderTests(unittest.TestCase):
    def test_unset_or_unreadable_location_is_none(self) -> None:
        home = Path("/Users/example")
        for kwargs in (
            {"return_value": _defaults_result(1)},
            {"return_value": _defaults_result(0, "\n")},
            {"side_effect": FileNotFoundError("defaults")},
            {"side_effect": subprocess.TimeoutExpired("defaults", 5)},
        ):
            with self.subTest(kwargs=kwargs), patch(
                "mingtu_ai.desktop_paths.subprocess.run", **kwargs
            ):
                self.assertIsNone(macos_screencapture_location(home))

    def test_location_reads_absolute_and_home_relative_values(self) -> None:
        home = Path("/Users/example")
        cases = (
            ("/Volumes/Shots\n", Path("/Volumes/Shots")),
            ("~/Pictures/Shots\n", home / "Pictures" / "Shots"),
            ("$HOME/Desktop\n", home / "Desktop"),
            ("relative/folder\n", None),
            ("$(touch /tmp/x)\n", None),
        )
        for stdout, expected in cases:
            with self.subTest(stdout=stdout), patch(
                "mingtu_ai.desktop_paths.subprocess.run",
                return_value=_defaults_result(0, stdout),
            ) as run:
                self.assertEqual(macos_screencapture_location(home), expected)
            self.assertEqual(
                run.call_args.args[0],
                [
                    str(Path("/usr/bin/defaults")),
                    "read",
                    "com.apple.screencapture",
                    "location",
                ],
            )

    def test_existing_user_location_wins_over_default_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            chosen = home / "My Shots"
            chosen.mkdir()
            with patch(
                "mingtu_ai.desktop_paths.macos_screencapture_location",
                return_value=chosen,
            ):
                self.assertEqual(macos_screenshot_directory({"HOME": str(home)}), chosen)

    def test_missing_or_unset_location_uses_pictures_screenshots(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            for location in (None, home / "deleted"):
                with self.subTest(location=location), patch(
                    "mingtu_ai.desktop_paths.macos_screencapture_location",
                    return_value=location,
                ):
                    self.assertEqual(
                        macos_screenshot_directory({"HOME": str(home)}),
                        home / "Pictures" / "Screenshots",
                    )

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs POSIX permissions as non-root")
    def test_unreachable_location_falls_back_to_dedicated_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            blocked = home / "blocked"
            blocked.mkdir()
            blocked.chmod(0o600)
            try:
                with patch(
                    "mingtu_ai.desktop_paths.macos_screencapture_location",
                    return_value=blocked / "shots",
                ):
                    result = macos_screenshot_directory({"HOME": str(home)})
            finally:
                blocked.chmod(0o700)

            self.assertEqual(result, home / "Pictures" / "Screenshots")

    def test_location_set_to_home_falls_back_to_dedicated_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            with patch(
                "mingtu_ai.desktop_paths.macos_screencapture_location",
                return_value=home,
            ):
                self.assertEqual(
                    macos_screenshot_directory({"HOME": str(home)}),
                    home / "Pictures" / "Screenshots",
                )

    def test_resolving_default_on_macos_never_creates_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            environ = {"HOME": str(home)}
            expected = home / "Pictures" / "Screenshots"
            with (
                patch.object(sys, "platform", "darwin"),
                patch(
                    "mingtu_ai.desktop_paths.macos_screencapture_location",
                    return_value=None,
                ),
            ):
                args = build_parser(environ).parse_args([])
                self.assertEqual(_watch_directories(args, environ), [expected])
            self.assertFalse(expected.exists())

    def test_watch_start_creates_only_the_dedicated_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            environ = {"HOME": str(home)}
            dedicated = home / "Pictures" / "Screenshots"
            other = home / "elsewhere"
            with patch.object(sys, "platform", "darwin"):
                _ensure_macos_default_screenshot_directory([other, dedicated], environ)
            self.assertTrue(dedicated.is_dir())
            self.assertFalse(other.exists())

    def test_watch_start_creates_nothing_off_macos(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            dedicated = home / "Pictures" / "Screenshots"
            with patch.object(sys, "platform", "linux"):
                _ensure_macos_default_screenshot_directory([dedicated], {"HOME": str(home)})
            self.assertFalse(dedicated.exists())

    def test_blocked_dedicated_folder_raises_os_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            (home / "Pictures").mkdir()
            (home / "Pictures" / "Screenshots").write_text("not a folder")
            with patch.object(sys, "platform", "darwin"), self.assertRaises(OSError):
                _ensure_macos_default_screenshot_directory(
                    [home / "Pictures" / "Screenshots"], {"HOME": str(home)}
                )


class MacOSWatchResolutionTests(unittest.TestCase):
    """Issue #8: one start resolves the watch folder exactly once."""

    def _run_headless(self, home: Path, locations: list[Path | None]):
        output = io.StringIO()
        with (
            patch.object(sys, "platform", "darwin"),
            patch(
                "mingtu_ai.desktop_paths.macos_screencapture_location",
                side_effect=locations,
            ) as location,
            patch("mingtu_ai.app.coordinator.ApplicationCoordinator.run_forever") as run_forever,
        ):
            code = main(["--headless"], environ={"HOME": str(home)}, stdout=output)
        return code, location, run_forever, output.getvalue()

    def test_configured_location_is_used_for_watch_and_display(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            screens = home / "Screens"
            screens.mkdir()

            # A second lookup would return "unset"; it must never happen.
            code, location, run_forever, output = self._run_headless(home, [screens, None])

            self.assertEqual(code, 0)
            self.assertEqual(location.call_count, 1)
            run_forever.assert_called_once()
            self.assertIn(str(screens), output)
            self.assertNotIn("Screenshots", output)
            self.assertFalse((home / "Pictures" / "Screenshots").exists())

    def test_unset_location_creates_and_watches_dedicated_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            screens = home / "Screens"
            screens.mkdir()
            dedicated = home / "Pictures" / "Screenshots"

            code, location, run_forever, output = self._run_headless(home, [None, screens])

            self.assertEqual(code, 0)
            self.assertEqual(location.call_count, 1)
            run_forever.assert_called_once()
            self.assertTrue(dedicated.is_dir())
            self.assertIn(str(dedicated), output)
            self.assertNotIn(str(screens), output)



if __name__ == "__main__":
    unittest.main()
