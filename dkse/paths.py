"""Keep Windows extended-length I/O paths separate from user-facing paths."""
import os
import re

_EXTENDED = "\\\\?\\"
_UNC = "\\\\?\\UNC\\"
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.I | re.ASCII)


def root_path(value: str | os.PathLike[str]) -> str:
    """Resolve a scan input without probing storage or resolving links."""
    raw = os.fspath(value)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("请输入文件夹路径")
    if os.name != "nt":
        return os.path.abspath(raw)

    # Only trim outside quotes. A quoted argument ending in a backslash
    # can also reach Python with a single literal trailing double quote.
    quoted = raw.strip()
    if quoted.endswith('"'):
        raw = quoted[:-1].removeprefix('"')
    elif len(quoted) >= 2 and quoted[0] == quoted[-1] == "'":
        raw = quoted[1:-1]
    elif re.match(r"^(?:[A-Za-z]:|[\\/]{2})", quoted):
        raw = raw.lstrip()
    if not raw.strip():
        raise ValueError("请输入文件夹路径")
    return windows_path(raw)


def windows_path(raw: str) -> str:
    """Normalize literally. GetFullPathNameW can strip final dots or map NUL to a device."""
    path = display_path(raw.replace("/", "\\"))
    drive, root, tail = os.path.splitroot(path)
    if drive.startswith("\\\\"):
        share = drive[2:].split("\\")
        if len(share) != 2 or any(s in {"", ".", "..", "?"} for s in share):
            raise ValueError("请使用有效的盘符或 UNC 共享路径")
    elif drive:
        if not re.fullmatch("[A-Za-z]:", drive) or (not root and tail):
            raise ValueError("请使用有效的盘符或 UNC 共享路径")
        if not root:
            path += "\\"
    if "\x00" in path or '"' in path or ":" in tail or any(
        _DEVICE.fullmatch(part.partition(".")[0].rstrip(" ")) for part in tail.split("\\")
    ):
        raise ValueError("路径无效或包含 Windows 保留设备名")
    if not drive:
        path = os.path.join(os.getcwd(), path)
    return os.path.normpath(path)


def same_root(value: str, current: str) -> bool:
    try:
        left, right = os.path.normcase(root_path(value)), os.path.normcase(current)
        # A UNC share root may be written with or without the final separator.
        return left.rstrip("\\") == right.rstrip("\\") if os.name == "nt" else left == right
    except (ValueError, OSError):
        return False


def display_path(path: str) -> str:
    if os.name == "nt" and path.startswith(_EXTENDED):
        if path[:8].upper() == _UNC:
            return "\\\\" + path[8:]
        if path[5:7] == ":\\":
            return path[4:]
    return path


def io_path(path: str) -> str:
    """Convert an absolute Windows path for file APIs, never for display."""
    if os.name != "nt" or path.startswith((_EXTENDED, "\\\\.\\")):
        return path
    if path.startswith("\\\\"):
        return _UNC + path[2:]
    return _EXTENDED + path
