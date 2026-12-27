"""Metadata-only traversal with bounded largest-file and warning samples."""
import errno
import heapq
import os
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event

from .models import FileTypeStat, FolderStat, LargeFile, ScanProgress, ScanResult, ScanWarning
from .paths import display_path, io_path, root_path as _root_path

ROOT_FILES = "(根目录文件)"
WARNING_SAMPLE_LIMIT = 1000
LARGE_FILE_LIMIT = 50
# Windows SDK winnt.h: IO_REPARSE_TAG_CLOUD[_1.._F] and FILE_ATTRIBUTE_RECALL_*.
_CLOUD_TAG = 0x9000001A
_CLOUD_MASK = 0x0000F000
_REMOTE_ATTRIBUTES = stat.FILE_ATTRIBUTE_OFFLINE | 0x00040000 | 0x00400000


def io_error_kind(error: OSError) -> str:
    if getattr(error, "winerror", None) == 206 or error.errno == errno.ENAMETOOLONG:
        return "path_too_long"
    if isinstance(error, PermissionError):
        return "permission_denied"
    if isinstance(error, FileNotFoundError):
        return "not_found"
    return "io_error"


def _is_link(info: os.stat_result) -> bool:
    """Skip links, offline placeholders and reparse tags outside the cloud allowlist."""
    attrs = getattr(info, "st_file_attributes", 0)
    if stat.S_ISLNK(info.st_mode) or attrs & _REMOTE_ATTRIBUTES:
        return True
    if not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    return (getattr(info, "st_reparse_tag", 0) & ~_CLOUD_MASK) != _CLOUD_TAG


@dataclass(slots=True, eq=False)
class _Candidate:
    """Share one directory string across its files, even for deep paths."""

    size: int
    directory: str
    name: str
    modified: float

    def __lt__(self, other: "_Candidate") -> bool:
        if self.size != other.size:
            return self.size < other.size
        if self.directory is other.directory:
            return self.name < other.name
        return os.path.join(self.directory, self.name) < os.path.join(other.directory, other.name)


@dataclass(slots=True)
class _Summary:
    path: str
    total: int = 0
    files: int = 0
    folders: int = 0
    elapsed: float = 0.0
    folder_sizes: dict[str, int] = field(default_factory=dict)
    type_sizes: dict[str, tuple[int, int]] = field(default_factory=dict)
    largest: list[_Candidate] = field(default_factory=list)
    warning_count: int = 0
    warnings: list[ScanWarning] = field(default_factory=list)

    def add_type(self, extension: str, count: int, size: int) -> None:
        old_count, old_size = self.type_sizes.get(extension, (0, 0))
        self.type_sizes[extension] = (old_count + count, old_size + size)

    def rank(self, item: _Candidate) -> None:
        if len(self.largest) < LARGE_FILE_LIMIT:
            heapq.heappush(self.largest, item)
        elif self.largest[0] < item:
            heapq.heapreplace(self.largest, item)

    def merge(self, child: "_Summary") -> None:
        # The child itself was already counted when its parent discovered it.
        self.folders += child.folders
        self.warning_count += child.warning_count
        if child.warnings and len(self.warnings) < WARNING_SAMPLE_LIMIT:
            self.warnings.extend(child.warnings[:WARNING_SAMPLE_LIMIT - len(self.warnings)])
        if not child.files:
            return
        self.folder_sizes[child.path] = child.total
        self.total += child.total
        self.files += child.files
        for extension, counts in child.type_sizes.items():
            if extension in self.type_sizes:
                self.add_type(extension, *counts)
            else:
                self.type_sizes[extension] = counts
        # Anything outside a child's top 50 cannot enter its parent's top 50.
        for item in child.largest:
            self.rank(item)

    def result(self, cancelled: bool) -> ScanResult:
        def percentage(size: int) -> float:
            return size * 100 / self.total if self.total else 0.0

        folder_stats = tuple(
            FolderStat(os.path.basename(path) if path else ROOT_FILES, path, size, percentage(size))
            for path, size in sorted(self.folder_sizes.items(), key=lambda pair: (-pair[1], pair[0]))
        )
        type_stats = tuple(
            FileTypeStat(extension, count, size, percentage(size))
            for extension, (count, size) in sorted(
                self.type_sizes.items(), key=lambda pair: (-pair[1][1], pair[0])
            )
        )
        largest = [LargeFile(f.name, os.path.join(f.directory, f.name), f.size, f.modified)
                   for f in self.largest]
        largest.sort(key=lambda f: (-f.size, f.path))
        return ScanResult(
            self.path, self.total, self.files, self.folders, self.elapsed, cancelled,
            folder_stats, type_stats, tuple(largest), self.warning_count, tuple(self.warnings),
        )


class ScanSnapshot:
    """One desktop scan. Only materialize table rows when a folder is opened."""

    def __init__(self):
        self._folders: dict[str, _Summary] = {}
        self._root: ScanResult | None = None

    def get(self, path: str) -> ScanResult | None:
        if self._root is None:
            return None
        if path.rstrip(os.sep) == self._root.root_path.rstrip(os.sep):
            return self._root
        folder = self._folders.get(path)
        return folder.result(self._root.was_cancelled) if folder else None


