"""Own exactly one on-demand llama-server child process."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
import ipaddress
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from typing import BinaryIO

import httpx

from mingtu_ai.config import LLAMA_SERVER_NOT_FOUND, LlamaServerConfig
from mingtu_ai.runtime.devices import ProjectorPlan, plan_projector


class RuntimeStartError(RuntimeError):
    """The owned llama-server could not become healthy."""


class RuntimeStopError(RuntimeError):
    """The owned llama-server did not shut down cleanly."""


class PortInUseError(RuntimeStartError):
    """Port 3001 is already held by some other process."""


class ModelFileError(RuntimeStartError):
    """A configured model or projector could not be opened or parsed."""


class ListenerOwnershipError(RuntimeStartError):
    """The loopback listener cannot be proven to belong to the owned child."""


class _EarlyExit(RuntimeStartError):
    """A child exited by itself during startup."""


class _ProjectorGPUError(RuntimeStartError):
    """The child reported a projector-specific GPU failure before exiting."""


class _StartupLog:
    """Drain the pipe continuously, keeping only a bounded, transient startup tail."""

    def __init__(self) -> None:
        self._tail: deque[bytes] = deque(maxlen=48)
        self._done = threading.Event()
        self._reader: threading.Thread | None = None

    def start(self, stream: BinaryIO) -> None:
        self._reader = threading.Thread(target=self._drain, args=(stream,), daemon=True)
        self._reader.start()

    def _drain(self, stream: BinaryIO) -> None:
        with stream:
            while chunk := stream.readline(4096):
                if not self._done.is_set():
                    self._tail.append(chunk)

    def discard(self) -> None:
        self._done.set()
        self._tail.clear()

    def failure(self, exit_error: _EarlyExit) -> RuntimeStartError | None:
        if self._reader is None:
            return None
        self._reader.join(timeout=1)
        if self._reader.is_alive():
            return None
        tail = b"".join(self._tail).decode("utf-8", errors="replace").lower()
        if "address already in use" in tail:
            return PortInUseError(f"{exit_error}: address already in use")
        if "failed to bind" in tail:
            return RuntimeStartError(f"{exit_error}: failed to bind")
        if re.search(r"invalid (?:gguf|magic)|failed to open .*gguf|gguf_init_from_file: failed", tail):
            return ModelFileError(f"{exit_error}: cannot read GGUF model or projector")
        if re.search(r"failed to open|no such file|permission denied", tail):
            return None
        # Generic CUDA errors and generic projector errors alone are inconclusive.
        for line in tail.splitlines():
            if not re.search(r"\b(?:mmproj|projector|clip|mtmd)\b|clip_|mtmd_", line):
                continue
            if not re.search(r"\b(?:gpu|cuda|vulkan|metal|mtl|sycl|hip|rocm|vram|opencl)", line):
                continue
            if re.search(
                r"out of (?:device )?memory|failed to (?:alloc|init|offload)|"
                r"allocation failed|offload failed|failed to load (?:mmproj|projector) on gpu",
                line,
            ):
                return _ProjectorGPUError(f"{exit_error}: GPU projector load failed")
        return None


_SOCKET_LINK = re.compile(r"^socket:\[(\d+)]$")
_TCP_LISTEN = "0A"


def _proc_ipv6_hex(address: ipaddress.IPv6Address) -> str:
    """Encode an IPv6 address as Linux renders it in ``/proc/*/net/tcp6``."""

    packed = address.packed
    return b"".join(
        packed[offset : offset + 4][::-1] for offset in range(0, 16, 4)
    ).hex().upper()


def _proc_address_candidates(host: str) -> dict[str, frozenset[str]]:
    """Return accepted proc-table encodings for one exact loopback address."""

    address = ipaddress.ip_address(host)
    if isinstance(address, ipaddress.IPv4Address):
        ipv4 = address.packed[::-1].hex().upper()
        mapped = ipaddress.IPv6Address(f"::ffff:{address}")
        return {
            "tcp": frozenset({ipv4}),
            "tcp6": frozenset({_proc_ipv6_hex(mapped)}),
        }
    return {"tcp6": frozenset({_proc_ipv6_hex(address)})}


def _process_socket_inodes(pid: int, proc_root: Path) -> set[int]:
    """Read socket inode numbers from exactly one process's file descriptors."""

    inodes: set[int] = set()
    fd_directory = proc_root / str(pid) / "fd"
    for descriptor in fd_directory.iterdir():
        try:
            target = os.readlink(descriptor)
        except FileNotFoundError:
            # File descriptors may close between directory listing and readlink.
            continue
        match = _SOCKET_LINK.fullmatch(target)
        if match is not None:
            inodes.add(int(match.group(1)))
    return inodes


def _listening_socket_inodes(
    pid: int,
    host: str,
    port: int,
    proc_root: Path,
) -> set[int]:
    """Read matching TCP LISTEN inodes from the child's network namespace."""

    candidates = _proc_address_candidates(host)
    port_hex = f"{port:04X}"
    inodes: set[int] = set()
    for table_name, addresses in candidates.items():
        table_path = proc_root / str(pid) / "net" / table_name
        try:
            lines = table_path.read_text(encoding="ascii").splitlines()
        except FileNotFoundError:
            # IPv6 may be disabled, in which case tcp6 is legitimately absent.
            if table_name == "tcp6":
                continue
            raise
        for line in lines[1:]:
            fields = line.split()
            if len(fields) < 10 or fields[3] != _TCP_LISTEN:
                continue
            try:
                address_hex, local_port = fields[1].rsplit(":", 1)
                inode = int(fields[9])
            except (ValueError, IndexError):
                continue
            if address_hex.upper() in addresses and local_port.upper() == port_hex:
                inodes.add(inode)
    return inodes


def _listener_is_owned(
    pid: int,
    host: str,
    port: int,
    *,
    proc_root: Path = Path("/proc"),
) -> bool:
    """Prove that a process owns the exact IPv4/IPv6 loopback listener.

    Linux reads ``/proc`` and macOS asks ``lsof``. Failures to inspect raise
    instead of returning ``True`` so the caller can refuse file transmission.
    """

    if sys.platform == "darwin":
        return _darwin_listener_is_owned(pid, host, port)

    if not sys.platform.startswith("linux"):
        # Windows has no ownership proof yet. This keeps the previous
        # behaviour until it can be implemented and verified on Windows.
        return pid > 0

    process_inodes = _process_socket_inodes(pid, proc_root)
    listener_inodes = _listening_socket_inodes(pid, host, port, proc_root)
    return bool(process_inodes & listener_inodes)


_DARWIN_LSOF = Path("/usr/sbin/lsof")
_LSOF_TIMEOUT_SECONDS = 5.0


def _darwin_listener_is_owned(
    pid: int,
    host: str,
    port: int,
    *,
    lsof: Path = _DARWIN_LSOF,
) -> bool:
    """Ask macOS ``lsof`` whether ``pid`` holds the exact TCP LISTEN socket.

    The absolute ``lsof`` path avoids running whatever is first on ``PATH``.
    ``lsof`` exits with 1 when nothing matches; any other failure raises.
    """

    if pid <= 0:
        return False
    address = ipaddress.ip_address(host)
    host_spec = f"[{address}]" if address.version == 6 else str(address)
    endpoint = f"{host_spec}:{port}"
    command = [
        os.fspath(lsof),
        "-nP",
        "-F",
        "pn",
        "-a",
        "-p",
        str(pid),
        f"-iTCP@{endpoint}",
        "-sTCP:LISTEN",
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_LSOF_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("lsof timed out while checking listener ownership") from exc

    if result.returncode == 1 and not result.stdout.strip():
        return False
    if result.returncode != 0:
        raise OSError(f"lsof failed with exit code {result.returncode}")

    # -F pn prints "p<pid>" before that process's "n<address>" lines.
    current_pid: int | None = None
    for line in result.stdout.splitlines():
        if line.startswith("p"):
            try:
                current_pid = int(line[1:])
            except ValueError:
                current_pid = None
        elif line.startswith("n") and current_pid == pid and line[1:] == endpoint:
            return True
    return False


def probe_server_port(host: str, port: int) -> None:
    """Try the same bind for diagnostics, initial launch and post-exit checks."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # POSIX can reuse TIME_WAIT. On Windows this could bind a live port.
        if os.name == "posix":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((host, port))
    finally:
        probe.close()


class LlamaServerRuntime:
    """Start, health-check, share, and stop an owned llama-server process.

    The runtime never discovers or terminates processes by name or port. It can
    only signal the exact :class:`subprocess.Popen` handle it created.
    """

    def __init__(self, config: LlamaServerConfig) -> None:
        self.config = config
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.RLock()
        self._idle_timer: threading.Timer | None = None
        self._active_jobs = 0
        self._queue_empty = True

    @property
    def base_url(self) -> str:
        return f"http://{self.config.host}:{self.config.port}"

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    @property
    def command(self) -> tuple[str, ...]:
        """Return the fully constrained command without starting it."""

        return self._command(plan_projector(self.config))

    def _command(self, plan: ProjectorPlan) -> tuple[str, ...]:
        if self.config.binary is None:
            raise RuntimeStartError(LLAMA_SERVER_NOT_FOUND)
        if self.config.model_path is None:
            raise RuntimeStartError("a local GGUF model_path is required")
        command = [
            str(self.config.binary),
            "--model",
            str(self.config.model_path),
            "--host",
            self.config.host,
            "--port",
            str(self.config.port),
            "--alias",
            self.config.model_alias,
            "--ctx-size",
            str(self.config.context_size),
            "--n-gpu-layers",
            str(self.config.n_gpu_layers),
            "--parallel",
            "1",
            "--fit",
            "on",
            "--jinja",
            "--reasoning",
            "off",
            "--reasoning-budget",
            "0",
            "--offline",
            "--no-webui",
        ]
        if self.config.mmproj_path is not None:
            command.extend(("--mmproj", str(self.config.mmproj_path)))
            if plan.target == "cpu":
                command.append("--no-mmproj-offload")
            elif plan.device:
                command.extend(("--mmproj-device", plan.device))
            else:
                command.append("--mmproj-offload")
        command.extend(self.config.extra_args)
        return tuple(command)

    def ensure_started(self) -> None:
        """Start the child if needed and wait for an explicit healthy response."""

        with self._lock:
            self._ensure_started_locked()

    def _ensure_started_locked(self) -> None:
        self._cancel_idle_timer_locked()
        if self._process is not None and self._process.poll() is None:
            self._assert_owned_listener(self._process)
            return
        self._process = None
        self._assert_port_available()
        self._validate_local_files()

        plan = plan_projector(self.config)
        try:
            self._launch(plan)
        except _ProjectorGPUError:
            if self.config.mmproj_offload != "auto":
                raise
            # _launch reaped our child. Never signal the owner of a new listener.
            self._wait_until_port_released()
            self._assert_port_available()
            self._launch(ProjectorPlan("cpu", "GPU 圖片編碼器載入失敗"))

    def _launch(self, plan: ProjectorPlan) -> None:
        capture = plan.target == "gpu" and self.config.mmproj_offload == "auto"
        try:
            process = subprocess.Popen(
                self._command(plan),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError as exc:
            raise RuntimeStartError("could not launch the configured llama-server") from exc

        self._process = process
        log = _StartupLog()
        try:
            if capture and process.stderr is not None:
                log.start(process.stderr)
            self._wait_until_healthy(process)
        except BaseException as exc:
            self._stop_process(process)
            if self._process is process:
                self._process = None
            if isinstance(exc, _EarlyExit) and process.poll() is not None:
                failure = log.failure(exc)
                if failure is not None:
                    raise failure from exc
            raise
        finally:
            log.discard()

    def _validate_local_files(self) -> None:
        binary = self.config.binary
        if binary is None:
            raise RuntimeStartError(LLAMA_SERVER_NOT_FOUND)
        if not binary.is_file():
            raise RuntimeStartError(f"configured llama-server binary does not exist: {binary}")
        if self.config.model_path is None or not self.config.model_path.is_file():
            raise ModelFileError("configured local GGUF model does not exist")
        if self.config.mmproj_path is not None and not self.config.mmproj_path.is_file():
            raise ModelFileError("configured local multimodal projector does not exist")

    def _assert_port_available(self) -> None:
        try:
            probe_server_port(self.config.host, self.config.port)
        except OSError as exc:
            raise PortInUseError(
                f"{self.config.host}:{self.config.port} is already in use; no process was stopped"
            ) from exc

    def _wait_until_healthy(self, process: subprocess.Popen[bytes]) -> None:
        deadline = time.monotonic() + self.config.health_timeout_seconds
        health_url = f"{self.base_url}/health"
        with httpx.Client(trust_env=False) as client:
            while time.monotonic() < deadline:
                return_code = process.poll()
                if return_code is not None:
                    raise _EarlyExit(
                        f"owned llama-server exited before becoming healthy (code {return_code})"
                    )
                try:
                    response = client.get(
                        health_url,
                        timeout=min(2.0, self.config.health_poll_seconds + 0.5),
                    )
                    if response.status_code == 200:
                        health = response.json()
                        if isinstance(health, dict) and health.get("status") == "ok":
                            self._assert_owned_listener(process)
                            return
                    if response.status_code not in {200, 503}:
                        raise RuntimeStartError(
                            f"llama-server health endpoint returned HTTP {response.status_code}"
                        )
                except httpx.TransportError:
                    pass
                except ValueError as exc:
                    raise RuntimeStartError("llama-server health response was not valid JSON") from exc
                time.sleep(self.config.health_poll_seconds)
        raise RuntimeStartError("llama-server did not become healthy before the timeout")

    def _assert_owned_listener(self, process: subprocess.Popen[bytes]) -> None:
        """Fail closed unless the platform check proves the listener is ``process``'s."""

        if process.poll() is not None:
            raise ListenerOwnershipError(
                "owned llama-server exited before listener ownership was verified"
            )
        pid = process.pid
        try:
            owned = _listener_is_owned(pid, self.config.host, self.config.port)
        except (OSError, ValueError) as exc:
            raise ListenerOwnershipError(
                "could not verify the owned llama-server listener; "
                "refusing local file transmission"
            ) from exc
        if process.poll() is not None:
            raise ListenerOwnershipError(
                "owned llama-server exited during listener ownership verification"
            )
        if not owned:
            raise ListenerOwnershipError(
                f"{self.config.host}:{self.config.port} is not owned by the launched "
                "llama-server; refusing local file transmission"
            )

    @contextmanager
    def job(self) -> Iterator[None]:
        """Keep the shared server alive while one queued inference is active."""

        with self._lock:
            self._queue_empty = False
            self._cancel_idle_timer_locked()
            self._ensure_started_locked()
            self._active_jobs += 1
        try:
            yield
        finally:
            with self._lock:
                self._active_jobs -= 1
                if self._active_jobs == 0 and self._queue_empty:
                    self._schedule_idle_shutdown_locked()

    def mark_queue_empty(self) -> None:
        """Schedule shutdown once no active inference remains."""

        with self._lock:
            self._queue_empty = True
            if self._active_jobs == 0:
                self._schedule_idle_shutdown_locked()

    def mark_queue_busy(self) -> None:
        """Cancel pending shutdown because more local tasks are queued."""

        with self._lock:
            self._queue_empty = False
            self._cancel_idle_timer_locked()

    def _schedule_idle_shutdown_locked(self) -> None:
        self._cancel_idle_timer_locked()
        if self._process is None:
            return
        self._idle_timer = threading.Timer(self.config.idle_shutdown_seconds, self.shutdown)
        self._idle_timer.daemon = True
        self._idle_timer.start()

    def _cancel_idle_timer_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def shutdown(self) -> None:
        """Stop only this runtime's Popen handle and confirm port release."""

        with self._lock:
            self._cancel_idle_timer_locked()
            process = self._process
            if process is None:
                return
            self._stop_process(process)
            self._wait_until_port_released()
            if self._process is process:
                self._process = None

    def _stop_process(self, process: subprocess.Popen[bytes]) -> None:
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=self.config.stop_timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=self.config.stop_timeout_seconds)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeStopError("owned llama-server did not exit after kill") from exc

    def _wait_until_port_released(self) -> None:
        deadline = time.monotonic() + self.config.stop_timeout_seconds
        while time.monotonic() < deadline:
            try:
                self._assert_port_available()
                return
            except PortInUseError:
                time.sleep(0.05)
        raise RuntimeStopError(
            f"{self.config.host}:{self.config.port} remained occupied after the owned process exited"
        )

    def __enter__(self) -> LlamaServerRuntime:
        self.ensure_started()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.shutdown()
