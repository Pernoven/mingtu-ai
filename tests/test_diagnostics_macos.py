from __future__ import annotations

import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from mingtu_ai.diagnostics import CheckStatus
from mingtu_ai.diagnostics.doctor import check_gpu, check_macos_metal_gpu


def _result(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


def _profiler_json(*gpus: dict[str, str]) -> str:
    return json.dumps({"SPDisplaysDataType": list(gpus)})


APPLE_M5 = {
    "_name": "Apple M5",
    "sppci_model": "Apple M5",
    "spdisplays_mtlgpufamilysupport": "spdisplays_metal4",
}


class MacOSMetalGpuTests(unittest.TestCase):
    def test_check_gpu_uses_metal_on_macos_without_nvidia_smi(self) -> None:
        calls = []

        def runner(command, timeout):
            calls.append((list(command), timeout))
            return _result(0, _profiler_json(APPLE_M5))

        def which(_name):
            self.fail("nvidia-smi must not be looked up on macOS")

        with patch.object(sys, "platform", "darwin"):
            result = check_gpu(runner=runner, which=which)

        self.assertEqual(result.status, CheckStatus.PASS)
        self.assertEqual(result.summary, "Apple M5（Metal 4）")
        self.assertEqual(result.details["backend"], "metal")
        self.assertEqual(
            calls, [(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"], 10.0)]
        )

    def test_check_gpu_keeps_nvidia_path_off_macos(self) -> None:
        with patch.object(sys, "platform", "linux"):
            result = check_gpu(runner=lambda *_args: _result(0), which=lambda _name: None)
        self.assertEqual(result.status, CheckStatus.FAIL)
        self.assertIn("nvidia-smi", result.summary)

    def test_gpu_explicitly_without_metal_fails(self) -> None:
        for gpu in (
            {"_name": "Old GPU", "spdisplays_metal": "spdisplays_notsupported"},
            {"_name": "Odd GPU", "spdisplays_mtlgpufamilysupport": "spdisplays_none"},
        ):
            with self.subTest(gpu=gpu):
                result = check_macos_metal_gpu(
                    runner=lambda *_args, gpu=gpu: _result(0, _profiler_json(gpu))
                )
                self.assertEqual(result.status, CheckStatus.FAIL)
                self.assertIn("Metal", result.summary)

    def test_older_macos_metal_keys_pass(self) -> None:
        for value in ("spdisplays_supported", "spdisplays_metalfamily_mac2"):
            with self.subTest(value=value):
                gpu = {"sppci_model": "Intel Iris", "spdisplays_metal": value}
                result = check_macos_metal_gpu(
                    runner=lambda *_args, gpu=gpu: _result(0, _profiler_json(gpu))
                )
                self.assertEqual(result.status, CheckStatus.PASS)
                self.assertEqual(result.summary, "Intel Iris（Metal）")

    def test_missing_metal_information_or_odd_json_warns(self) -> None:
        outputs = (
            _profiler_json({"_name": "No Metal key"}),
            _profiler_json(),
            json.dumps({}),
            json.dumps([APPLE_M5]),
            json.dumps({"SPDisplaysDataType": "not a list"}),
            json.dumps({"SPDisplaysDataType": ["text", 3]}),
            _profiler_json({"_name": "Odd", "spdisplays_mtlgpufamilysupport": 4}),
        )
        for stdout in outputs:
            with self.subTest(stdout=stdout):
                result = check_macos_metal_gpu(runner=lambda *_args, out=stdout: _result(0, out))
                self.assertEqual(result.status, CheckStatus.WARN)

    def test_multiple_metal_gpus_are_all_listed(self) -> None:
        discrete = {"sppci_model": "AMD Radeon Pro", "spdisplays_mtlgpufamilysupport": "spdisplays_metal3"}
        result = check_macos_metal_gpu(
            runner=lambda *_args: _result(0, _profiler_json(APPLE_M5, discrete))
        )
        self.assertEqual(result.status, CheckStatus.PASS)
        self.assertEqual(result.summary, "Apple M5（Metal 4）、AMD Radeon Pro（Metal 3）")

    def test_query_failures_warn_instead_of_failing(self) -> None:
        def raises(exc):
            def runner(*_args):
                raise exc
            return runner

        runners = (
            raises(FileNotFoundError("system_profiler")),
            raises(subprocess.TimeoutExpired("system_profiler", 10)),
            lambda *_args: _result(1, stderr="denied"),
            lambda *_args: _result(0, "not json"),
        )
        for runner in runners:
            with self.subTest(runner=runner):
                result = check_macos_metal_gpu(runner=runner)
                self.assertEqual(result.status, CheckStatus.WARN)

    @unittest.skipUnless(sys.platform == "darwin", "needs the real macOS system_profiler")
    def test_real_system_profiler_reports_this_mac(self) -> None:
        from mingtu_ai.diagnostics.doctor import _run_command

        result = check_macos_metal_gpu(runner=_run_command)
        # WARN is allowed when a sandbox denies system_profiler.
        self.assertIn(result.status, {CheckStatus.PASS, CheckStatus.FAIL, CheckStatus.WARN})
        if result.status is CheckStatus.PASS:
            self.assertIn("Metal", result.summary)


if __name__ == "__main__":
    unittest.main()
