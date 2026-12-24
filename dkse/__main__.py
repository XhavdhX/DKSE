"""Command-line verification entry point; JSON goes to stdout only."""
import argparse
from dataclasses import asdict
import json
import signal
import sys
from threading import Event, current_thread, main_thread

from .scanner import scan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dkse 只读磁盘空间分析")
    parser.add_argument("path", help="要扫描的文件夹或盘符根目录")
    args = parser.parse_args(argv)
    cancel = Event()
    handle_sigint = current_thread() is main_thread()
    if handle_sigint:
        previous = signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        result = scan(args.path, cancel_event=cancel)
    except (OSError, ValueError) as error:
        print(f"扫描失败：{error}", file=sys.stderr)
        return 2
    finally:
        if handle_sigint:
            signal.signal(signal.SIGINT, previous)
    payload = asdict(result)
    # Keep the original CLI spelling while distinguishing a literal suffix.
    for row in payload["file_types"]:
        row["has_extension"] = bool(row["extension"])
        if not row["has_extension"]:
            row["extension"] = "(no extension)"
    payload["is_complete"] = result.is_complete
    print(json.dumps(payload, ensure_ascii=True, indent=2))
    return 130 if result.was_cancelled else (1 if result.warning_count else 0)


if __name__ == "__main__":
    raise SystemExit(main())
