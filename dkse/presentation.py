"""Display formatting and explicit report export; no GUI dependency."""
import csv
from datetime import datetime
from html import escape
import os
from pathlib import Path
import re

from .models import ScanResult
from .paths import io_path, windows_path
from .i18n import msg


def size_text(size: int) -> str:
    if size < 1024:
        return f"{size:,} B"
    value = size / 1024
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        if round(value, 1) < 1024 or unit == "PB":
            return f"{value:,.1f} {unit}"
        value /= 1024
    return ""


def modified_text(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError, OverflowError):
        return "未知"


def report_sections(result: ScanResult, language="zh"):
    def tr(source, *args):
        return msg(source, *args).render(language)

    state = tr("已取消，结果不完整") if result.was_cancelled else (
        tr("存在跳过项，结果不完整") if result.warning_count else tr("完整")
    )
    yield tr("扫描摘要"), [tr("项目"), tr("值")], [
        [tr("路径"), result.root_path], [tr("结果状态"), state],
        [tr("总大小（字节）"), result.total_size], [tr("文件数"), result.file_count],
        [tr("文件夹数"), result.folder_count], [tr("耗时（秒）"), f"{result.elapsed_seconds:.1f}"],
        [tr("跳过项总数"), result.warning_count],
    ]
    yield tr("文件夹占用排行"), [tr("名称"), tr("路径"), tr("大小（字节）"), tr("占比（%）")], [
        [x.name if x.path else tr(x.name), x.path, x.size, f"{x.percentage:.1f}"] for x in result.folders
    ]
    yield tr("文件类型占用排行"), [tr("扩展名"), tr("文件数"), tr("大小（字节）"), tr("占比（%）")], [
        [x.extension or tr("（无扩展名）"), x.file_count, x.size, f"{x.percentage:.1f}"] for x in result.file_types
    ]
    yield tr("最大文件 Top 50"), [tr("名称"), tr("路径"), tr("大小（字节）"), tr("修改时间")], [
        [x.name, x.path, x.size, tr(modified_text(x.modified_at))] for x in result.large_files
    ]
    if result.warning_count:
        yield tr("跳过项（显示 {0} / {1}）", len(result.warnings), result.warning_count), [tr("路径"), tr("类型"), tr("原因")], [
            [x.path, tr(warning_title(x.kind)), warning_reason(x.kind, x.message, language=language)] for x in result.warnings
        ]


def _csv_cell(value) -> str:
    text = str(value)
    # Guard spreadsheet formulas, including full-width operators in CJK locales.
    if text.startswith(("\t", "\r", "\n", "\ufeff")) or text.lstrip().startswith(tuple("=+-@＝＋－＠")):
        return "'" + text
    return text


def _markdown_cell(value) -> str:
    text = escape(str(value), quote=False)
    text = re.sub(r"([\\|\[\]`*_~])", r"\\\1", text)
    return text.replace("\r", " ").replace("\n", "<br>")


def export_report(result: ScanResult, destination: str, kind: str, *, language="zh") -> None:
    """Write only to an explicit destination chosen by the user."""
    if kind not in {"csv", "md"}:
        raise ValueError("不支持的报告格式")
    target = Path(io_path(windows_path(os.fspath(destination)))) if os.name == "nt" else Path(destination)
    if kind == "csv":
        with target.open("w", encoding="utf-8-sig", errors="backslashreplace", newline="") as stream:
            writer = csv.writer(stream)
            for title, headers, rows in report_sections(result, language):
                writer.writerow([_csv_cell("# " + title)])
                writer.writerow(map(_csv_cell, headers))
                writer.writerows(map(_csv_cell, row) for row in rows)
                writer.writerow([])
    else:
        lines = [msg("# Dkse 扫描报告").render(language), ""]
        for title, headers, rows in report_sections(result, language):
            lines += ["## " + _markdown_cell(title), "", "| " + " | ".join(map(_markdown_cell, headers)) + " |",
                      "| " + " | ".join("---" for _ in headers) + " |"]
            lines.extend("| " + " | ".join(map(_markdown_cell, row)) + " |" for row in rows)
            lines.append("")
        target.write_text("\n".join(lines), encoding="utf-8", errors="backslashreplace")


def capacity_state(total: int, free: int) -> tuple[float, str]:
    """Return a bounded percentage and a capacity-pressure caption."""
    if total <= 0:
        return 0.0, "容量未知"
    percentage = max(0.0, min(100.0, (total - free) * 100 / total))
    status = "接近满盘" if percentage >= 90 else "偏高" if percentage >= 70 else "正常"
    return percentage, status


def warning_title(kind: str) -> str:
    return {
        "permission_denied": "权限不足",
        "not_found": "找不到路径",
        "path_too_long": "路径过长",
        "io_error": "读取失败",
        "link_skipped": "链接或特殊入口",
        "cloud_skipped": "离线占位项",
        "special_file_skipped": "非普通文件",
    }.get(kind, kind)


def warning_reason(kind: str, message: str, *, language="zh") -> str:
    explanation = {
        "permission_denied": "当前账户无法访问；已跳过并继续扫描。",
        "not_found": "找不到该路径，可能已被移动或删除。",
        "path_too_long": "路径或文件名过长，文件系统无法访问。",
        "io_error": "无法读取此路径，可能是设备或文件系统访问异常。",
        "link_skipped": "未跟随链接或 Windows 重解析点（也可能包含云同步占位项）。",
        "cloud_skipped": "此项未完全保存在本地，访问时可能需要下载。",
        "special_file_skipped": "此条目不是普通文件或文件夹，未计入统计。",
    }.get(kind, "")
    return msg(explanation).render(language) + (" " + msg(message).render(language) if message else "")
