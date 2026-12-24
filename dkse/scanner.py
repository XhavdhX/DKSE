"""Metadata-only traversal with bounded largest-file and warning samples."""
import errno
import heapq
import os
import stat
import time
from collections import defaultdict
from collections.abc import Callable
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


def scan(
    root_path: str | os.PathLike[str],
    *,
    cancel_event: Event | None = None,
    on_progress: Callable[[ScanProgress], None] | None = None,
    progress_interval: float = 0.1,
) -> ScanResult:
    """Scan logical file sizes; callbacks run in the caller's thread.

    Invalid roots raise ValueError/OSError. Descendant IO errors become warnings.
    Cancellation returns a coherent partial result. Callback exceptions propagate.
    """
    if progress_interval < 0:
        raise ValueError("进度间隔不能为负数")
    root = _root_path(root_path)
    cancel = cancel_event if cancel_event is not None else Event()
    started = time.monotonic()
    last_report = -float("inf")
    total = files = folders = warning_count = 0
    warnings: list[ScanWarning] = []
    folder_sizes: dict[str, int] = defaultdict(int)
    type_sizes: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    largest: list[tuple[int, str, str, float]] = []
    pending: list[tuple[str, str | None]] = [(root, None)]
    current = root
    was_cancelled = False

    def warn(path: str, kind: str, message: str) -> None:
        nonlocal warning_count
        warning_count += 1
        if len(warnings) < WARNING_SAMPLE_LIMIT:
            warnings.append(ScanWarning(path, kind, message))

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
            on_progress(ScanProgress(display_path(current), files, folders, total, now - started))

    while pending:
        directory, bucket = pending.pop()
        is_root = bucket is None
        if not is_root and cancel.is_set():
            was_cancelled = True
            break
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
                        folders += 1
                        child = display_path(current)
                        pending.append((child, bucket or child))
                    elif stat.S_ISREG(metadata.st_mode):
                        size = metadata.st_size
                        total += size
                        files += 1
                        folder_sizes[bucket or ""] += size
                        # Match the existing suffix rules for .config and ..hidden.
                        name = entry.name
                        dot = name.rfind(".")
                        extension = name[dot + 1:].lower() if dot > 0 else ""
                        group = type_sizes[extension]
                        group[0] += 1
                        group[1] += size
                        # A size tie still needs the full path as a tiebreaker.
                        if len(largest) < LARGE_FILE_LIMIT or size >= largest[0][0]:
                            key = (size, display_path(current), name, metadata.st_mtime)
                            if len(largest) < LARGE_FILE_LIMIT:
                                heapq.heappush(largest, key)
                            else:
                                heapq.heappushpop(largest, key)
                    else:
                        warn(display_path(current), "special_file_skipped", "已跳过非普通文件")
                except OSError as error:
                    io_warning(display_path(current), error)
                report()
        if was_cancelled:
            break

    def percentage(size: int) -> float:
        return size * 100 / total if total else 0.0

    folder_stats = tuple(
        FolderStat(os.path.basename(path) if path else ROOT_FILES, path, size, percentage(size))
        for path, size in sorted(folder_sizes.items(), key=lambda pair: (-pair[1], pair[0]))
    )
    type_stats = tuple(
        FileTypeStat(extension, count, size, percentage(size))
        for extension, (count, size) in sorted(
            type_sizes.items(), key=lambda pair: (-pair[1][1], pair[0])
        )
    )
    result = ScanResult(
        root, total, files, folders, time.monotonic() - started, was_cancelled,
        folder_stats, type_stats,
        tuple(LargeFile(name, path, size, modified)
              for size, path, name, modified in sorted(largest, key=lambda key: (-key[0], key[1]))),
        warning_count, tuple(warnings),
    )
    report(True)
    return result
