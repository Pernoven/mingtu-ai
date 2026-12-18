"""Device discovery, CLI policy and owned-child recovery without a physical GPU."""

from __future__ import annotations

import errno
import io
import socket
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from mingtu_ai.cli import _config_from_args, build_parser, main
from mingtu_ai.config import LlamaServerConfig
from mingtu_ai.diagnostics import CheckStatus, DoctorReport, check_gpu
from mingtu_ai.diagnostics.doctor import _probe_port
from mingtu_ai.runtime import LlamaServerRuntime, RuntimeStartError, RuntimeStopError
from mingtu_ai.runtime.devices import parse_devices
from tests.test_runtime import FakeProcess


AMD = "Vulkan0: AMD Radeon RX 7900 (16384 MiB, 14220 MiB free)"
INTEL = "SYCL0: Intel(R) Iris Xe Graphics (8192 MiB, 6000 MiB free)"
FAILURE = b"clip_ctx: failed to initialize \"Vulkan0\" backend\n"


def listing(*rows):
    return subprocess.CompletedProcess([], 0, "Available devices:\n  " + "\n  ".join(rows), "")


class GpuTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.binary = root / "custom-server"
        self.model = root / "model.gguf"
        self.projector = root / "mmproj.gguf"
        for path in [self.model, self.projector, self.binary]:
            path.write_bytes(b"GGUF")
        self.config = LlamaServerConfig(
            binary=self.binary, model_path=self.model, mmproj_path=self.projector,
        )
        self.runtime = LlamaServerRuntime(self.config)

    def diagnose(self, runner):
        result = check_gpu(config=self.config, runner=runner, which=Mock(side_effect=AssertionError))
        runner.assert_called_once_with([str(self.binary), "--list-devices"], 5.0)
        report = DoctorReport((result,))
        encoded = json.loads(json.dumps(report.to_dict()))["checks"][0]
        self.assertIn(encoded["summary"], report.render_text())
        self.assertIn(encoded["details"]["projector"]["reason"], report.render_text())
        return result

    def test_amd_and_intel_without_vendor_tools(self):
        for system, row, device, kind in (
            ("linux", AMD, "Vulkan0", "獨立顯存"),
            ("win32", INTEL, "SYCL0", "共享"),
        ):
            with (
                self.subTest(system=system), patch("sys.platform", system),
                patch("shutil.which", side_effect=AssertionError),
                patch("subprocess.run", return_value=listing(row)) as run,
            ):
                result = self.diagnose(Mock(return_value=listing(row)))
                self.assertEqual(result.status, CheckStatus.PASS)
                self.assertEqual(result.details["devices"][0]["memory_kind"], kind)
                self.assertEqual(result.details["projector"]["device"], device)
                command = self.runtime.command
                self.assertEqual(command[command.index("--mmproj-device") + 1], device)
                self.assertEqual(run.call_args.args[0], [str(self.binary), "--list-devices"])
                self.assertEqual(run.call_args.kwargs["timeout"], 5.0)

    @patch("sys.platform", "linux")
    def test_multi_gpu_uses_budget_of_selected_device_only(self):
        busy = "CUDA0: NVIDIA GeForce (24576 MiB, 512 MiB free)"
        with patch("subprocess.run", return_value=listing(busy, INTEL, AMD)):
            report = self.diagnose(Mock(return_value=listing(busy, INTEL, AMD)))
            self.assertEqual(len(report.details["devices"]), 3)
            self.assertEqual(report.details["projector"]["device"], "Vulkan0")
            self.assertIn("Vulkan0", self.runtime.command)
            self.assertNotIn("--device", self.runtime.command)
        with patch("subprocess.run", return_value=listing(busy, busy.replace("CUDA0", "CUDA1"))):
            self.assertIn("--no-mmproj-offload", self.runtime.command)

    @patch("sys.platform", "linux")
    def test_cpu_only_unknown_and_insufficient_are_distinct(self):
        for result, status, reason in (
            (listing("(none)"), "none", "沒有可用裝置"),
            (listing("CUDA0: GPU (8192 MiB, 1024 MiB free)"), "available", "不足"),
            (listing("unexpected format"), "unknown", "格式"),
            (subprocess.CompletedProcess([], 1, "", "invalid argument"), "unknown", "不支援"),
            (subprocess.CompletedProcess([], 0, listing("(none)").stdout, "permission denied"),
             "unknown", "權限"),
            (subprocess.TimeoutExpired([], 5), "unknown", "逾時"),
            (OSError(), "unknown", "無法執行"),
        ):
            kwargs = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
            with self.subTest(result=result), patch("subprocess.run", **kwargs):
                report = self.diagnose(Mock(**kwargs))
                self.assertEqual(report.details["status"], status)
                self.assertIn(reason, report.summary)
                self.assertEqual(report.details["projector"]["target"], "cpu")
                self.assertIn("--no-mmproj-offload", self.runtime.command)

    def test_untrusted_or_ambiguous_device_names_are_not_arguments(self):
        for row in ("--port: device", "CUDA0,CUDA1: cards", "RPC0: remote"):
            self.assertFalse(parse_devices(listing(row + " (8192 MiB, 6000 MiB free)").stdout).devices)
        self.assertFalse(parse_devices(listing(AMD, AMD).stdout).devices)

    def test_no_projector_or_zero_layers_does_not_probe_on_start(self):
        with patch("subprocess.run", side_effect=AssertionError):
            self.config.n_gpu_layers = 0
            self.assertIn("--no-mmproj-offload", self.runtime.command)
            self.config.mmproj_offload = True
            self.assertIn("--mmproj-offload", self.runtime.command)
            self.config.mmproj_path = None
            self.assertFalse(any("mmproj" in part for part in self.runtime.command))

    def test_cli_modes_reach_doctor_and_runtime(self):
        args = ["--model", str(self.model), "--mmproj", str(self.projector),
                "--llama-server", str(self.binary)]
        for mode, setting in (("auto", "auto"), ("cpu", False), ("gpu", True)):
            with self.subTest(mode=mode), patch("mingtu_ai.cli.run_doctor") as doctor:
                argv = [*args, "--mmproj-offload", mode]
                doctor.return_value = DoctorReport(())
                main(["--doctor", *argv], stdout=io.StringIO(), environ={})
                self.assertEqual(doctor.call_args.kwargs["mmproj_offload"], setting)
                config = _config_from_args(build_parser().parse_args(argv), {}).llama
                self.assertEqual(config.mmproj_offload, setting)
                self.assertEqual(config.n_gpu_layers, "auto")

    def start_with_exit(self, message, *, second_exit=False, port_busy=False):
        first = FakeProcess(running=False)
        first.return_code = 1
        first.stderr = io.BytesIO(message)
        second = FakeProcess(running=not second_exit)
        events = []

        def spawn(command, **kwargs):
            events.append(command)
            return first if len(events) == 1 else second

        def released():
            self.assertIsNotNone(first.poll())
            self.assertTrue(first.stderr.closed)
            events.append("released")
            if port_busy:
                raise RuntimeStopError("occupied")

        health = self.runtime._wait_until_healthy
        def wait(process):
            if process.poll() is not None:
                health(process)

        self.events = events
        with (
            patch("sys.platform", "linux"),
            patch("subprocess.run", return_value=listing(AMD)) as probe,
            patch("subprocess.Popen", side_effect=spawn),
            patch.object(self.runtime, "_assert_port_available"),
            patch.object(self.runtime, "_wait_until_port_released", side_effect=released),
            patch.object(self.runtime, "_wait_until_healthy", side_effect=wait),
        ):
            try:
                self.runtime.ensure_started()
            finally:
                self.assertFalse(first.terminated or first.killed)
                self.assertLessEqual(probe.call_count, 1)
                first.stderr.close()

    def test_gpu_projector_failure_retries_once_after_exit_and_release(self):
        self.start_with_exit(FAILURE)
        initial, release, retry = self.events
        self.assertIn("Vulkan0", initial)
        self.assertEqual(release, "released")
        self.assertIn("--no-mmproj-offload", retry)
        self.assertNotIn("--mmproj-device", retry)
        self.assertEqual(retry[retry.index("--n-gpu-layers") + 1], "auto")

    def test_posix_doctor_and_restart_both_allow_time_wait_but_reject_live_port(self):
        probe = Mock()
        with patch("os.name", "posix"), patch("socket.socket", return_value=probe):
            self.assertEqual(_probe_port("127.0.0.1", 3001), errno.ECONNREFUSED)
            self.runtime._assert_port_available()
            self.assertEqual(probe.setsockopt.call_count, 2)
            probe.setsockopt.assert_called_with(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind.side_effect = OSError(errno.EADDRINUSE, "live listener")
            self.assertEqual(_probe_port("127.0.0.1", 3001), errno.EADDRINUSE)
            with self.assertRaises(RuntimeStartError):
                self.runtime._assert_port_available()

    def test_windows_probe_does_not_reuse_a_live_port(self):
        probe = Mock()
        with patch("os.name", "nt"), patch("socket.socket", return_value=probe):
            self.runtime._wait_until_port_released()
        probe.setsockopt.assert_not_called()
        probe.bind.assert_called_once_with(("127.0.0.1", 3001))

    def test_second_exit_does_not_recurse(self):
        with self.assertRaises(RuntimeStartError):
            self.start_with_exit(b"mmproj: CUDA out of memory", second_exit=True)
        self.assertEqual(len(self.events), 3)
        self.assertIsNone(self.runtime._process)

    def test_no_retry_if_port_not_released(self):
        with self.assertRaisesRegex(RuntimeStopError, "occupied"):
            self.start_with_exit(FAILURE, port_busy=True)
        self.assertEqual(len(self.events), 2)

    def test_no_retry_on_unrelated_or_indeterminate_failure_or_manual_gpu(self):
        for error in (b"CUDA out of memory", b"failed to load mmproj: invalid GGUF",
                      b"failed to bind", b"clip using CUDA0 backend\nfailed to load model",
                      FAILURE + b"address already in use"):
            with self.subTest(error=error), self.assertRaisesRegex(RuntimeStartError, "code 1"):
                self.start_with_exit(error)
            self.assertEqual(len(self.events), 1)
        self.config.mmproj_offload = True
        with self.assertRaisesRegex(RuntimeStartError, "code 1"):
            self.start_with_exit(FAILURE)
        self.assertEqual(len(self.events), 1)
