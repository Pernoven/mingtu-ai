"""One-shot llama.cpp device inventory and projector placement policy."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from typing import Literal

from mingtu_ai.config import LlamaServerConfig

CommandRunner = Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]
_MIB = 1024**2
# common/arg.cpp prints non-CPU devices, including some non-GPU accelerators.
_DEVICE = re.compile(
    r"([A-Za-z][A-Za-z0-9_.-]*): (.+) \(([0-9]{1,12}) MiB, ([0-9]{1,12}) MiB free\)"
)
_GPU = re.compile(r"(?:CUDA|HIP|ROCm|Vulkan|SYCL|Metal|MTL|OpenCL|MUSA)\d*", re.I)


@dataclass(frozen=True)
class Device:
    name: str
    description: str
    total_mib: int
    free_mib: int
    memory_kind: str
    budget_mib: int | None


@dataclass(frozen=True)
class Inventory:
    status: Literal["available", "none", "unknown"]
    reason: str
    devices: tuple[Device, ...] = ()


@dataclass(frozen=True)
class ProjectorPlan:
    target: Literal["gpu", "cpu", "disabled"]
    reason: str
    device: str | None = None
    required_mib: int | None = None


def _memory_budget(name: str, description: str, free: int) -> tuple[str, int | None]:
    if sys.platform == "darwin":
        if platform.machine() != "arm64" or not name.lower().startswith(("mtl", "metal")):
            return "未知", None
        try:
            installed = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, AttributeError):
            return "共享", None
        return "共享", min(free, installed // (2 * _MIB)) if installed > 0 else None
    # llama.cpp reports a backend budget, not the memory topology of every card.
    if re.search(r"\b(integrated|unified|iGPU|UHD|Iris)\b", description, re.I):
        return "共享", free
    if re.search(r"\b(GeForce|Quadro|Radeon RX)\b", description, re.I):
        return "獨立顯存", free
    return "未知", free


def parse_devices(output: str) -> Inventory:
    _, header, body = output.partition("Available devices:")
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if header and lines == ["(none)"]:
        return Inventory("none", "llama-server 沒有可用裝置")
    unknown = Inventory("unknown", "無法判定裝置清單格式")
    if not header or not lines:
        return unknown
    devices = []
    for line in lines:
        match = _DEVICE.fullmatch(line)
        if not match:
            return unknown
        name, description, total_text, free_text = match.groups()
        total, free = int(total_text), int(free_text)
        if free > total or any(d.name.casefold() == name.casefold() for d in devices):
            return unknown
        if not _GPU.fullmatch(name):
            continue
        kind, budget = _memory_budget(name, description, free)
        devices.append(Device(name, description, total, free, kind, budget))
    if not devices:
        return Inventory("unknown", "無法辨識 GPU 後端")
    return Inventory("available", "可用裝置", tuple(devices))


def _run(command: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=timeout, check=False,
    )


def probe_devices(binary: Path | None, runner: CommandRunner = _run) -> Inventory:
    if binary is None:
        return Inventory("unknown", "找不到 llama-server，無法判定 GPU")
    try:
        result = runner([str(binary), "--list-devices"], 5.0)
    except subprocess.TimeoutExpired:
        return Inventory("unknown", "裝置查詢逾時")
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return Inventory("unknown", "無法執行裝置查詢")
    if result.returncode:
        return Inventory("unknown", f"--list-devices 查詢失敗或不支援（代碼 {result.returncode}）")
    output = result.stdout or ""
    errors = result.stderr or ""
    inventory = parse_devices(output if "Available devices:" in output else errors)
    if inventory.status == "none" and re.search(
        r"failed to init|permission denied|access denied|operation not permitted", errors, re.I
    ):
        return Inventory("unknown", "後端初始化或權限異常，無法判定 GPU")
    return inventory


def plan_projector(config: LlamaServerConfig, inventory: Inventory | None = None) -> ProjectorPlan:
    """Only a real GPU candidate needs a probe at launch. Doctor supplies its snapshot."""
    if config.mmproj_path is None:
        return ProjectorPlan("disabled", "未設定 projector")
    if config.mmproj_offload is False:
        return ProjectorPlan("cpu", "手動指定 CPU")
    if config.mmproj_offload is True:
        return ProjectorPlan("gpu", "手動要求 GPU，由 llama.cpp 選擇裝置")
    if config.n_gpu_layers == 0:
        return ProjectorPlan("cpu", "n_gpu_layers=0")
    if inventory is None:
        inventory = probe_devices(config.binary)
    if not inventory.devices:
        return ProjectorPlan("cpu", inventory.reason)
    candidates = [d for d in inventory.devices if d.budget_mib is not None]
    if not candidates:
        return ProjectorPlan("cpu", "無法估算記憶體或未使用原生 Apple Silicon Metal")
    if config.model_path is None:
        return ProjectorPlan("cpu", "未設定主模型，無法估算需求")
    try:
        size = config.model_path.stat().st_size + config.mmproj_path.stat().st_size
    except OSError:
        return ProjectorPlan("cpu", "無法讀取模型或 projector 大小")
    required = (size + _MIB - 1) // _MIB + 1024
    best = max(candidates, key=lambda d: d.budget_mib or 0)
    if (best.budget_mib or 0) < required:
        return ProjectorPlan("cpu", f"記憶體不足，估計需要 {required} MiB", required_mib=required)
    return ProjectorPlan("gpu", f"記憶體足夠，估計需要 {required} MiB", best.name, required)
