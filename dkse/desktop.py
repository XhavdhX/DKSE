"""Start the optional Qt interface, including from a console-less launcher."""
import argparse
import sys

from .i18n import msg

APP_USER_MODEL_ID = "DKSE.DiskSpaceExplorer"


def _set_windows_app_id():
    """Keep DKSE windows grouped separately from other pythonw applications."""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        set_id = ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID
        set_id.argtypes = [ctypes.c_wchar_p]
        set_id.restype = ctypes.c_long
        set_id(APP_USER_MODEL_ID)
    except (AttributeError, OSError):
        # The application icon still works on systems without this shell API.
        pass


def _startup_error(missing_package: bool) -> int:
    # Qt itself may be unavailable, including QSettings and QMessageBox.
    language = "zh"
    if sys.platform == "win32":
        import ctypes
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        language = {4: "zh", 17: "ja"}.get(primary, "en")
    frozen = getattr(sys, "frozen", False)
    if missing_package and not frozen:
        message = msg("缺少桌面组件。请在项目目录执行以下命令。").render(language)
        message += '\npython -m pip install -e ".[desktop]"'
    else:
        message = msg(
            "无法加载桌面组件。请安装或修复 Microsoft Visual C++ x64 运行库。如果问题仍然存在，请修复 DKSE 安装。"
        ).render(language)
        message += "\nhttps://aka.ms/vc14/vc_redist.x64.exe"
    if sys.platform == "win32" and (frozen or sys.stderr is None):
        ctypes.windll.user32.MessageBoxW(None, message, "DKSE", 0x10)
    elif sys.stderr is not None:
        print(message, file=sys.stderr)
    return 1


def main() -> int:
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
    except (ImportError, OSError) as error:
        missing = isinstance(error, ModuleNotFoundError)
        if missing and (error.name or "").split(".")[0] not in {"PySide6", "shiboken6"}:
            raise
        if not missing and sys.platform != "win32":
            raise
        return _startup_error(missing)

    from .gui import MainWindow
    from .theme import STYLE

    _set_windows_app_id()
    app = QApplication(sys.argv)
    argv = app.arguments()[1:]
    # With no console, even parser help would otherwise close the window silently.
    parser = argparse.ArgumentParser(description="DKSE 磁盘空间分析", add_help=False)
    parser.add_argument("folder", nargs="?", help="启动后自动扫描的文件夹")
    if argv in (["-h"], ["--help"]) and sys.stdout is not None:
        parser.print_help()
        return 0
    args, extra = parser.parse_known_args(argv)
    if app.platformName() == "windows":
        # Let Qt style native frames, leaving Windows high-contrast mode alone.
        hints = app.styleHints()
        if hints.colorScheme() != Qt.ColorScheme.Unknown:
            hints.setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = MainWindow()
    app.setWindowIcon(window.windowIcon())
    window.show()
    if extra:
        window.show_startup_hint()
    elif args.folder:
        window.scan_path(args.folder)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
