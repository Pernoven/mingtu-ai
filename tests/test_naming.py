from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import errno
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from mingtu_ai.models import AnalysisInput, NamingSuggestion
from mingtu_ai.naming import (
    GENERIC_FILENAME_RE,
    AtomicRenameUnavailableError,
    RenameError,
    build_naming_prompt,
    preserved_suffix,
    rename_noreplace,
    rename_unique,
    sanitize_stem,
)


class PromptTests(unittest.TestCase):
    def test_generic_screenshot_pattern_matching(self) -> None:
        self.assertTrue(bool(GENERIC_FILENAME_RE.search("螢幕截圖_20260905_123456")))
        self.assertTrue(bool(GENERIC_FILENAME_RE.search("Screenshot_2026-09-05")))
        self.assertTrue(bool(GENERIC_FILENAME_RE.search("Selection_001")))
        self.assertFalse(bool(GENERIC_FILENAME_RE.search("PyTorch_CUDA_OOM_Report")))

    def test_build_naming_prompt_adds_generic_note_and_image_guidance(self) -> None:
        generic_item = AnalysisInput(
            source_path=Path("螢幕截圖_20260905_123456.png"),
            mime_type="image/png",
            kind="image",
            image_paths=(Path("螢幕截圖_20260905_123456.png"),),
        )
        prompt = build_naming_prompt(generic_item)
        self.assertIn("Uninformative generic screenshot", prompt)
        self.assertIn("Attached image payload provided for vision analysis", prompt)
        self.assertIn("NEVER return generic placeholder terms like \"螢幕截圖\"", prompt)


