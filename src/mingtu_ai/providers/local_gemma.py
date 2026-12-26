"""Strict local Gemma client for llama.cpp's OpenAI-compatible endpoint."""

from __future__ import annotations

import base64
import mimetypes
import os
from pathlib import Path
import stat
import time
from typing import Any

import httpx
from pydantic import ValidationError

from mingtu_ai.config import ProviderConfig
from mingtu_ai.adapters.models import AdapterError
from mingtu_ai.adapters.secure_input import open_regular_file, read_bounded
from mingtu_ai.models import AnalysisInput, NamingSuggestion
from mingtu_ai.naming import build_naming_prompt
from mingtu_ai.queue import TaskFailure
from mingtu_ai.runtime import ListenerOwnershipError, LlamaServerRuntime, ModelFileError, PortInUseError


class ProviderError(TaskFailure):
    """Local inference failed without changing the source file."""


class ProviderInputError(ProviderError):
    """The adapted local input is missing or unsafe to send."""


_TRANSPORT_CODES = {
    httpx.ConnectError: "connect_error",
    httpx.ConnectTimeout: "connect_timeout",
    httpx.ReadTimeout: "read_timeout",
    httpx.WriteTimeout: "write_timeout",
    httpx.PoolTimeout: "pool_timeout",
}


def _decode_suggestion(response: httpx.Response) -> NamingSuggestion | str:
    """Return a suggestion or a fixed reason code, never model text."""
    try:
        body = response.json()
    except ValueError:
        return "response_json"
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return "missing_content"
    if not isinstance(content, str):
        return "content_type"
    try:
        return NamingSuggestion.model_validate_json(content)
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_context=False)[0]
        return "content_json" if first["type"] == "json_invalid" else "schema_validation"


