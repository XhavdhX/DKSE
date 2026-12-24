"""Immutable public data exchanged with a future UI."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ScanWarning:
    path: str
    kind: str
    message: str


@dataclass(frozen=True)
class FolderStat:
    name: str
    path: str
    size: int
    percentage: float


@dataclass(frozen=True)
class FileTypeStat:
    """A lowercase suffix, or an empty string for files without a suffix."""

    extension: str
    file_count: int
    size: int
    percentage: float


@dataclass(frozen=True)
class LargeFile:
    name: str
    path: str
    size: int
    modified_at: float


@dataclass(frozen=True)
class ScanProgress:
    current_path: str
    file_count: int
    folder_count: int
    total_size: int
    elapsed_seconds: float


@dataclass(frozen=True)
class ScanResult:
    root_path: str
    total_size: int
    file_count: int
    folder_count: int
    elapsed_seconds: float
    was_cancelled: bool
    folders: tuple[FolderStat, ...]
    file_types: tuple[FileTypeStat, ...]
    large_files: tuple[LargeFile, ...]
    warning_count: int
    warnings: tuple[ScanWarning, ...]

    @property
    def is_complete(self) -> bool:
        """Complete only when traversal ended without omissions."""
        return not self.was_cancelled and self.warning_count == 0
