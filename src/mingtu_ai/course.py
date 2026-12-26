"""Interactive Python console for presenting the resident naming workflow."""

from __future__ import annotations

from cmd import Cmd
from collections.abc import Callable
import threading
from typing import TextIO

from mingtu_ai.app import ApplicationCoordinator
from mingtu_ai.notifications import Notification, NotificationReceipt, NotificationService


_ENGLISH_HELP = {
    "pending": "pending — List suggestions and their IDs.",
    "accept": "accept SUGGESTION_ID — Apply the suggested name.",
    "ignore": "ignore SUGGESTION_ID — Dismiss a suggestion.",
    "history": "history — Show the last 20 events, including rename IDs.",
    "undo": "undo RENAME_ID — Restore the original filename.",
    "quit": "quit — Exit the demo.",
    "help": "help [COMMAND] — Show available commands or help for one command.",
}


class CourseNotificationBackend:
    """Show background updates in the terminal and leave decisions to commands."""

    def __init__(self, output: TextIO, *, english: bool = False) -> None:
        self.output = output
        self.english = english

    def send(
        self,
        notification: Notification,
        on_action: Callable[[str], None] | None = None,
    ) -> NotificationReceipt:
        if any(action.key == "accept" for action in notification.actions):
            message = (
                "New filename suggestion is ready."
                if self.english else "收到新的檔名建議。輸入 pending 查看。"
            )
        else:
            message = f"{notification.summary} {notification.body!r}"
        print(f"\n{message}", file=self.output, flush=True)
        return NotificationReceipt(True, "course-console")

    def close(self) -> None:
        pass


