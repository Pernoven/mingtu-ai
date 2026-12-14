"""Snapshot-based polled directory watcher for Windows and non-inotify hosts."""

from __future__ import annotations

from collections.abc import Iterable
from itertools import count
from pathlib import Path
import time
from types import TracebackType

from .inotify import IN_CLOSE_WRITE, IN_IGNORED, IN_MOVED_FROM, IN_MOVED_TO, InotifyEvent
from .policy import _snapshot, should_ignore


class PolledWatcher:
    """Stdlib-only directory watcher using periodic snapshot polling."""

    def __init__(
        self,
        watch_directories: Iterable[Path | str] = (),
        *,
        poll_interval: float = 0.5,
    ) -> None:
        self.poll_interval = poll_interval
        self._directories: dict[Path, dict[Path, tuple[int, int, int, int]]] = {}
        self._closed = False
        self._cookies = count(1)
        for directory in watch_directories:
            self.add_watch_directory(directory)

    @property
    def watch_directories(self) -> tuple[Path, ...]:
        return tuple(self._directories.keys())

    def add_watch_directory(self, directory: Path | str) -> None:
        if self._closed:
            raise ValueError("watcher is closed")
        path = Path(directory).expanduser().absolute()
        if not path.is_dir():
            raise FileNotFoundError(path)
        if path not in self._directories:
            self._directories[path] = self._snapshot_directory(path)

    def remove_watch_directory(self, directory: Path | str) -> None:
        if self._closed:
            raise ValueError("watcher is closed")
        path = Path(directory).expanduser().absolute()
        self._directories.pop(path, None)

    def _snapshot_directory(self, directory: Path) -> dict[Path, tuple[int, int, int, int]]:
        snapshot: dict[Path, tuple[int, int, int, int]] = {}
        try:
            for entry in directory.iterdir():
                if not should_ignore(entry) and (identity := _snapshot(entry)) is not None:
                    snapshot[entry] = identity
        except OSError:
            pass
        return snapshot

    def read_events(self, timeout: float | None = None) -> list[InotifyEvent]:
        if self._closed:
            raise ValueError("watcher is closed")

        wait_time = timeout if timeout is not None else self.poll_interval
        if wait_time > 0:
            time.sleep(min(wait_time, self.poll_interval))

        events: list[InotifyEvent] = []
        for directory in tuple(self._directories.keys()):
            if not directory.exists():
                self._directories.pop(directory, None)
                events.append(InotifyEvent(directory, "", IN_IGNORED, 0))
                continue

            current_snapshot = self._snapshot_directory(directory)
            old_snapshot = self._directories[directory]
            disappeared: dict[tuple[int, int, int, int], Path | None] = {}
            for path, identity in old_snapshot.items():
                if path not in current_snapshot:
                    disappeared[identity] = None if identity in disappeared else path

            for path, identity in current_snapshot.items():
                if old_snapshot.get(path) == identity:
                    continue
                # Pair a matching same-directory move so the shared monitor
                # can suppress only moves performed by our own coordinator.
                previous = disappeared.pop(identity, None) if path not in old_snapshot else None
                if previous is None:
                    events.append(InotifyEvent(directory, path.name, IN_CLOSE_WRITE, 0))
                else:
                    cookie = next(self._cookies)
                    events.append(InotifyEvent(directory, previous.name, IN_MOVED_FROM, cookie))
                    events.append(InotifyEvent(directory, path.name, IN_MOVED_TO, cookie))

            self._directories[directory] = current_snapshot

        return events

    def close(self) -> None:
        self._closed = True
        self._directories.clear()

    def __enter__(self) -> PolledWatcher:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
