"""Watch screenshots and suggest short names based on their visible content."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
import re
from typing import Any

from mingtu_ai import AnalysisInput, NamingSuggestion
from mingtu_ai.providers import LocalGemmaProvider
from mingtu_ai.watcher import FileEventMonitor, OwnedMoveSuppressor, create_watcher


_IMAGE_SUFFIXES = frozenset({".png", ".jpeg", ".jpg"})
_MAX_WORDS = 4
_MAX_STEM_CHARS = 40
_PROMPT = (
    "Name the main subject of the attached screenshot using one to four short English "
    "words in lowercase joined with underscores, for example folder_structure_comparison. "
    "Use only the image content. Leave out dates, timestamps, repeated words, "
    "file extensions, and generic labels such as screenshot."
)


class ScreenshotProvider(LocalGemmaProvider):
    """Use the same local runtime and image transport as the regular provider."""

    def _build_payload(self, item: AnalysisInput) -> dict[str, Any]:
        payload = super()._build_payload(item)
        # Keep the source filename and filesystem timestamps out of the request.
        payload["messages"][1]["content"][0]["text"] = _PROMPT
        stem_schema = payload["response_format"]["json_schema"]["schema"]["properties"]["suggested_stem"]
        stem_schema["pattern"] = r"^[a-z]+(_[a-z]+){0,3}$"
        stem_schema["maxLength"] = _MAX_STEM_CHARS
        return payload

    def analyze(self, item: AnalysisInput) -> NamingSuggestion:
        suggestion = super().analyze(item)
        # Some servers do not enforce maxLength when a pattern is present.
        seen = {"am", "pm", "png", "jpg", "jpeg"}
        words = []
        for word in re.findall(r"[a-z]+", suggestion.suggested_stem.lower()):
            if word in seen:
                continue
            words.append(word)
            seen.add(word)
            if len(words) == _MAX_WORDS:
                break
        while len(words) > 1 and len("_".join(words)) > _MAX_STEM_CHARS:
            words.pop()
        stem = "_".join(words)[:_MAX_STEM_CHARS] or "screenshot"
        return suggestion.model_copy(update={"suggested_stem": stem})


class ScreenshotMonitor(FileEventMonitor):
    def poll(self, timeout: float | None = None) -> list[Path]:
        return [path for path in super().poll(timeout) if path.suffix.lower() in _IMAGE_SUFFIXES]


@contextmanager
def screenshot_monitor(
    directories: Sequence[Path], *, owned_moves: OwnedMoveSuppressor,
) -> Iterator[ScreenshotMonitor]:
    with create_watcher(directories) as watcher:
        yield ScreenshotMonitor(watcher, owned_moves=owned_moves)