class EnglishCourseNotifications(NotificationService):
    """Show the course console's background messages in English."""

    def __init__(self, output: TextIO) -> None:
        super().__init__(CourseNotificationBackend(output, english=True))

    def notify_error(self, message: str) -> NotificationReceipt:
        return self.show(Notification("Mingtu AI error", message, urgency="critical", expire_ms=0))

    def notify_restored(self, filename: str) -> NotificationReceipt:
        return self.show(Notification("Restored the original filename", filename))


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
        english: bool = False,
    ) -> None:
        super().__init__(stdin=stdin, stdout=stdout)
        self.coordinator = coordinator
        self.monitor_failed = monitor_failed
        self.english = english
        if english:
            self.prompt = "Mingtu> "

    def _text(self, chinese: str, english: str) -> str:
        return english if self.english else chinese

    def do_help(self, argument: str) -> None:
        """Show all commands or help for a single command."""
        if not self.english:
            super().do_help(argument)
        elif not argument:
            print("\n".join(_ENGLISH_HELP.values()), file=self.stdout)
        else:
            print(_ENGLISH_HELP.get(argument, f"No help available for {argument!r}."), file=self.stdout)

    def default(self, line: str) -> None:
        message = self._text("不認得指令 {line!r}。輸入 help 查看用法。", "Unknown command {line!r}. Type help for commands.")
        print(message.format(line=line), file=self.stdout)

    def do_pending(self, _argument: str) -> None:
        """pending　查看待確認建議與建議編號。"""
        proposals = self.coordinator.list_pending_proposals()
        if not proposals:
            print(self._text("目前沒有待確認的建議。", "No pending suggestions."), file=self.stdout)
        for proposal in proposals:
            print(
                f"#{proposal.history_event_id} {proposal.source_path.name!r}"
                f" → {proposal.suggested_filename!r}",
                file=self.stdout,
            )

    def do_accept(self, argument: str) -> None:
        """accept 建議編號　確認並套用檔名。"""
        event_id = self._parse_id(argument, self._text("accept 建議編號", "accept SUGGESTION_ID"))
        if event_id is None:
            return
        renamed = self.coordinator.accept_proposal(event_id, notify_desktop=False)
        if renamed is None or renamed.target_path is None:
            print(self._text(
                "這次沒有完成改名。可用 pending 或 history 查看狀態。",
                "The file was not renamed. Check pending or history for details.",
            ), file=self.stdout)
            return
        message = self._text(
            "已改名為 {name!r}。復原指令為 undo {id}。",
            "Renamed to {name!r}.\nType undo {id} to restore the original filename.",
        )
        print(message.format(name=renamed.target_path.name, id=renamed.id), file=self.stdout)

    def do_ignore(self, argument: str) -> None:
        """ignore 建議編號　放棄這筆建議。"""
        event_id = self._parse_id(argument, self._text("ignore 建議編號", "ignore SUGGESTION_ID"))
        if event_id is None:
            return
        ignored = self.coordinator.ignore_proposal(event_id)
        message = (
            self._text("已忽略建議。", "Suggestion dismissed.")
            if ignored is not None else self._text("未能忽略這筆建議。", "Could not dismiss the suggestion.")
        )
        print(message, file=self.stdout)

    def do_history(self, _argument: str) -> None:
        """history　查看最近 20 筆紀錄。復原時使用 rename 的編號。"""
        events = self.coordinator.history.list_recent(limit=20)
        if not events:
            print(self._text("目前沒有歷史紀錄。", "No history yet."), file=self.stdout)
        for event in events:
            names = repr(event.source_path.name)
            if event.target_path is not None:
                names += f" → {event.target_path.name!r}"
            print(f"#{event.id} {event.event_type} {event.status} {names}", file=self.stdout)
            if event.metadata.get("attempts"):
                print(f"  {event.message!r}", file=self.stdout)

    def do_undo(self, argument: str) -> None:
        """undo 改名紀錄編號　將檔案恢復為原名。"""
        event_id = self._parse_id(argument, self._text("undo 改名紀錄編號", "undo RENAME_ID"))
        if event_id is None:
            return
        restored = self.coordinator.undo(event_id)
        if restored is None:
            print(self._text(
                "這次沒有完成復原。可用 history 查看紀錄。",
                "The original name could not be restored. Check history for the rename ID.",
            ), file=self.stdout)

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
        message = self._text("請輸入正整數編號。用法為 {usage}。", "Enter a positive integer ID. Use {usage}.")
        print(message.format(usage=usage), file=self.stdout)
        return None


def run_course_console(
    coordinator: ApplicationCoordinator,
    *,
    stdin: TextIO,
    stdout: TextIO,
    english: bool = False,
    compact_intro: bool = False,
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
                message = "Watching stopped. Press Enter to exit." if english else "監控已停止。按 Enter 結束。"
                print(f"\n{message} {str(error)!r}", file=stdout, flush=True)
        finally:
            ready.set()

    worker = threading.Thread(target=watch, name="mingtu-course-watcher")
    worker.start()
    try:
        ready.wait()
        if not monitor_failed.is_set():
            if compact_intro:
                print(
                    "Type pending to review suggestions or help for all commands.\n"
                    "Type undo <rename ID> to restore an original filename.",
                    file=stdout,
                )
            else:
                for directory in coordinator.watch_directories:
                    label = "Watching" if english else "正在監控"
                    print(f"{label} {str(directory)!r}", file=stdout)
                print(
                    "Add a new file to the watched folder. Type pending to review suggestions or help for all commands."
                    if english else "把新檔案放入監控資料夾。pending 查看、accept 編號 套用、"
                    "history 查紀錄、undo 編號 復原、quit 離開。輸入 help 看完整用法。",
                    file=stdout,
                )
            CourseConsole(
                coordinator, stdin=stdin, stdout=stdout, monitor_failed=monitor_failed,
                english=english,
            ).cmdloop()
    finally:
        stop.set()
        worker.join()
    if errors:
        message = "Demo monitor failed" if english else "專題模式監控失敗"
        raise RuntimeError(f"{message}: {errors[0]}") from errors[0]
