"""One-shot background scan; a UI polls snapshots on its own thread."""
from concurrent.futures import Future
from threading import Event, Lock, Thread

from .models import ScanProgress, ScanResult
from .scanner import ScanSnapshot, scan


class ScanJob:
    """Start once, poll progress/result, and cancel cooperatively.

    A single latest-progress slot avoids an unbounded event queue.
    No callback touches UI widgets.
    """

    def __init__(self, root_path: str):
        self._root_path = root_path
        self._cancel = Event()
        self._lock = Lock()
        self._progress: ScanProgress | None = None
        self._future: Future[ScanResult] = Future()
        self._started = False
        self.snapshot: ScanSnapshot | None = None

    def start(self, *, keep_folders: bool = False) -> "ScanJob":
        with self._lock:
            if self._started:
                raise RuntimeError("此扫描任务已启动，请为重新扫描创建新任务")
            self._started = True
            if keep_folders:
                self.snapshot = ScanSnapshot()
        Thread(target=self._run, name="dkse-scan", daemon=True).start()
        return self

    def _run(self) -> None:
        self._future.set_running_or_notify_cancel()
        try:
            result = scan(self._root_path, cancel_event=self._cancel, on_progress=self._update,
                          snapshot=self.snapshot)
        except BaseException as error:
            self._future.set_exception(error)
        else:
            self._future.set_result(result)

    def _update(self, progress: ScanProgress) -> None:
        with self._lock:
            self._progress = progress

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def progress(self) -> ScanProgress | None:
        with self._lock:
            return self._progress

    @property
    def done(self) -> bool:
        return self._future.done()

    def result(self, timeout: float | None = None) -> ScanResult:
        with self._lock:
            if not self._started:
                raise RuntimeError("请先启动扫描任务")
        return self._future.result(timeout=timeout)