def scan(
    root_path: str | os.PathLike[str],
    *,
    cancel_event: Event | None = None,
    on_progress: Callable[[ScanProgress], None] | None = None,
    progress_interval: float = 0.1,
    snapshot: ScanSnapshot | None = None,
) -> ScanResult:
    """Scan logical file sizes; callbacks run in the caller's thread.

    Invalid roots raise ValueError/OSError. Descendant IO errors become warnings.
    Cancellation returns a coherent partial result. Callback exceptions propagate.
    Pass a fresh snapshot to retain folder summaries for browsing after return.
    """
    if progress_interval < 0:
        raise ValueError("进度间隔不能为负数")
    root = _root_path(root_path)
    cancel = cancel_event if cancel_event is not None else Event()
    started = time.monotonic()
    last_report = -float("inf")
    summary = _Summary(root)
    ancestors: list[tuple[_Summary, float]] = []
    # A marker after the children closes a subtree without Python recursion.
    pending: list[tuple[str, str | None] | None] = [(root, None)]
    retained: dict[str, _Summary] = {}
    current = root
    was_cancelled = False

    def finish_folder() -> None:
        nonlocal summary
        child = summary
        summary, child_started = ancestors.pop()
        child.elapsed = time.monotonic() - child_started
        summary.merge(child)
        if child.files:
            retained[child.path] = child

    def warn(path: str, kind: str, message: str) -> None:
        summary.warning_count += 1
        if len(summary.warnings) < WARNING_SAMPLE_LIMIT:
            summary.warnings.append(ScanWarning(path, kind, message))

    def warn_skipped(path: str, info: os.stat_result) -> None:
        if getattr(info, "st_file_attributes", 0) & _REMOTE_ATTRIBUTES:
            warn(path, "cloud_skipped", "已跳过离线占位项")
        else:
            warn(path, "link_skipped", "已跳过链接或重解析点")

    def io_warning(path: str, error: OSError) -> None:
        warn(path, io_error_kind(error), error.strerror or str(error))

    def report(force: bool = False) -> None:
        nonlocal last_report
        if on_progress is None:
            return
        now = time.monotonic()
        if force or now - last_report >= progress_interval:
            last_report = now
            # Each open ancestor already includes all its completed children.
            total, files, folders = summary.total, summary.files, summary.folders
            for parent, _ in ancestors:
                total += parent.total
                files += parent.files
                folders += parent.folders
            on_progress(ScanProgress(display_path(current), files, folders, total, now - started))

    while pending:
        task = pending.pop()
        if task is None:
            finish_folder()
            continue
        directory, bucket = task
        is_root = bucket is None
        if not is_root and cancel.is_set():
            was_cancelled = True
            break
        if not is_root and snapshot is not None:
            ancestors.append((summary, time.monotonic()))
            summary = _Summary(directory)
            pending.append(None)
        file_bucket = "" if snapshot is not None else bucket or ""
        current = directory
        io_directory = io_path(directory)
        # Recheck queued directories: a path may have changed since discovery.
        try:
            info = os.stat(io_directory, follow_symlinks=False)
            if _is_link(info):
                if is_root:
                    raise ValueError("扫描根路径不能是链接、离线占位项或不支持的重解析点")
                warn_skipped(directory, info)
                continue
            if is_root and not stat.S_ISDIR(info.st_mode):
                raise ValueError("请选择文件夹，而非文件")
            if cancel.is_set():
                was_cancelled = True
                break
            iterator = os.scandir(io_directory)
        except OSError as error:
            if is_root:
                if error.filename:
                    error.filename = root
                raise
            io_warning(directory, error)
            continue
        with iterator:
            if is_root:
                report(True)
            while True:
                if cancel.is_set():
                    was_cancelled = True
                    break
                try:
                    entry = next(iterator)
                except StopIteration:
                    break
                except OSError as error:
                    io_warning(directory, error)
                    break
                current = entry.path
                try:
                    metadata = entry.stat(follow_symlinks=False)
                    if _is_link(metadata):
                        warn_skipped(display_path(current), metadata)
                    elif stat.S_ISDIR(metadata.st_mode):
                        summary.folders += 1
                        child = display_path(current)
                        pending.append((child, bucket or child))
                    elif stat.S_ISREG(metadata.st_mode):
                        size = metadata.st_size
                        summary.total += size
                        summary.files += 1
                        summary.folder_sizes[file_bucket] = summary.folder_sizes.get(file_bucket, 0) + size
                        # Match the existing suffix rules for .config and ..hidden.
                        name = entry.name
                        dot = name.rfind(".")
                        extension = name[dot + 1:].lower() if dot > 0 else ""
                        summary.add_type(extension, 1, size)
                        # A size tie still needs the full path as a tiebreaker.
                        if len(summary.largest) < LARGE_FILE_LIMIT or size >= summary.largest[0].size:
                            summary.rank(_Candidate(size, directory, name, metadata.st_mtime))
                    else:
                        warn(display_path(current), "special_file_skipped", "已跳过非普通文件")
                except OSError as error:
                    io_warning(display_path(current), error)
                report()
        if was_cancelled:
            break

    # Cancellation skips the remaining markers, but all counts must still roll up.
    while ancestors:
        finish_folder()
    summary.elapsed = time.monotonic() - started
    result = summary.result(was_cancelled)
    report(True)
    if snapshot is not None:
        snapshot._folders = retained
        snapshot._root = result
    return result