class LocalGemmaProvider:
    """Analyze adapted content through one managed local llama-server."""

    def __init__(
        self,
        runtime: LlamaServerRuntime,
        config: ProviderConfig | None = None,
        *,
        client: httpx.Client | None = None,
        english_errors: bool = False,
    ) -> None:
        self.runtime = runtime
        self.config = config or ProviderConfig()
        self._client = client or httpx.Client(trust_env=False)
        self._owns_client = client is None
        self._english_errors = english_errors

    def analyze(self, item: AnalysisInput) -> NamingSuggestion:
        """Return a validated suggestion; never rename or write ``item``."""

        payload = self._build_payload(item)
        timeout = self.config.request_timeout_seconds
        failures = []
        # Reuse the bytes but check listener ownership before each POST.
        for number in (1, 2):
            try:
                with self.runtime.job():
                    started = time.monotonic()
                    result = self._request(payload, timeout)
                    timeout -= time.monotonic() - started
            except Exception as exc:
                # A startup or ownership failure must never trigger a new request.
                code = {
                    ListenerOwnershipError: "listener_ownership",
                    PortInUseError: "port_in_use",
                    ModelFileError: "model_file",
                }
                result = {"stage": "runtime", "code": code.get(type(exc), "runtime_error")}

            if isinstance(result, NamingSuggestion):
                return result
            failures.append({"attempt": number, **result})
            retryable = result["stage"] == "response" or result["code"] in {"connect_error", "connect_timeout"}
            if not retryable or timeout <= 0:
                break

        count = len(failures)
        message = self._failure_message(failures[-1], count)
        raise ProviderError(message, attempts=failures, attempt_count=count)

    def _failure_message(self, failure: dict, count: int) -> str:
        if self._english_errors:
            hint = {
                "response": "The model returned an invalid suggestion. Try capturing the image again.",
                "request": "The local inference request failed. Check llama-server and try again.",
                "runtime": "The local model server is unavailable. Check the model and server settings.",
            }[failure["stage"]]
            if failure["code"] == "model_file":
                hint = "Check that the model and projector are readable GGUF files."
            elif failure["code"] == "port_in_use":
                hint = "Port 3001 is already in use. Close the other demo session and try again."
            attempts = "attempt" if count == 1 else "attempts"
            return f"Analysis failed after {count} {attempts}. {hint}"

        hint = {
            "response": "模型回覆格式不符，可稍後用 --once 重新分析",
            "request": "本機推論請求失敗，請檢查 llama-server 的狀態",
            "runtime": "本機模型服務無法使用，請執行 --doctor 檢查設定與連接埠",
        }[failure["stage"]]
        if failure["code"] == "model_file":
            hint = "模型或 projector 檔案無法讀取，請檢查路徑與 GGUF 格式"
        elif failure["code"] == "port_in_use":
            hint = "127.0.0.1:3001 已被占用，未停止其他程序"
        return f"分析失敗（已嘗試 {count} 次）：{hint}。原檔未變更。"

    def _request(self, payload: dict[str, Any], timeout: float) -> NamingSuggestion | dict:
        """Classify only known failures; never retain exception bodies or input."""
        try:
            response = self._client.post(
                f"{self.runtime.base_url}/v1/chat/completions", json=payload, timeout=timeout,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            return {"stage": "request", "code": "http_status", "http_status": exc.response.status_code}
        except httpx.HTTPError as exc:
            return {"stage": "request", "code": _TRANSPORT_CODES.get(type(exc), "transport_error")}

        decoded = _decode_suggestion(response)
        if isinstance(decoded, str):
            return {"stage": "response", "code": decoded}
        return decoded

    def _build_payload(self, item: AnalysisInput) -> dict[str, Any]:
        if len(item.image_paths) > self.config.max_images:
            raise ProviderInputError("adapted input contains too many images")
        if item.image_file_descriptors and (
            len(item.image_file_descriptors) != len(item.image_paths)
        ):
            raise ProviderInputError("adapted image descriptor mapping is invalid")

        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": build_naming_prompt(item, max_text_chars=self.config.max_text_chars),
            }
        ]
        descriptors = item.image_file_descriptors or (None,) * len(item.image_paths)
        for image_path, descriptor in zip(item.image_paths, descriptors, strict=True):
            content.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": self._image_data_url(image_path, descriptor=descriptor)
                    },
                }
            )

        return {
            "model": self.runtime.config.model_alias,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a local file-naming engine. Understand the true semantic context "
                        "and purpose of the file. Identify specific entities, exact models, error "
                        "causes, software titles, or document topics. Never return generic scene "
                        "captions like 'white_car_on_road' or generic names like '螢幕截圖' or "
                        "'Screenshot'. Return exactly one JSON object matching the schema and no prose."
                    ),
                },
                {"role": "user", "content": content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "naming_suggestion",
                    "strict": True,
                    "schema": NamingSuggestion.model_json_schema(),
                },
            },
            "chat_template_kwargs": {"enable_thinking": False},
            "reasoning_effort": "none",
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": False,
        }

    def _image_data_url(
        self,
        image_path: Path,
        *,
        descriptor: int | None = None,
    ) -> str:
        """Encode one regular image through a bounded descriptor-based read."""

        path = Path(image_path)
        mime_type, _encoding = mimetypes.guess_type(path.name)
        if mime_type is None or not mime_type.startswith("image/"):
            raise ProviderInputError("adapted image has an unsupported filename extension")

        try:
            if descriptor is None:
                with open_regular_file(path) as opened:
                    image_bytes = self._read_descriptor_image(opened.fd)
            else:
                duplicate = os.dup(descriptor)
                try:
                    image_bytes = self._read_descriptor_image(duplicate)
                finally:
                    os.close(duplicate)
        except (OSError, AdapterError) as exc:
            raise ProviderInputError("adapted image could not be read") from exc
        encoded = base64.b64encode(image_bytes).decode("ascii")
        return f"data:{mime_type};base64,{encoded}"

    def _read_descriptor_image(self, descriptor: int) -> bytes:
        """Read one stable regular-file descriptor without unbounded allocation."""

        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ProviderInputError("adapted image must be a regular local file")
        if before.st_size > self.config.max_image_bytes:
            raise ProviderInputError("adapted image exceeds the configured size limit")
        payload, truncated = read_bounded(descriptor, self.config.max_image_bytes)
        after = os.fstat(descriptor)
        if (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        ) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ):
            raise ProviderInputError("adapted image changed while it was being read")
        if truncated:
            raise ProviderInputError("adapted image exceeds the configured size limit")
        return payload

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> LocalGemmaProvider:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()