class SanitizingTests(unittest.TestCase):
    def test_unicode_terms_are_preserved_and_unsafe_runs_collapse(self) -> None:
        self.assertEqual(
            sanitize_stem("  PyTorch/CUDA:\x00  記憶體***不足  "),
            "PyTorch_CUDA_記憶體_不足",
        )
        self.assertEqual(sanitize_stem("C++ #error"), "C++_#error")

    def test_empty_result_uses_safe_fallback(self) -> None:
        self.assertEqual(sanitize_stem("///", fallback="old name"), "old_name")

    def test_compound_extension_fallback_does_not_duplicate_tar(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "archive.tar.gz"
            source.write_bytes(b"archive")
            result = rename_unique(source, "///")
            self.assertEqual(result.name, "archive.tar.gz")

    def test_compound_suffix_is_preserved(self) -> None:
        self.assertEqual(preserved_suffix(Path("archive.tar.gz")), ".tar.gz")
        self.assertEqual(preserved_suffix(Path("report.final.pdf")), ".pdf")


class RenameTests(unittest.TestCase):
    def test_atomic_primitive_fails_closed_without_renameat2(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.txt"
            target = root / "target.txt"
            source.write_bytes(b"original")

            with (
                patch("mingtu_ai.naming.files.sys.platform", "linux"),
                patch("mingtu_ai.naming.files.ctypes.CDLL", return_value=SimpleNamespace()),
                self.assertRaisesRegex(AtomicRenameUnavailableError, "unavailable"),
            ):
                rename_noreplace(source, target)

            self.assertEqual(source.read_bytes(), b"original")
            self.assertFalse(target.exists())

    def test_atomic_primitive_refuses_enosys_and_einval_fallbacks(self) -> None:
        class UnsupportedRenameAt2:
            def __call__(self, *_args):
                return -1

        for error_number in (errno.ENOSYS, errno.EINVAL):
            with self.subTest(error_number=error_number), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / "source.txt"
                target = root / "target.txt"
                source.write_bytes(b"original")
                libc = SimpleNamespace(renameat2=UnsupportedRenameAt2())

                with (
                    patch("mingtu_ai.naming.files.sys.platform", "linux"),
                    patch("mingtu_ai.naming.files.ctypes.CDLL", return_value=libc),
                    patch("mingtu_ai.naming.files.ctypes.get_errno", return_value=error_number),
                    self.assertRaisesRegex(AtomicRenameUnavailableError, "does not support"),
                ):
                    rename_noreplace(source, target)

                self.assertEqual(source.read_bytes(), b"original")
                self.assertFalse(target.exists())

    def test_conflict_increments_without_overwriting(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "capture.png"
            occupied = root / "建議檔名.png"
            source.write_bytes(b"new")
            occupied.write_bytes(b"old")

            result = rename_unique(source, "建議檔名")

            self.assertEqual(result.name, "建議檔名_2.png")
            self.assertEqual(result.read_bytes(), b"new")
            self.assertEqual(occupied.read_bytes(), b"old")

    def test_concurrent_renames_claim_different_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = [root / "one.png", root / "two.png"]
            for index, source in enumerate(sources):
                source.write_bytes(str(index).encode())

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda path: rename_unique(path, "same"), sources))

            self.assertEqual({path.name for path in results}, {"same.png", "same_2.png"})
            self.assertEqual({path.read_bytes() for path in results}, {b"0", b"1"})

    def test_long_unicode_name_stays_within_filesystem_byte_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "capture.png"
            source.write_bytes(b"image")
            result = rename_unique(source, "圖" * 120)
            self.assertLessEqual(len(result.name.encode("utf-8")), 255)
            self.assertEqual(result.suffix, ".png")

    def test_long_unicode_collision_reserves_bytes_for_counter(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "capture.tar.gz"
            source.write_bytes(b"new")
            first = root / (("圖" * 82) + "a.tar.gz")
            first.write_bytes(b"old")

            result = rename_unique(source, ("圖" * 82) + "a")

            self.assertLessEqual(len(os.fsencode(result.name)), os.pathconf(root, "PC_NAME_MAX"))
            self.assertTrue(result.name.endswith("_2.tar.gz"))
            self.assertEqual(result.read_bytes(), b"new")
            self.assertEqual(first.read_bytes(), b"old")

    def test_suffix_and_counter_that_exceed_name_max_fail_before_move(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "capture.tar.gz"
            occupied = root / "a.tar.gz"
            source.write_bytes(b"unchanged")
            occupied.write_bytes(b"occupied")

            with (
                patch("mingtu_ai.naming.files.os.pathconf", return_value=8),
                self.assertRaises(RenameError),
            ):
                rename_unique(source, "a")

            self.assertEqual(source.read_bytes(), b"unchanged")
            self.assertEqual(occupied.read_bytes(), b"occupied")


class MacOSRenameTests(unittest.TestCase):
    def _make_pair(self, root: Path) -> tuple[Path, Path]:
        source = root / "source.txt"
        target = root / "target.txt"
        source.write_bytes(b"new")
        return source, target

    def test_missing_renameatx_np_fails_closed_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, target = self._make_pair(Path(directory))
            with (
                patch("mingtu_ai.naming.files.sys.platform", "darwin"),
                patch("mingtu_ai.naming.files.ctypes.CDLL", return_value=SimpleNamespace()),
                patch("mingtu_ai.naming.files.os.rename") as fallback_rename,
                self.assertRaisesRegex(AtomicRenameUnavailableError, "unavailable"),
            ):
                rename_noreplace(source, target)

            fallback_rename.assert_not_called()
            self.assertEqual(source.read_bytes(), b"new")
            self.assertFalse(target.exists())

    def test_unsupported_filesystem_and_other_errors_never_fall_back(self) -> None:
        cases = (
            (errno.ENOTSUP, AtomicRenameUnavailableError),
            (errno.EINVAL, OSError),
            (errno.EBADF, OSError),
            (errno.EEXIST, FileExistsError),
        )
        for error_number, expected in cases:
            with self.subTest(error_number=error_number), tempfile.TemporaryDirectory() as directory:
                source, target = self._make_pair(Path(directory))
                libc = SimpleNamespace(renameatx_np=lambda *_args: -1)
                with (
                    patch("mingtu_ai.naming.files.sys.platform", "darwin"),
                    patch("mingtu_ai.naming.files.ctypes.CDLL", return_value=libc),
                    patch("mingtu_ai.naming.files.ctypes.get_errno", return_value=error_number),
                    patch("mingtu_ai.naming.files.os.rename") as fallback_rename,
                    self.assertRaises(expected),
                ):
                    rename_noreplace(source, target)

                fallback_rename.assert_not_called()
                self.assertEqual(source.read_bytes(), b"new")
                self.assertFalse(target.exists())

    def test_passes_darwin_at_fdcwd_and_rename_excl(self) -> None:
        calls = []

        def fake_renameatx_np(*args):
            calls.append(args)
            return 0

        with (
            patch("mingtu_ai.naming.files.sys.platform", "darwin"),
            patch(
                "mingtu_ai.naming.files.ctypes.CDLL",
                return_value=SimpleNamespace(renameatx_np=fake_renameatx_np),
            ),
        ):
            result = rename_noreplace("a.txt", "b.txt")

        self.assertEqual(result, Path("b.txt"))
        self.assertEqual(calls, [(-2, b"a.txt", -2, b"b.txt", 4)])

    @unittest.skipUnless(sys.platform == "darwin", "needs the real macOS renameatx_np")
    def test_real_macos_rename_refuses_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, target = self._make_pair(Path(directory))
            target.write_bytes(b"old")

            with self.assertRaises(FileExistsError):
                rename_noreplace(source, target)

            self.assertEqual(source.read_bytes(), b"new")
            self.assertEqual(target.read_bytes(), b"old")

    @unittest.skipUnless(sys.platform == "darwin", "needs the real macOS renameatx_np")
    def test_real_macos_rename_accepts_relative_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, _target = self._make_pair(Path(directory))
            previous = os.getcwd()
            os.chdir(directory)
            try:
                result = rename_noreplace("source.txt", "renamed.txt")
            finally:
                os.chdir(previous)

            self.assertEqual(result, Path("renamed.txt"))
            self.assertFalse(source.exists())
            self.assertEqual((Path(directory) / "renamed.txt").read_bytes(), b"new")


class SuggestionContractTests(unittest.TestCase):
    def test_valid_json_is_accepted(self) -> None:
        suggestion = NamingSuggestion.model_validate_json(
            '{"suggested_stem":"PyTorch_CUDA_OutOfMemory","detected_language":"zh-Hant",'
            '"category":"software_error","keywords":["PyTorch","CUDA"],"confidence":0.92}'
        )
        self.assertEqual(suggestion.category, "software_error")

    def test_model_names_must_be_english(self) -> None:
        fields = {
            "detected_language": "zh-Hant",
            "category": "document",
            "keywords": ["租約"],
            "confidence": 0.9,
        }
        for stem in ("Rental_Contract_2027", "C++_Notes", "Python3.13_Setup", "2027 Plan", "A", "A" * 120):
            with self.subTest(stem):
                self.assertEqual(NamingSuggestion(suggested_stem=stem, **fields).suggested_stem, stem)
        for stem in ("租屋契約書", "Rental_契约", "Café_Menu", "京都_Trip", "_Draft", "Plan\n", "Plan ", "A" * 121):
            with self.subTest(stem), self.assertRaises(ValidationError):
                NamingSuggestion(suggested_stem=stem, **fields)

        # llama-server enforces the same rule while the model is generating.
        schema = NamingSuggestion.model_json_schema()
        self.assertIn("pattern", schema["properties"]["suggested_stem"])
        # The model must copy the original words before it translates them.
        order = list(schema["properties"])
        self.assertLess(order.index("keywords"), order.index("suggested_stem"))

    def test_prompt_asks_for_english_names(self) -> None:
        item = AnalysisInput(source_path=Path("notes.txt"), mime_type="text/plain", kind="text", text="租屋契約書")
        prompt = build_naming_prompt(item)
        self.assertIn("in English only", prompt)
        self.assertNotIn("in the content's language", prompt)

    def test_extra_or_coerced_fields_are_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            NamingSuggestion.model_validate_json(
                '{"suggested_stem":"name","detected_language":"en",'
                '"category":"document","keywords":["name"],"confidence":"0.9"}'
            )
        with self.assertRaises(ValidationError):
            NamingSuggestion.model_validate_json(
                '{"suggested_stem":"name","detected_language":"en",'
                '"category":"document","keywords":["name"],"confidence":0.9,"extra":true}'
            )


if __name__ == "__main__":
    unittest.main()
