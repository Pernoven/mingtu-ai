"""Interactive Python console for presenting the resident naming workflow."""

from __future__ import annotations

from cmd import Cmd
from collections.abc import Callable
import threading
from typing import TextIO

from mingtu_ai.app import ApplicationCoordinator
from mingtu_ai.notifications import Notification, NotificationReceipt


class CourseNotificationBackend:
    """Show background updates in the terminal and leave decisions to commands."""

    def __init__(self, output: TextIO) -> None:
        self.output = output

    def send(
        self,
        notification: Notification,
        on_action: Callable[[str], None] | None = None,
    ) -> NotificationReceipt:
        if any(action.key == "accept" for action in notification.actions):
            message = "收到新的檔名建議。輸入 pending 查看。"
        else:
            message = f"{notification.summary} {notification.body!r}"
        print(f"\n{message}", file=self.output, flush=True)
        return NotificationReceipt(True, "course-console")

    def close(self) -> None:
        pass


class CourseConsole(Cmd):
    """Translate typed commands into the existing coordinator methods."""

    prompt = "命圖> "
    use_rawinput = False

    def __init__(
        self,
        coordinator: ApplicationCoordinator,
        *,
        stdin: TextIO,
        stdout: TextIO,
        monitor_failed: threading.Event,
    ) -> None:
        super().__init__(stdin=stdin, stdout=stdout)
        self.coordinator = coordinator
        self.monitor_failed = monitor_failed

    def default(self, line: str) -> None:
        print(f"不認得指令 {line!r}。輸入 help 查看用法。", file=self.stdout)

    def do_pending(self, _argument: str) -> None:
        """pending　查看待確認建議與建議編號。"""
        proposals = self.coordinator.list_pending_proposals()
        if not proposals:
            print("目前沒有待確認的建議。", file=self.stdout)
        for proposal in proposals:
            print(
                f"#{proposal.history_event_id} {proposal.source_path.name!r}"
                f" → {proposal.suggested_filename!r}",
                file=self.stdout,
            )

    def do_accept(self, argument: str) -> None:
        """accept 建議編號　確認並套用檔名。"""
        event_id = self._parse_id(argument, "accept 建議編號")
        if event_id is None:
            return
        renamed = self.coordinator.accept_proposal(event_id, notify_desktop=False)
        if renamed is None or renamed.target_path is None:
            print("這次沒有完成改名。可用 pending 或 history 查看狀態。", file=self.stdout)
            return
        print(
            f"已改名為 {renamed.target_path.name!r}。復原指令為 undo {renamed.id}。",
            file=self.stdout,
        )

    def do_ignore(self, argument: str) -> None:
        """ignore 建議編號　放棄這筆建議。"""
        event_id = self._parse_id(argument, "ignore 建議編號")
        if event_id is None:
            return
        ignored = self.coordinator.ignore_proposal(event_id)
        message = "已忽略建議。" if ignored is not None else "未能忽略這筆建議。"
        print(message, file=self.stdout)

    def do_history(self, _argument: str) -> None:
        """history　查看最近 20 筆紀錄。復原時使用 rename 的編號。"""
        events = self.coordinator.history.list_recent(limit=20)
        if not events:
            print("目前沒有歷史紀錄。", file=self.stdout)
        for event in events:
            names = repr(event.source_path.name)
            if event.target_path is not None:
                names += f" → {event.target_path.name!r}"
            print(f"#{event.id} {event.event_type} {event.status} {names}", file=self.stdout)
            if event.metadata.get("attempts"):
                print(f"  {event.message!r}", file=self.stdout)

    def do_undo(self, argument: str) -> None:
        """undo 改名紀錄編號　將檔案恢復為原名。"""
        event_id = self._parse_id(argument, "undo 改名紀錄編號")
        if event_id is None:
            return
        restored = self.coordinator.undo(event_id)
        if restored is None:
            print("這次沒有完成復原。可用 history 查看紀錄。", file=self.stdout)

    def do_quit(self, _argument: str) -> bool:
        """quit　結束專題模式。"""
        return True

    do_EOF = do_quit

    def emptyline(self) -> None:
        """Avoid repeating an earlier write command when Enter is pressed."""
        pass

    def precmd(self, line: str) -> str:
        return "quit" if self.monitor_failed.is_set() else line

    def _parse_id(self, argument: str, usage: str) -> int | None:
        # SQLite event IDs are positive signed 64-bit integers.
        if argument.isdecimal() and len(argument) <= 19:
            event_id = int(argument)
            if 0 < event_id <= 2**63 - 1:
                return event_id
        print(f"請輸入正整數編號。用法為 {usage}。", file=self.stdout)
        return None


def run_course_console(
    coordinator: ApplicationCoordinator,
    *,
    stdin: TextIO,
    stdout: TextIO,
) -> None:
    """Run the watcher in the background while the main thread reads commands."""
    ready = threading.Event()
    stop = threading.Event()
    monitor_failed = threading.Event()
    errors: list[Exception] = []

    def watch() -> None:
        try:
            coordinator.run_forever(stop, on_ready=ready.set)
        except Exception as error:
            errors.append(error)
            monitor_failed.set()
            if ready.is_set() and not stop.is_set():
                print(f"\n監控已停止。按 Enter 結束。{str(error)!r}", file=stdout, flush=True)
        finally:
            ready.set()

    worker = threading.Thread(target=watch, name="mingtu-course-watcher")
    worker.start()
    try:
        ready.wait()
        if not monitor_failed.is_set():
            for directory in coordinator.watch_directories:
                print(f"正在監控 {str(directory)!r}", file=stdout)
            print(
                "把新檔案放入監控資料夾。pending 查看、accept 編號 套用、"
                "history 查紀錄、undo 編號 復原、quit 離開。輸入 help 看完整用法。",
                file=stdout,
            )
            CourseConsole(
                coordinator, stdin=stdin, stdout=stdout, monitor_failed=monitor_failed,
            ).cmdloop()
    finally:
        stop.set()
        worker.join()
    if errors:
        raise RuntimeError(f"專題模式監控失敗：{errors[0]}") from errors[0]
