from __future__ import annotations

from contextlib import contextmanager, nullcontext
import base64
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import httpx

from mingtu_ai.app import ApplicationCoordinator
from mingtu_ai.cli import main
from mingtu_ai.config import LlamaServerConfig, ProviderConfig
from mingtu_ai.course import CourseConsole
from mingtu_ai.history import EventType, HistoryStore
from mingtu_ai.notifications import NotificationService
from mingtu_ai.runtime import ListenerOwnershipError, ModelFileError, PortInUseError
from mingtu_ai.models import AnalysisInput, NamingSuggestion
from mingtu_ai.providers import LocalGemmaProvider, ProviderError
from mingtu_ai.providers.local_gemma import ProviderInputError
from mingtu_ai.adapters.secure_input import read_bounded as real_read_bounded


VALID_CONTENT = {
    "suggested_stem": "PyTorch_CUDA_OutOfMemory",
    "detected_language": "zh-Hant",
    "category": "software_error",
    "keywords": ["PyTorch", "CUDA", "out of memory"],
    "confidence": 0.92,
}
VALID_RESPONSE_SCHEMA = NamingSuggestion.model_json_schema()


class FakeRuntime:
    def __init__(self) -> None:
        self.config = LlamaServerConfig(model_path=Path("unused.gguf"))
        self.base_url = "http://127.0.0.1:3001"
        self.jobs = 0

    @contextmanager
    def job(self):
        self.jobs += 1
        yield


