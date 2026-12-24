"""Read-only disk metadata. Queries run outside the UI thread."""
from dataclasses import dataclass
import os
import shutil

if os.name == "nt":
    from . import win_storage


@dataclass(frozen=True)
class Partition:
    path: str
    label: str
    filesystem: str
    total: int
    free: int

    def __post_init__(self):
        object.__setattr__(self, "total", max(0, self.total))
        object.__setattr__(self, "free", max(0, min(self.free, self.total)))

    @property
    def used(self):
        return self.total - self.free


@dataclass(frozen=True)
class Drive:
    name: str
    bus: str
    media: str
    partitions: tuple[Partition, ...]
    source: str

    @property
    def total(self):
        return sum(p.total for p in self.partitions)

    @property
    def free(self):
        return sum(p.free for p in self.partitions)

    @property
    def used(self):
        return self.total - self.free


def _display_text(value, fallback="未知") -> str:
    """Normalize missing Windows metadata without guessing device identity."""
    text = str(value or "").strip().strip("\x00").strip()
    if not text or text.casefold() in {"unknown", "unspecified"}:
        return fallback
    return text


def _partition(path: str, drive_type: int | None) -> Partition:
    label, filesystem = "", ""
    if os.name == "nt":
        try:
            label, filesystem = win_storage.volume_info(path)
        except OSError:
            # A disconnected mapping may also report UNKNOWN or NO_ROOT_DIR.
            # Do not wait for another network timeout on the capacity query.
            if drive_type in (0, 1, 4):
                return Partition(path, "", "未知", 0, 0)
    try:
        usage = shutil.disk_usage(path)
        total, free = usage.total, usage.free
    except OSError:
        total = free = 0
    return Partition(path, label, _display_text(filesystem), total, free)


def _physical_drive(number: int, parts: list[Partition]) -> Drive:
    try:
        name, bus, media = win_storage.disk_info(number)
    except OSError:
        name = bus = media = ""
    fallback = "USB 磁盘（型号未知）" if bus == "USB" else "磁盘（型号未知）"
    return Drive(_display_text(name, fallback), _display_text(bus), _display_text(media),
                 tuple(parts), "Windows 存储信息")


def load_drives() -> tuple[tuple[Drive, ...], str]:
    """Map only unambiguous local extents, preserving all other drive letters."""
    if os.name != "nt":
        return _read_drives([os.path.abspath(os.sep)])
    try:
        paths = os.listdrives()
    except OSError:
        paths = []
    with win_storage.suppress_media_prompts():
        return _read_drives(paths)


def _read_drives(paths: list[str]) -> tuple[tuple[Drive, ...], str]:
    grouped: dict[int, list[Partition]] = {}
    logical = []
    for path in paths:
        kind = win_storage.drive_type(path) if os.name == "nt" else None
        part = _partition(path, kind)
        try:
            number = win_storage.disk_number(path) if kind in (2, 3) else None
        except OSError:
            number = None
        if number is None:
            logical.append(part)
        else:
            grouped.setdefault(number, []).append(part)

    drives = tuple(_physical_drive(number, parts) for number, parts in sorted(grouped.items()))
    if not drives:
        drives = tuple(Drive(p.path, "未知", "未知", (p,), "系统容量信息") for p in logical)
        return drives, "当前显示逻辑卷容量；物理硬盘详情不可用。"
    if logical:
        drives += (Drive("其他逻辑卷", "未知", "未知", tuple(logical), "系统容量信息"),)
    return drives, "容量为可访问分区合计；不包含无盘符分区。"