class ProviderTests(unittest.TestCase):
    def test_provider_uses_bound_image_descriptor_after_symlink_swap(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "capture.png"
            image.write_bytes(b"original image")
            moved = root / "opened.png"
            replacement = root / "replacement.png"
            replacement.write_bytes(b"secret replacement")
            descriptor = os.open(
                image,
                os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            )
            try:
                image.rename(moved)
                image.symlink_to(replacement)
                provider = LocalGemmaProvider(
                    FakeRuntime(),
                    client=httpx.Client(
                        transport=httpx.MockTransport(lambda _request: httpx.Response(500))
                    ),
                )
                data_url = provider._image_data_url(image, descriptor=descriptor)
                decoded = base64.b64decode(data_url.partition(",")[2])
                self.assertEqual(decoded, b"original image")
                provider._client.close()
            finally:
                os.close(descriptor)

    def test_provider_rejects_file_that_grows_during_bounded_read(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "capture.png"
            image.write_bytes(b"small")
            provider = LocalGemmaProvider(
                FakeRuntime(),
                ProviderConfig(max_image_bytes=1024),
                client=httpx.Client(
                    transport=httpx.MockTransport(lambda _request: httpx.Response(500))
                ),
            )

            def grow_then_read(descriptor: int, limit: int):
                with image.open("ab") as stream:
                    stream.write(b"x" * 2048)
                return real_read_bounded(descriptor, limit)

            with (
                patch(
                    "mingtu_ai.providers.local_gemma.read_bounded",
                    side_effect=grow_then_read,
                ),
                self.assertRaisesRegex(ProviderInputError, "changed|exceeds"),
            ):
                provider._image_data_url(image)
            provider._client.close()

    def test_image_is_data_url_and_thinking_is_disabled(self) -> None:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured.update(json.loads(request.content))
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": json.dumps(VALID_CONTENT)}}]},
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "capture.png"
            source.write_bytes(b"source-stays-the-same")
            image = root / "adapted.png"
            image.write_bytes(b"\x89PNG\r\n")
            client = httpx.Client(transport=httpx.MockTransport(handler))
            runtime = FakeRuntime()
            provider = LocalGemmaProvider(runtime, client=client)

            result = provider.analyze(
                AnalysisInput(
                    source_path=source,
                    mime_type="image/png",
                    kind="image",
                    image_paths=(image,),
                )
            )

            self.assertEqual(result.confidence, 0.92)
            self.assertEqual(runtime.jobs, 1)
            self.assertEqual(source.read_bytes(), b"source-stays-the-same")
            image_url = captured["messages"][1]["content"][1]["image_url"]["url"]
            self.assertTrue(image_url.startswith("data:image/png;base64,"))
            self.assertEqual(captured["chat_template_kwargs"], {"enable_thinking": False})
            self.assertEqual(captured["reasoning_effort"], "none")
            self.assertEqual(
                captured["response_format"],
                {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "naming_suggestion",
                        "strict": True,
                        "schema": VALID_RESPONSE_SCHEMA,
                    },
                },
            )
            self.assertFalse(captured["stream"])
            client.close()

    def test_retry_budget_is_shared_and_stable_errors_do_not_retry(self) -> None:
        item = AnalysisInput(source_path=Path("test.txt"), mime_type="text/plain", kind="text")
        valid = httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(VALID_CONTENT)}}]})
        malformed = httpx.Response(200, content=b"not-json")
        incomplete = httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
        for first, second, success in (
            (incomplete, valid, True),
            (httpx.ConnectError("offline"), valid, True),
            (httpx.ConnectTimeout("connecting"), malformed, False),
            (malformed, httpx.ConnectError("offline"), False),
            (httpx.ReadTimeout("waiting"), None, False),
            (httpx.WriteTimeout("sending"), None, False),
            (httpx.Response(400), None, False),
            (httpx.Response(503), None, False),
        ):
            with self.subTest(first=first, second=second):
                handler = Mock(side_effect=[first, second])
                with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                    provider = LocalGemmaProvider(FakeRuntime(), client=client)
                    if success:
                        self.assertEqual(provider.analyze(item).confidence, 0.92)
                    else:
                        with self.assertRaises(ProviderError) as failure:
                            provider.analyze(item)
                        details = failure.exception.details
                        self.assertEqual(details["attempt_count"], handler.call_count)
                        if isinstance(first, httpx.Response) and first.status_code >= 400:
                            self.assertEqual(details["attempts"][0]["http_status"], first.status_code)
                    self.assertEqual(handler.call_count, 1 if second is None else 2)

    def test_retry_uses_only_remaining_request_time(self) -> None:
        item = AnalysisInput(source_path=Path("x"), mime_type="text/plain", kind="text")
        for elapsed, expected in ((3, [5, 2]), (5, [5])):
            with self.subTest(elapsed=elapsed), patch("mingtu_ai.providers.local_gemma.time") as clock:
                clock.monotonic.side_effect = [0, elapsed, elapsed, elapsed]
                client = Mock()
                client.post.return_value.json.return_value = {}
                provider = LocalGemmaProvider(FakeRuntime(), ProviderConfig(request_timeout_seconds=5),
                                              client=client)
                with self.assertRaises(ProviderError):
                    provider.analyze(item)
                self.assertEqual([c.kwargs["timeout"] for c in client.post.call_args_list], expected)

    def test_startup_errors_keep_safe_specific_reason_without_a_request(self):
        for error, code, hint in (
            (ModelFileError, "model_file", "GGUF"),
            (PortInUseError, "port_in_use", "3001"),
        ):
            with self.subTest(code=code):
                runtime = FakeRuntime()
                runtime.job = Mock(side_effect=error("private logs"))
                client = Mock()
                provider = LocalGemmaProvider(runtime, client=client)
                with self.assertRaisesRegex(ProviderError, hint) as caught:
                    provider.analyze(AnalysisInput(source_path=Path("x"), mime_type="text/plain", kind="text"))
                self.assertEqual(caught.exception.details["attempts"][0]["code"], code)
                self.assertNotIn("private logs", str(caught.exception))
                runtime.job.assert_called_once()
                client.post.assert_not_called()

    def test_retry_rechecks_listener_before_sending(self) -> None:
        runtime = FakeRuntime()
        runtime.job = Mock(side_effect=[nullcontext(), ListenerOwnershipError("not owned")])
        handler = Mock(return_value=httpx.Response(200, json={"choices": []}))
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            provider = LocalGemmaProvider(runtime, client=client)
            with self.assertRaises(ProviderError) as failure:
                provider.analyze(AnalysisInput(source_path=Path("x"), mime_type="text/plain", kind="text"))
        self.assertEqual([step["code"] for step in failure.exception.details["attempts"]],
                         ["missing_content", "listener_ownership"])
        self.assertNotIn("not owned", str(failure.exception))
        self.assertEqual(runtime.job.call_count, 2)
        handler.assert_called_once()

    def test_resident_png_recovers_or_reports_one_final_failure(self) -> None:
        for outcome in ("success", "schema_validation", "read_timeout"):
            with self.subTest(outcome=outcome):
                self._check_png_analysis(outcome=outcome, once=False)

    def test_once_reports_exhausted_format_failure_without_raw_response(self) -> None:
        self._check_png_analysis(outcome="schema_validation", once=True)

    def _check_png_analysis(self, *, outcome: str, once: bool) -> None:
        recovered = outcome == "success"
        # Synthetic 1x1 PNG; use the actual CLI, queue, adapter, provider and SQLite.
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8A"
            "AQUBAScY42YAAAAASUVORK5CYII="
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            watch = root / "watch"
            watch.mkdir()
            source = watch / "test.png"
            source.write_bytes(png)
            db = root / "history.sqlite3"
            stop = threading.Event()
            runtime = FakeRuntime()
            notices = Mock(spec=NotificationService)
            requests = []

            def respond(request):
                requests.append(request.content)
                if len(requests) == 1:
                    return httpx.Response(200, content=b"private-response")
                notices.notify_error.assert_not_called()
                if outcome == "read_timeout":
                    raise httpx.ReadTimeout("private-response")
                content = json.dumps(VALID_CONTENT if recovered else {"private-response": 1})
                return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

            class SingleEvent:
                def poll(self, timeout):
                    stop.set()
                    return [source]

            def make_coordinator(**options):
                return ApplicationCoordinator(
                    **options,
                    runtime_factory=lambda: nullcontext(runtime),
                    provider_factory=lambda rt: LocalGemmaProvider(rt, client=client),
                    monitor_factory=lambda _: nullcontext(SingleEvent()),
                )

            def resident(coordinator, *, show_windows):
                self.assertFalse(show_windows)
                coordinator.run_forever(stop)
                self.assertEqual(len(coordinator.list_pending_proposals()), int(recovered))
                return 0

            error = io.StringIO()
            mode = ["--once", str(source)] if once else ["--start-minimized"]
            with (
                httpx.Client(transport=httpx.MockTransport(respond)) as client,
                patch("mingtu_ai.cli.NotificationService", return_value=notices),
                patch("mingtu_ai.cli.ApplicationCoordinator", side_effect=make_coordinator),
                patch("mingtu_ai.cli.run_native_ui", side_effect=resident),
                patch("mingtu_ai.providers.local_gemma.read_bounded", wraps=real_read_bounded) as read,
            ):
                code = main(
                    [*mode, "--watch", str(watch), "--history-db", str(db)],
                    environ={"HOME": directory}, stderr=error,
                )
                read.assert_called_once()
            self.assertEqual(code, 1 if once else 0)
            self.assertEqual(len(requests), 2)
            self.assertEqual(requests[0], requests[1])
            self.assertEqual(runtime.jobs, 2)
            self.assertEqual(len(list(watch.iterdir())), 1)
            self.assertEqual(source.read_bytes(), png)
            events = HistoryStore(db).list_recent()
            expected = EventType.SUGGESTION if recovered else EventType.FAILURE
            self.assertEqual([e.event_type for e in events], [expected])
            self.assertEqual(notices.notify_suggestion.call_count, int(recovered))
            if recovered:
                notices.notify_error.assert_not_called()
            else:
                notices.notify_error.assert_called_once_with(events[0].message)
                self.assertIn("已嘗試 2 次", events[0].message)
                self.assertEqual(events[0].metadata, {
                    "operation": "analysis",
                    "attempt_count": 2,
                    "attempts": [
                        {"attempt": 1, "stage": "response", "code": "response_json"},
                        {"attempt": 2, "stage": "request" if outcome == "read_timeout" else "response",
                         "code": outcome},
                    ],
                })
                history = io.StringIO()
                console = CourseConsole(Mock(history=HistoryStore(db)), stdin=io.StringIO(),
                                        stdout=history, monitor_failed=threading.Event())
                console.do_history("")
                self.assertIn("已嘗試 2 次", history.getvalue())
            diagnostics = repr(events[0].metadata) + str(events[0].message) + error.getvalue()
            self.assertNotIn("private-response", diagnostics)
            self.assertNotIn(str(source), diagnostics)
            if once:
                self.assertIn("--once", error.getvalue())
            else:
                self.assertEqual(error.getvalue(), "")

    def test_invalid_contract_raises_and_never_changes_source(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"suggested_stem":"bad"}'}}]},
            )

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "original.txt"
            source.write_text("important", encoding="utf-8")
            client = httpx.Client(transport=httpx.MockTransport(handler))
            provider = LocalGemmaProvider(FakeRuntime(), client=client)
            with self.assertRaises(ProviderError):
                provider.analyze(
                    AnalysisInput(
                        source_path=source,
                        mime_type="text/plain",
                        kind="text",
                        text="important",
                    )
                )
            self.assertEqual(source.name, "original.txt")
            self.assertEqual(source.read_text(encoding="utf-8"), "important")
            client.close()

    def test_image_limit_is_enforced_before_runtime_start(self) -> None:
        runtime = FakeRuntime()
        provider = LocalGemmaProvider(
            runtime,
            ProviderConfig(max_images=1),
            client=httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(500))),
        )
        item = AnalysisInput(
            source_path=Path("capture.png"),
            mime_type="image/png",
            kind="image",
            image_paths=(Path("a.png"), Path("b.png")),
        )
        with self.assertRaises(ProviderError):
            provider.analyze(item)
        self.assertEqual(runtime.jobs, 0)
        provider._client.close()


if __name__ == "__main__":
    unittest.main()
