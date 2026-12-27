"""Desktop integration tests using only temporary data."""
import csv
from dataclasses import replace
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from dkse import scan
from dkse.models import FileTypeStat, LargeFile, ScanWarning
from dkse.drives import Drive, Partition
from dkse.presentation import capacity_state, export_report, size_text, warning_title, warning_reason

HAS_QT = importlib.util.find_spec("PySide6") is not None
if HAS_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog, QHeaderView, QLabel, QProgressBar, QPushButton, QStatusBar
    from PySide6.QtCore import QMimeData, QPoint, QPointF, QSettings, Qt, QUrl, QTimer
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtTest import QTest
    from dkse.gui import MainWindow, ResultTable
    from dkse.theme import STYLE


class ReportTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_frozen_dll_failure_gives_runtime_help_without_a_console(self):
        from dkse import desktop
        original_import = __import__

        def missing(name, *args, **kwargs):
            if name == "PySide6.QtCore":
                raise ImportError("DLL load failed while importing QtCore")
            return original_import(name, *args, **kwargs)

        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "stderr", None), \
             patch("ctypes.windll.user32.MessageBoxW") as box, patch("builtins.__import__", missing):
            self.assertEqual(desktop.main(), 1)
        text = box.call_args.args[1]
        self.assertIn("https://aka.ms/vc14/vc_redist.x64.exe", text)
        self.assertNotIn("pip install", text)

    def test_no_qt_startup_explains_desktop_install(self):
        proc = subprocess.run([sys.executable, "-B", "-S", "-m", "dkse.gui"],
                              capture_output=True, timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(b".[desktop]", proc.stderr)
        self.assertNotIn(b"Traceback", proc.stderr)

    def test_markdown_and_csv_handle_surrogates_and_control_prefixes(self):
        with tempfile.TemporaryDirectory() as folder:
            names = ["![image](dest)", "`a`|<b>&", "bad\ud800", "\tvalue", "\rvalue", "  =x", "＠test"]
            files = tuple(LargeFile(name, name, 0, 0) for name in names)
            result = replace(scan(folder), large_files=files)
            md, csv_file = Path(folder) / "out.md", Path(folder) / "out.csv"
            export_report(result, md, "md")
            export_report(result, csv_file, "csv")
            report = md.read_text(encoding="utf-8")
            self.assertIn(r"!\[image\](dest)", report)
            self.assertIn(r"\`a\`\|&lt;b&gt;&amp;", report)
            self.assertIn(r"bad\ud800", report)
            with csv_file.open(encoding="utf-8-sig", newline="") as stream:
                cells = [row[0] for row in csv.reader(stream) if row]
            self.assertIn(r"bad\ud800", cells)
            for name in names[3:]:
                self.assertIn("'" + name, cells)

    @unittest.skipUnless(os.name == "nt", "Extended-length destination")
    def test_reports_can_be_saved_in_deep_folder(self):
        with tempfile.TemporaryDirectory(dir="\\\\?\\" + tempfile.gettempdir()) as folder:
            root = Path(folder)
            result = scan(root)
            nested = root.joinpath(*(["segment" * 8] * 6))
            nested.mkdir(parents=True)
            for kind in ("md", "csv"):
                dest = nested / ("report." + kind)
                export_report(result, str(dest)[4:], kind)
                self.assertIn("扫描摘要", dest.read_text(encoding="utf-8-sig"))

    def test_no_extension_display_does_not_translate_literal_suffix(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "README").touch()
            (Path(folder) / "literal.(no extension)").touch()
            path = Path(folder) / "out.md"
            export_report(scan(folder), path, "md", language="ja")
            report = path.read_text(encoding="utf-8")
            self.assertIn("| （拡張子なし） |", report)
            self.assertIn("| (no extension) |", report)

    def test_long_path_warning_has_distinct_translations(self):
        self.assertEqual(warning_title("path_too_long"), "路径过长")
        self.assertIn("too long", warning_reason("path_too_long", "", language="en"))
        self.assertIn("長", warning_reason("path_too_long", "", language="ja"))

    def test_reports_and_formula_escape(self):
        with tempfile.TemporaryDirectory(prefix="dkse-report-") as folder:
            root = Path(folder)
            (root / "=name.txt").write_text("abc", encoding="utf-8")
            result = scan(root)
            for kind in ("csv", "md"):
                destination = root / ("report." + kind)
                export_report(result, str(destination), kind)
                self.assertTrue(destination.exists())
            self.assertTrue((root / "report.csv").read_bytes().startswith(b"\xef\xbb\xbf"))
            with (root / "report.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))
            self.assertTrue(any("'=name.txt" in row for row in rows))
            self.assertIn("扫描摘要", (root / "report.md").read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                export_report(result, str(root / "bad"), "html")
            self.assertFalse((root / "bad").exists())

    def test_capacity_thresholds_and_warning_labels(self):
        self.assertEqual(capacity_state(100, 31), (69.0, "正常"))
        self.assertEqual(capacity_state(100, 30), (70.0, "偏高"))
        self.assertEqual(capacity_state(100, 10), (90.0, "接近满盘"))
        self.assertEqual(capacity_state(0, 0), (0.0, "容量未知"))
        self.assertEqual(capacity_state(100, -10)[0], 100)
        self.assertEqual(warning_title("permission_denied"), "权限不足")
        self.assertIn("云同步", warning_reason("link_skipped", ""))

    def test_size_units(self):
        self.assertEqual(size_text(1024), "1.0 KB")
        self.assertEqual(size_text(0), "0 B")
        self.assertEqual(size_text(500), "500 B")
        self.assertEqual(size_text(1048536), "1.0 MB")
        self.assertEqual(size_text(1048500), "1,023.9 KB")

    def test_impossible_free_space_does_not_cancel_other_usage(self):
        drive = Drive("Disk", "USB", "SSD", (
            Partition("C:/", "", "NTFS", 100, 20),
            Partition("D:/", "", "NTFS", 10, 100),
            Partition("F:/", "", "未知", 0, 20),
        ), "Test")
        self.assertEqual(drive.used, 80)
        self.assertEqual(drive.free, 30)


@unittest.skipUnless(HAS_QT, "Install desktop extra for GUI tests")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        preferences = tempfile.TemporaryDirectory(prefix="dkse-settings-")
        self.addCleanup(preferences.cleanup)
        self.settings = QSettings(str(Path(preferences.name) / "test.ini"), QSettings.Format.IniFormat)
        self.window = MainWindow(refresh_drives=False, settings=self.settings)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.window.close)

    def wait_for_scan(self):
        deadline = time.monotonic() + 5
        while self.window.job is not None and time.monotonic() < deadline:
            self.app.processEvents()
            self.window.poll()
            time.sleep(0.01)
        self.assertIsNone(self.window.job)

    def test_window_and_sidebar_use_transparent_multisize_icon(self):
        icon = self.window.windowIcon()
        sizes = {size.width() for size in icon.availableSizes() if size.width() == size.height()}
        self.assertTrue({16, 20, 24, 32, 40, 48, 64, 72, 96, 128, 256} <= sizes)
        for n in sizes:
            image = icon.pixmap(n, n).toImage()
            self.assertTrue(image.hasAlphaChannel())
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
            self.assertEqual(image.pixelColor(image.width() // 2, image.height() // 2).alpha(), 0)
            self.assertGreater(image.pixelColor(image.width() // 5, image.height() // 2).alpha(), 200)
        logo = self.window.findChild(QLabel, "brandIcon")
        self.assertIsNotNone(logo)
        self.assertFalse(logo.pixmap().isNull())
        self.assertEqual(logo.width(), logo.height())
        title = self.window.findChild(QLabel, "brand")
        self.assertEqual(title.text(), "KSE")
        self.assertEqual(title.accessibleName(), "DKSE")
        self.assertTrue(self.window.windowTitle().startswith("DKSE"))

    def test_poll_timer_sleeps_between_jobs_and_survives_overlapping_refresh(self):
        window = self.window
        self.assertFalse(window.timer.isActive())
        with patch("dkse.gui.Thread"), tempfile.TemporaryDirectory() as folder:
            window.refresh_drives()
            self.assertTrue(window.timer.isActive())
            window.scan_path(folder)
            self.wait_for_scan()
            self.assertTrue(window.timer.isActive())
            window.drive_future.set_result(((), ""))
            window.poll()
            self.assertFalse(window.timer.isActive())

            window.scan_path(str(Path(folder) / "missing"))
            self.assertTrue(window.timer.isActive())
            self.wait_for_scan()
            self.assertFalse(window.timer.isActive())

            window.refresh_drives()
            window.drive_future.set_exception(OSError("offline"))
            window.poll()
            self.assertFalse(window.timer.isActive())
            self.assertTrue(window.refresh_button.isEnabled())

    def test_poll_timer_keeps_running_after_drive_query_until_scan_finishes(self):
        window = self.window
        with patch("dkse.gui.Thread"), patch("dkse.gui.ScanJob") as job:
            window.scan_path("example")
            task = job.return_value.start.return_value
            task.done, task.progress = False, None
            window.refresh_drives()
            window.drive_future.set_result(((), ""))
            window.poll()
            self.assertTrue(window.timer.isActive())
            window.cancel_scan()
            self.assertTrue(window.timer.isActive())
            task.done = True
            task.result.side_effect = OSError("stopped")
            window.poll()
            self.assertFalse(window.timer.isActive())

    def test_scan_tip_follows_results_and_language(self):
        window = self.window
        window.show_page(1)
        window.resize(1000, 720)
        self.addCleanup(window.language_picker.setCurrentIndex, 0)
        self.assertTrue(window.scan_tip.isHidden())
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "sub").mkdir()
            (root / "sub" / "notes.txt").write_bytes(b"123")
            window.path.setText(str(root / "missing"))
            window.start_scan()
            self.wait_for_scan()
            self.assertTrue(window.scan_tip.isHidden())
            window.display_result(replace(scan(root), was_cancelled=True))
            self.assertTrue(window.scan_tip.isHidden())
            window.path.setText(folder)
            window.start_scan()
            self.assertTrue(window.scan_tip.isHidden())
            self.wait_for_scan()
            result = window.result_data
            for index, text, action in ((0, "文件资源管理器", "知道了"),
                                        (1, "File Explorer", "Got it"),
                                        (2, "エクスプローラー", "わかりました")):
                window.language_picker.setCurrentIndex(index)
                self.app.processEvents()
                self.assertTrue(window.scan_tip.isVisible())
                self.assertGreaterEqual(window.folder_table.view.viewport().height(),
                                        window.folder_table.view.rowHeight(0))
                self.assertIn(text, window.scan_tip_text.text())
                self.assertEqual(window.scan_tip_button.text(), action)
                self.assertIs(window.result_data, result)
            self.assertEqual(self.settings.allKeys(), ["ui/language"])
            window.start_scan()
            self.assertTrue(window.scan_tip.isHidden())
            self.wait_for_scan()
            self.assertTrue(window.scan_tip.isVisible())

    def test_scan_tip_matches_actions_available_in_the_result(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.window
            window.display_result(scan(folder))
            self.assertIn("拖入", window.scan_tip_text.text())
            (Path(folder) / "README").touch()
            window.display_result(scan(folder))
            self.assertNotIn("蓝色", window.scan_tip_text.text())
            self.assertIn("定位", window.scan_tip_text.text())
            self.addCleanup(window.language_picker.setCurrentIndex, 0)
            for language, text in ((1, "File Explorer"), (2, "エクスプローラー")):
                window.language_picker.setCurrentIndex(language)
                self.assertIn(text, window.scan_tip_text.text())
            window.language_picker.setCurrentIndex(0)
            child = Path(folder) / "child"
            child.mkdir()
            (child / "notes").touch()
            window.display_result(scan(folder))
            self.assertIn("蓝色", window.scan_tip_text.text())
            self.assertIn("子目录", window.scan_tip_text.text())

    def test_scan_tip_buttons_dismiss_independently_across_languages_and_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            empty = scan(root)
            (root / "file.txt").touch()
            files = scan(root)
            (root / "sub").mkdir()
            (root / "sub" / "notes").touch()
            folders = scan(root)

        window = self.window
        window.show_page(1)
        results = (folders, files, empty)
        buttons = []
        for result in results:
            window.display_result(result)
            self.assertTrue(window.scan_tip.isVisible())
            visible = [b for b in window.scan_tip.findChildren(QPushButton) if b.isVisible()]
            self.assertEqual(visible, [window.scan_tip_button])
            buttons.append(visible[0])
        self.assertEqual(len(set(buttons)), 3)
        self.assertEqual(self.settings.allKeys(), [])

        for i, result in enumerate(results):
            window.display_result(result)
            window.language_picker.setCurrentIndex(i)
            self.assertEqual(window.scan_tip_button.text(), ("知道了", "Got it", "わかりました")[i])
            window.scan_tip_button.click()
            self.assertTrue(window.scan_tip.isHidden())
            window.language_picker.setCurrentIndex((i + 1) % 3)
            window.display_result(result)
            self.assertTrue(window.scan_tip.isHidden())
            window.close()
            saved = QSettings(self.settings.fileName(), QSettings.Format.IniFormat)
            window = MainWindow(refresh_drives=False, settings=saved)
            self.addCleanup(window.close)
            window.show_page(1)
            for j, previous in enumerate(results):
                window.display_result(previous)
                self.assertEqual(window.scan_tip.isHidden(), j <= i)

    def test_legacy_dismissal_only_affects_folder_tip(self):
        self.settings.setValue("onboarding/folderTipDismissed", True)
        self.settings.sync()
        window = MainWindow(refresh_drives=False, settings=self.settings)
        self.addCleanup(window.close)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window.display_result(scan(root))
            self.assertFalse(window.scan_tip.isHidden())
            (root / "file.txt").touch()
            window.display_result(scan(root))
            self.assertFalse(window.scan_tip.isHidden())
            self.assertIn("定位", window.scan_tip_text.text())
            (root / "sub").mkdir()
            (root / "sub" / "notes").touch()
            window.display_result(scan(root))
            self.assertTrue(window.scan_tip.isHidden())
        self.assertEqual(self.settings.allKeys(), ["onboarding/folderTipDismissed"])

    def test_scan_tip_accepts_results_with_skips_and_handles_save_error(self):
        with tempfile.TemporaryDirectory() as folder:
            result = replace(scan(folder), warning_count=1,
                             warnings=(ScanWarning(folder, "permission_denied", ""),))
            self.window.display_result(result)
            self.assertFalse(self.window.scan_tip.isHidden())
            with patch.object(self.settings, "status", return_value=QSettings.Status.AccessError):
                self.window.scan_tip_button.click()
            self.assertIn("无法保存", self.window.statusBar().currentMessage())
            self.window.display_result(result)
            self.assertTrue(self.window.scan_tip.isHidden())
            self.assertTrue(self.window.warning_button.isEnabled())

    def test_scan_picker_and_inline_folder_action_start_only_after_confirmation(self):
        w = self.window
        w.show_page(1)
        self.app.processEvents()
        self.assertEqual(w.start.text(), "选择并扫描…")
        self.assertIn(w.browse, w.path.actions())
        self.assertFalse(w.browse.icon().isNull())
        self.assertEqual(w.path.geometry().center().y(), w.start.geometry().center().y())
        with tempfile.TemporaryDirectory() as folder, \
             patch("dkse.gui.QFileDialog.getExistingDirectory") as choose:
            child = Path(folder) / "child"
            child.mkdir()
            choose.side_effect = ["", folder, "", str(child)]
            w.start.click()
            self.assertIsNone(w.job)
            self.assertEqual(w.path.text(), "")
            w.start.click()
            self.assertIsNotNone(w.job)
            self.wait_for_scan()
            first = w.result_data
            self.assertEqual(first.root_path, folder)
            self.assertEqual(w.start.text(), "重新扫描")
            w.path.setFocus()
            QTest.keyClick(w.path, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(choose.call_count, 3)
            self.assertIsNone(w.job)
            self.assertIs(w.result_data, first)
            self.assertEqual(w.path.text(), folder)
            self.assertTrue(w.scan_tip.isVisible())
            w.browse.trigger()
            self.assertIsNotNone(w.job)
            self.wait_for_scan()
            self.assertEqual(w.result_data.root_path, str(child))
            self.assertEqual(choose.call_count, 4)

    def test_scan_button_follows_input_enter_and_rescan(self):
        w = self.window
        w.show_page(1)
        with tempfile.TemporaryDirectory() as folder, \
             patch("dkse.gui.QFileDialog.getExistingDirectory") as choose:
            w.path.setText(folder)
            self.assertEqual(w.start.text(), "开始扫描")
            QTest.keyClick(w.path, Qt.Key.Key_Return)
            self.wait_for_scan()
            self.assertEqual(w.start.text(), "重新扫描")
            (Path(folder) / "sample.txt").write_bytes(b"new")
            w.start.click()
            self.wait_for_scan()
            self.assertEqual(w.result_data.total_size, 3)
            w.path.setText(str(Path(folder) / "other"))
            self.assertEqual(w.start.text(), "开始扫描")
            w.path.setText("   ")
            self.assertEqual(w.start.text(), "选择并扫描…")
            w.path.setText(folder)
            self.assertEqual(w.start.text(), "重新扫描")
            choose.assert_not_called()

    def test_scan_button_cancels_once_and_updates_in_each_language(self):
        w = self.window
        self.addCleanup(w.language_picker.setCurrentIndex, 0)
        with tempfile.TemporaryDirectory() as folder, patch("dkse.gui.ScanJob") as job:
            task = job.return_value.start.return_value
            task.done, task.progress = False, None
            task.result.return_value = replace(scan(folder), was_cancelled=True)
            w.select_partition(folder)
            self.assertIsNone(w.job)
            self.assertEqual(w.start.text(), "开始扫描")
            w.start.click()
            self.assertFalse(w.path.isEnabled())
            self.assertFalse(w.browse.isEnabled())
            for index, text in enumerate(("取消扫描", "Cancel scan", "スキャンを中止")):
                w.language_picker.setCurrentIndex(index)
                self.assertEqual(w.start.text(), text)
                self.assertTrue(w.start.isEnabled())
            w.start.click()
            self.assertFalse(w.start.isEnabled())
            w.language_picker.setCurrentIndex(1)
            self.assertEqual(w.start.text(), "Stopping…")
            w.start.click()
            task.cancel.assert_called_once_with()
            job.assert_called_once_with(folder)
            task.done = True
            w.poll()
            self.assertTrue(w.browse.isEnabled())
            self.assertTrue(w.path.isEnabled())
            self.assertTrue(w.start.isEnabled())
            self.assertEqual(w.start.text(), "Rescan")
            w.path.clear()
            self.assertEqual(w.start.text(), "Choose and scan…")
            self.assertIn("scan", w.browse.toolTip())

    def test_real_scan_and_invalid_path(self):
        with tempfile.TemporaryDirectory(prefix="dkse-ui-") as folder:
            root = Path(folder)
            (root / "中文.txt").write_text("abc")
            self.window.select_partition(folder)
            self.window.start.click()
            self.assertFalse(self.window.path.isEnabled())
            self.wait_for_scan()
            self.assertEqual(self.window.result_data.total_size, 3)
            self.assertEqual(self.window.large_table.model.rowCount(), 1)
            self.assertTrue(self.window.export_csv.isEnabled())
            self.assertEqual(self.window.pages.currentIndex(), 1)
            first = self.window.result_data
            old_metrics = [v.text() for v in self.window.metrics]
            self.window.path.setText(str(root / "missing"))
            self.window.start.click()
            self.assertIs(self.window.result_data, first)
            self.assertFalse(self.window.export_csv.isEnabled())
            self.wait_for_scan()
            self.assertIn("扫描失败", self.window.status.text())
            self.assertEqual(self.window.start.text(), "开始扫描")
            self.assertTrue(self.window.browse.isEnabled())
            self.assertIs(self.window.result_data, first)
            self.assertTrue(self.window.export_csv.isEnabled())
            self.assertEqual(self.window.large_table.model.rowCount(), 1)
            self.assertEqual([v.text() for v in self.window.metrics], old_metrics)
            self.assertEqual(self.window.current_path.toolTip(), folder)
            dest = root / "saved.md"
            with patch("dkse.gui.QFileDialog.getSaveFileName", return_value=(str(dest), "")):
                self.window.export("md")
            self.assertIn("中文.txt", dest.read_text(encoding="utf-8"))

    def test_language_persists_alongside_dismissal_and_invalid_value_defaults_to_chinese(self):
        self.assertEqual(self.settings.allKeys(), [])
        self.window.language_picker.setCurrentIndex(2)
        with tempfile.TemporaryDirectory() as folder:
            result = scan(folder)
        self.window.display_result(result)
        self.window.scan_tip_button.click()
        settings = QSettings(self.settings.fileName(), QSettings.Format.IniFormat)
        self.assertEqual(settings.value("ui/language"), "ja")
        window = MainWindow(refresh_drives=False, settings=settings)
        self.addCleanup(window.close)
        self.assertEqual(window.language_picker.currentData(), "ja")
        self.assertEqual(window.start.text(), "選択してスキャン…")
        window.display_result(result)
        self.assertTrue(window.scan_tip.isHidden())
        settings.setValue("ui/language", "bad")
        other = MainWindow(refresh_drives=False, settings=settings)
        self.addCleanup(other.close)
        self.assertEqual(other.start.text(), "选择并扫描…")

    def test_drop_one_folder_starts_scan_and_rejects_invalid_or_busy_drops(self):
        def drop(urls, action=Qt.DropAction.CopyAction):
            mime = QMimeData()
            mime.setUrls(urls)
            args = action, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
            enter = QDragEnterEvent(QPoint(4, 4), *args)
            self.window.dragEnterEvent(enter)
            event = QDropEvent(QPointF(4, 4), *args)
            self.window.dropEvent(event)
            return enter.isAccepted(), event.isAccepted()

        with tempfile.TemporaryDirectory(prefix="dkse drop ") as folder:
            file = Path(folder) / "foo"
            file.write_bytes(b"hi")
            url = QUrl.fromLocalFile(folder)
            self.assertTrue(self.window.acceptDrops())
            self.assertFalse(self.window.path.acceptDrops())
            self.assertFalse(drop([url, url])[1])
            self.assertFalse(drop([QUrl("https://example.org")])[1])
            self.assertFalse(drop([QUrl.fromLocalFile(str(file))])[1])
            self.assertFalse(drop([url], Qt.DropAction.MoveAction)[1])
            self.assertIsNone(self.window.job)
            self.assertEqual(drop([url]), (True, True))
            self.assertEqual(self.window.pages.currentIndex(), 1)
            self.assertEqual(Path(self.window.path.text()), Path(folder))
            job = self.window.job
            self.assertIsNotNone(job)
            self.assertEqual(drop([url]), (False, False))
            self.assertIs(self.window.job, job)
            self.wait_for_scan()
            self.assertEqual(self.window.result_data.total_size, 2)

    def test_dark_windows_frame_requested_before_creating_windows(self):
        from dkse import desktop
        for platform, scheme, request_dark in (
            ("windows", Qt.ColorScheme.Light, True),
            ("windows", Qt.ColorScheme.Dark, True),
            ("windows", Qt.ColorScheme.Unknown, False),
            ("offscreen", Qt.ColorScheme.Light, False),
        ):
            with self.subTest(platform=platform, scheme=scheme), \
                 patch("PySide6.QtWidgets.QApplication") as application, \
                 patch("dkse.desktop._set_windows_app_id"), \
                 patch("dkse.gui.MainWindow") as window:
                app = application.return_value
                app.arguments.return_value = ["dkse-gui"]
                app.platformName.return_value = platform
                hints = app.styleHints.return_value
                hints.colorScheme.return_value = scheme
                app.exec.return_value = 0
                events = Mock()
                events.attach_mock(hints.setColorScheme, "scheme")
                events.attach_mock(window, "window")
                self.assertEqual(desktop.main(), 0)
                if request_dark:
                    hints.setColorScheme.assert_called_once_with(Qt.ColorScheme.Dark)
                    self.assertEqual(events.mock_calls[0][0], "scheme")
                else:
                    hints.setColorScheme.assert_not_called()
                window.return_value.show.assert_called_once()

    def test_desktop_entry_scans_one_path_and_starts_idle_without_one(self):
        from dkse import desktop
        with tempfile.TemporaryDirectory(prefix="dkse path 中文 ") as folder:
            with patch("PySide6.QtWidgets.QApplication") as app, \
                 patch("dkse.gui.MainWindow") as window:
                app.return_value.exec.return_value = 0
                app.return_value.arguments.return_value = ["dkse-gui", folder]
                self.assertEqual(desktop.main(), 0)
                window.return_value.scan_path.assert_called_once_with(folder)
                app.return_value.setWindowIcon.assert_called_once_with(window.return_value.windowIcon())
                window.reset_mock()
                app.return_value.arguments.return_value = ["dkse-gui"]
                self.assertEqual(desktop.main(), 0)
                window.return_value.scan_path.assert_not_called()

    def test_invalid_desktop_args_show_localized_hint_without_console_or_scan(self):
        from dkse import desktop
        for language, fragment in ((0, "一个文件夹"), (1, "one folder"), (2, "フォルダー")):
            self.window.language_picker.setCurrentIndex(language)
            for args in (["first", "second"], ["--invalid"], ["first", "--bad"], ["--help=oops"]):
                with self.subTest(language=language, args=args), \
                     patch("PySide6.QtWidgets.QApplication") as app, \
                     patch("dkse.gui.MainWindow", return_value=self.window), \
                     patch.object(self.window, "scan_path") as scan_path, \
                     patch.object(sys, "stderr", None), patch.object(sys, "stdout", None):
                    self.window.statusBar().clearMessage()
                    self.window.hide()
                    app.return_value.arguments.return_value = ["dkse-gui", *args]
                    app.return_value.exec.return_value = 0
                    self.assertEqual(desktop.main(), 0)
                    self.assertTrue(self.window.isVisible())
                    scan_path.assert_not_called()
                    self.assertIn(fragment, self.window.statusBar().currentMessage())

    def test_parent_shortcuts_are_scoped_to_folder_view(self):
        with tempfile.TemporaryDirectory() as folder:
            sub = Path(folder) / "sub"
            sub.mkdir()
            (sub / "file").touch()
            self.window.show_page(1)
            result = scan(sub)
            for key, modifier in ((Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier),
                                  (Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)):
                self.window.display_result(result)
                self.window.folder_table.view.setFocus()
                self.app.processEvents()
                QTest.keyClick(self.window.folder_table.view, key, modifier)
                self.wait_for_scan()
                self.assertEqual(Path(self.window.result_data.root_path), Path(folder))
            self.window.path.setText("AB")
            self.window.path.setFocus()
            QTest.keyClick(self.window.path, Qt.Key.Key_Backspace)
            self.assertEqual(self.window.path.text(), "A")
            self.assertIsNone(self.window.job)

    def click_header(self, table, column):
        header = table.view.horizontalHeader()
        x = header.sectionViewportPosition(column) + header.sectionSize(column) // 2
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x, header.height() // 2))
        self.app.processEvents()

    def test_drag_column_widths_survive_resize_and_data_refresh(self):
        w = self.window
        w.show_page(1)
        self.app.processEvents()
        for table in (w.folder_table, w.type_table, w.large_table):
            header = table.view.horizontalHeader()
            self.assertEqual(header.sectionResizeMode(0), QHeaderView.ResizeMode.Interactive)
            width = header.sectionSize(0)
            pos = QPoint(width - 1, header.height() // 2)
            QTest.mousePress(header.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            pos += QPoint(25, 0)
            QTest.mouseMove(header.viewport(), pos)
            QTest.mouseRelease(header.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            self.assertGreater(header.sectionSize(0), width)
        widths = [t.view.columnWidth(0) for t in (w.folder_table, w.type_table, w.large_table)]
        w.resize(1480, 850)
        with tempfile.TemporaryDirectory() as folder:
            w.display_result(scan(folder))
        self.app.processEvents()
        self.assertEqual(widths, [t.view.columnWidth(0) for t in (w.folder_table, w.type_table, w.large_table)])

    def test_default_columns_fit_minimum_window_in_all_languages(self):
        w = self.window
        w.resize(1000, 720)
        w.show_page(1)
        with tempfile.TemporaryDirectory() as folder:
            for i in range(15):
                path = Path(folder) / str(i)
                path.mkdir()
                (path / f"sample.{i}").write_bytes(b"x")
            w.display_result(scan(folder))
        for language in range(3):
            w.language_picker.setCurrentIndex(language)
            self.app.processEvents()
            for table in (w.folder_table, w.type_table, w.large_table):
                header = table.view.horizontalHeader()
                # Some offscreen platforms substitute a wide, fixed-pitch font.
                minimum = sum(header.sectionSizeHint(c) for c in range(4))
                if minimum <= table.view.viewport().width():
                    self.assertFalse(table.view.horizontalScrollBar().isVisible())
                for column in range(4):
                    self.assertGreaterEqual(header.sectionSize(column), header.sectionSizeHint(column))

    def test_header_sort_uses_numeric_values_and_restores_scan_order(self):
        w = self.window
        w.show_page(1)
        groups = (FileTypeStat("a", 9, 2**32, 90), FileTypeStat("b", 1000, 1000, 9),
                  FileTypeStat("c", 80, 93, 1))
        with tempfile.TemporaryDirectory() as folder:
            result = replace(scan(folder), file_types=groups)
        w.display_result(result)
        self.app.processEvents()
        table = w.type_table

        def names():
            return [table.model.index(i, 0).data() for i in range(3)]

        self.assertEqual(names(), ["a", "b", "c"])
        self.click_header(table, 1)
        self.assertEqual(names(), ["b", "c", "a"])
        self.click_header(table, 1)
        self.assertEqual(names(), ["a", "c", "b"])
        self.click_header(table, 1)
        self.assertEqual(names(), ["a", "b", "c"])
        self.click_header(table, 2)
        self.assertEqual(names(), ["a", "b", "c"])
        self.click_header(table, 3)
        self.assertEqual(names(), ["a", "b", "c"])
        self.assertEqual(w.result_data.file_types, groups)

    def test_sorted_folders_keep_selection_links_and_real_paths(self):
        w = self.window
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            child = root / "alpha"
            child.mkdir()
            (child / "small").write_bytes(b"x")
            (root / "large").write_bytes(b"123")
            w.scan_path(folder)
            self.wait_for_scan()
            self.app.processEvents()
            table = w.folder_table
            table.view.setCurrentIndex(table.model.index(1, 2))
            table.view.sortByColumn(2, Qt.SortOrder.AscendingOrder)
            self.assertEqual(table.view.currentIndex().row(), 0)
            self.assertEqual(w.result_path(table), str(child))
            self.assertTrue(table.model.is_link(table.model.index(0, 0)))
            self.assertFalse(table.model.is_link(table.model.index(1, 0)))
            table.view.setCurrentIndex(table.model.index(1, 0))
            self.assertEqual(w.result_path(table), str(root))
            w.scan_folder(table.view.currentIndex())
            self.assertIsNone(w.job)
            w.activate_folder_link(table.model.index(0, 0))
            self.assertIsNone(w.job)
            self.assertEqual(w.result_data.root_path, str(child))
            self.assertFalse(table.model.is_link(table.model.index(0, 0)))

    def test_sorted_large_files_use_exact_timestamp_for_reveal_and_copy(self):
        w = self.window
        w.show_page(1)
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder) / "recent", Path(folder) / "older"
            first.touch()
            second.touch()
            files = (LargeFile(first.name, str(first), 999, 1700000002),
                     LargeFile(second.name, str(second), 90, 1700000001))
            w.display_result(replace(scan(folder), large_files=files))
            self.app.processEvents()
            table = w.large_table
            self.click_header(table, 3)
            table.view.setCurrentIndex(table.model.index(0, 3))
            self.assertEqual(w.result_path(table), str(second))
            with patch("dkse.gui.select_file", return_value=True) as select, \
                 patch("dkse.gui.QApplication.clipboard") as clipboard:
                w.copy_result_path(table)
                w.reveal_file()
                select.assert_called_once_with(str(second))
                clipboard.return_value.setText.assert_called_once_with(str(second))
            w.language_picker.setCurrentIndex(2)
            self.assertEqual(w.result_path(table), str(second))
            self.assertEqual(w.result_data.large_files, files)

    def test_large_file_menu_selects_only_when_requested(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "中文 & , name.exe"
            target.touch()
            self.window.show_page(1)
            self.window.display_result(scan(folder))
            self.app.processEvents()
            table = self.window.large_table
            point = table.view.visualRect(table.model.index(0, 0)).center()
            names = []
            with patch("dkse.gui.select_file", return_value=True) as select, \
                 patch("dkse.gui.QDesktopServices.openUrl") as opener:
                def choose():
                    menu = self.app.activePopupWidget()
                    if menu is None:
                        return
                    actions = menu.actions()
                    menu.close()
                    names.extend(a.text() for a in actions)
                    for action in actions:
                        if action.text() == "在文件资源管理器中定位":
                            action.trigger()
                QTimer.singleShot(40, choose)
                self.window.result_menu(table, point)
                self.assertIn("复制完整路径", names)
                self.assertNotIn("扫描此文件夹", names)
                select.assert_called_once_with(str(target))
                opener.assert_not_called()

    def test_reveal_falls_back_to_folder_and_rejects_missing_files(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "notes.txt"
            target.touch()
            self.window.display_result(scan(folder))
            table = self.window.large_table
            table.view.setCurrentIndex(table.model.index(0, 0))
            with patch("dkse.gui.select_file", return_value=False) as select, \
                 patch("dkse.gui.QDesktopServices.openUrl", return_value=True) as opener, \
                 patch("dkse.gui.QMessageBox.warning") as warning:
                self.window.reveal_file()
                self.assertEqual(Path(opener.call_args.args[0].toLocalFile()), target.parent)
                target.unlink()
                self.window.reveal_file()
                warning.assert_called_once()
                select.assert_called_once()
                opener.assert_called_once()

    def test_failed_root_open_restores_warnings_and_export(self):
        with tempfile.TemporaryDirectory() as folder:
            original = replace(scan(folder), warning_count=1,
                               warnings=(ScanWarning(folder, "permission_denied", ""),))
            self.window.display_result(original)
            self.window.path.setText(folder)
            with patch("dkse.scanner.os.scandir", side_effect=PermissionError("denied")):
                self.window.start_scan()
                self.assertFalse(self.window.warning_button.isEnabled())
                self.wait_for_scan()
            self.assertIs(self.window.result_data, original)
            self.assertTrue(self.window.warning_button.isEnabled())
            self.assertTrue(self.window.export_md.isEnabled())
            for index, expected in enumerate(("权限不足", "Access denied", "権限不足")):
                self.window.language_picker.setCurrentIndex(index)
                self.assertIn(expected, self.window.status.text())

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_scan_button_compares_normalized_paths_without_io(self):
        with tempfile.TemporaryDirectory() as folder:
            result = scan(folder)
            self.window.display_result(result)
            self.window.path.setText("'" + folder + "'")
            self.assertEqual(self.window.start.text(), "重新扫描")
            self.window.display_result(replace(result, root_path="E:\\"))
            with patch("os.stat", side_effect=AssertionError("UI accessed the disk")):
                self.window.path.setText("e:")
                self.assertEqual(self.window.start.text(), "重新扫描")
                self.window.path.setText("E:sub")
                self.assertEqual(self.window.start.text(), "开始扫描")
            self.window.display_result(replace(result, root_path="\\\\server\\share\\"))
            self.window.path.setText(r"\\?\UNC\server\share")
            self.assertEqual(self.window.start.text(), "重新扫描")

    def test_metric_explains_logical_size_in_all_languages(self):
        for index, text in enumerate(("硬链接", "hard link", "ハードリンク")):
            self.window.language_picker.setCurrentIndex(index)
            self.assertIn(text, self.window.metrics[0].parentWidget().toolTip())

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_scan_input_keeps_trailing_space(self):
        with patch("dkse.gui.ScanJob") as job:
            self.window.scan_path("C:\\child ")
            job.assert_called_once_with("C:\\child ")
            self.window.job = None

    def test_second_close_does_not_wait_for_blocked_io(self):
        job = Mock(done=False, progress=None)
        self.window.job = job
        self.window.show_page(0)
        self.assertFalse(self.window.close())
        job.cancel.assert_called_once()
        self.assertIn("再次关闭", self.window.statusBar().currentMessage())
        self.window.language_picker.setCurrentIndex(1)
        self.assertIn("Close again", self.window.statusBar().currentMessage())
        self.assertTrue(self.window.close())
        self.assertFalse(self.window.timer.isActive())

    def test_path_elision_tracks_width_and_language_does_not_add_status_bar(self):
        self.window.show_page(1)
        self.window.resize(1000, 760)
        self.app.processEvents()
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / ("abc" * 50))
            self.window.display_result(replace(scan(folder), root_path=path))
            self.app.processEvents()
            short = self.window.current_path.text()
            self.window.resize(1900, 760)
            self.app.processEvents()
            self.assertGreater(len(self.window.current_path.text()), len(short))
            self.assertEqual(self.window.current_path.toolTip(), path)
        before = self.window.findChild(QStatusBar)
        self.addCleanup(self.window.language_picker.setCurrentIndex, 0)
        self.window.language_picker.setCurrentIndex(1)
        self.assertIs(self.window.findChild(QStatusBar), before)

    def test_enter_browses_selected_real_folder_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            child = root / "sub"
            child.mkdir()
            (child / "file").write_bytes(b"123")
            (root / "file").write_bytes(b"1")
            self.window.scan_path(folder)
            self.wait_for_scan()
            table = self.window.folder_table
            table.view.setFocus()
            self.app.processEvents()
            table.view.setCurrentIndex(table.model.index(1, 0))
            QTest.keyClick(table.view, Qt.Key.Key_Return)
            self.assertIsNone(self.window.job)
            self.assertEqual(self.window.result_data.root_path, folder)
            table.view.setCurrentIndex(table.model.index(0, 2))
            QTest.keyClick(table.view, Qt.Key.Key_Return)
            self.assertIsNone(self.window.job)
            self.assertEqual(self.window.result_data.root_path, str(child))

    def test_overview_selection_and_details(self):
        fixture = Drive("TEST DRIVE", "NVMe", "SSD",
                        (Partition("C:\\", "System", "NTFS", 100, 20),), "Test")
        self.window.render_drives((fixture,), "fixture")
        self.assertEqual(self.window.drive_layout.count(), 2)
        self.window.select_partition("C:\\")
        self.assertEqual(self.window.path.text(), "C:\\")
        self.assertIsNone(self.window.job)
        self.window.set_busy(True)
        self.assertFalse(self.window.partition_buttons[0].isEnabled())
        self.window.set_busy(False)
        self.assertTrue(self.window.partition_buttons[0].isEnabled())

    def test_drive_label_and_mixed_filesystem_translations(self):
        disk = Drive("USB 磁盘（型号未知）", "USB", "SSD", (Partition("C:\\", "System", "NTFS", 100, 20),
                     Partition("D:\\", "", "未知", 0, 0)), "Test")
        self.window.render_drives((disk,), "test")
        labels = self.window.drive_layout.itemAt(0).widget().findChildren(QLabel)
        self.assertIn("C:\\ System", [w.text() for w in labels])
        self.addCleanup(self.window.language_picker.setCurrentIndex, 0)
        for index, name, model in ((0, "未知", "USB 磁盘（型号未知）"),
                                   (1, "Unknown", "USB drive (unknown model)"),
                                   (2, "不明", "USB ドライブ（モデル不明）")):
            self.window.language_picker.setCurrentIndex(index)
            self.assertIn(model, [w.text() for w in labels])
            self.assertTrue(any("NTFS, " + name in w.text() for w in labels))

    def test_partition_bars_and_refresh(self):
        partitions = tuple(Partition(f"{name}:/", name, "NTFS", total, free)
                           for name, total, free in (("C", 100, 70), ("D", 100, 25), ("E", 100, 5), ("F", 0, 0)))
        fixture = Drive("Test disk", "NVMe", "SSD", partitions, "test")
        self.window.render_drives((fixture,), "test")
        card = self.window.drive_layout.itemAt(0).widget()
        bars = card.findChildren(QProgressBar, "partitionUsage")
        self.assertEqual([bar.value() for bar in bars], [300, 750, 950, 0])
        self.assertIn("接近满盘", bars[2].toolTip())
        self.assertEqual(bars[3].toolTip(), "容量未知")
        self.window.render_drives((fixture,), "test")
        self.assertEqual(self.window.drive_layout.count(), 2)

    def test_folder_navigation_and_copy_path(self):
        with tempfile.TemporaryDirectory(prefix="dkse-navigation-") as folder:
            root = Path(folder)
            child = root / "child"
            child.mkdir()
            (child / "inside.txt").write_text("abc")
            (root / "root.txt").write_text("x")
            self.window.scan_path(folder)
            self.wait_for_scan()
            self.app.processEvents()
            original = self.window.result_data
            (child / "later.txt").write_bytes(b"added after the scan")
            # The synthetic root-files group copies the actual root, but cannot drill in.
            table = self.window.folder_table
            root_index = next(i for i, row in enumerate(self.window.result_data.folders) if not row.path)
            table.view.setCurrentIndex(table.model.index(root_index, 0))
            self.assertEqual(self.window.result_path(table), str(root))
            self.assertIsNone(table.model.data(table.view.currentIndex(), Qt.ItemDataRole.FontRole))
            QTest.mouseClick(table.view.viewport(), Qt.MouseButton.LeftButton,
                             pos=table.view.visualRect(table.view.currentIndex()).center())
            self.assertIsNone(self.window.job)
            child_index = next(i for i, row in enumerate(self.window.result_data.folders) if row.path)
            table.view.setCurrentIndex(table.model.index(child_index, 0))
            with patch("dkse.gui.QApplication.clipboard") as clipboard:
                table.view.setFocus()
                QTest.keyClick(table.view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
                clipboard.return_value.setText.assert_called_once_with(str(child))
            name_index = table.model.index(child_index, 0)
            self.assertTrue(table.model.data(name_index, Qt.ItemDataRole.FontRole).underline())
            self.assertEqual(table.model.data(name_index, Qt.ItemDataRole.ForegroundRole).color().name(), "#3b82c4")
            # Other columns select the row without starting a scan.
            size_index = table.model.index(child_index, 2)
            QTest.mouseClick(table.view.viewport(), Qt.MouseButton.LeftButton,
                             pos=table.view.visualRect(size_index).center())
            self.assertIsNone(self.window.job)
            QTest.mouseMove(table.view.viewport(), table.view.visualRect(name_index).center())
            self.assertEqual(table.view.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
            QTest.mouseClick(table.view.viewport(), Qt.MouseButton.LeftButton,
                             pos=table.view.visualRect(name_index).center())
            self.assertIsNone(self.window.job)
            self.assertTrue(table.view.isEnabled())
            self.assertTrue(self.window.up.isEnabled())
            self.assertTrue(self.window.export_csv.isEnabled())
            self.assertEqual(self.window.result_data.root_path, str(child))
            self.assertEqual(self.window.result_data.file_count, 1)
            self.window.large_table.view.setCurrentIndex(self.window.large_table.model.index(0, 0))
            self.assertEqual(self.window.result_path(self.window.large_table), str(child / "inside.txt"))
            report = root / "child.md"
            with patch("dkse.gui.QFileDialog.getSaveFileName", return_value=(str(report), "")):
                self.window.export("md")
            text = report.read_text(encoding="utf-8")
            self.assertIn("inside.txt", text)
            self.assertNotIn("later.txt", text)
            self.assertNotIn("root.txt", text)
            # Parent navigation follows the displayed result, not an unscanned path edit.
            self.window.path.setText("unscanned-path")
            self.window.up.click()
            self.assertIsNone(self.window.job)
            self.assertEqual(self.window.result_data, original)
            self.assertEqual(self.window.path.text(), folder)
            self.assertEqual(self.window.start.text(), "重新扫描")

    def test_nested_navigation_reuses_one_scan_until_explicit_rescan(self):
        w = self.window
        table = w.folder_table
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "child" / "nested"
            nested.mkdir(parents=True)
            file = nested / "small.txt"
            file.write_bytes(b"abc")
            w.scan_path(folder)
            self.wait_for_scan()
            file.write_bytes(b"changed")
            # A failed attempt to load another directory must leave navigation usable.
            w.scan_path(str(root / "missing"))
            self.wait_for_scan()
            with patch("dkse.scanner.os.scandir", side_effect=AssertionError("unexpected rescan")):
                for target in (nested.parent, nested):
                    table.view.setFocus()
                    table.view.setCurrentIndex(table.model.index(0, 0))
                    self.app.processEvents()
                    QTest.keyClick(table.view, Qt.Key.Key_Return)
                    self.assertIsNone(w.job)
                    self.assertEqual(w.path.text(), str(target))
                    self.assertEqual(w.result_data.total_size, 3)
                for key, modifier in ((Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier),
                                      (Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)):
                    QTest.keyClick(table.view, key, modifier)
                    self.assertIsNone(w.job)
                self.assertEqual(w.result_data.root_path, folder)
            w.start.click()
            self.wait_for_scan()
            w.activate_folder_link(table.model.index(0, 0))
            self.assertIsNone(w.job)
            self.assertEqual(w.result_data.root_path, str(nested.parent))
            self.assertEqual(w.result_data.total_size, 7)

    def test_folder_view_ranks_its_own_files_and_counts_only_its_own_skips(self):
        w = self.window
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            child = root / "child"
            sub = child / "sub"
            sub.mkdir(parents=True)
            (child / "empty").mkdir()
            (sub / "blocked").mkdir()
            (root / "blocked").mkdir()
            for i in range(52):
                (root / f"{i}.bin").write_bytes(b"big")
                (sub / f"{i:02}.TXT").write_bytes(b"x")
            (child / "README").touch()
            original = os.scandir

            def listing(path):
                if Path(path).name == "blocked":
                    raise PermissionError("denied")
                return original(path)

            with patch("dkse.scanner.os.scandir", side_effect=listing):
                w.scan_path(folder)
                self.wait_for_scan()
            self.assertEqual(w.result_data.warning_count, 2)
            self.assertTrue(all(f.name.endswith(".bin") for f in w.result_data.large_files))
            w.activate_folder_link(w.folder_table.model.index(1, 0))
            self.assertIsNone(w.job)
            result = w.result_data
            self.assertEqual((result.total_size, result.file_count, result.folder_count), (52, 53, 3))
            self.assertEqual([(f.path, f.size, f.percentage) for f in result.folders],
                             [(str(sub), 52, 100.0), ("", 0, 0.0)])
            self.assertEqual([(g.extension, g.file_count) for g in result.file_types], [("txt", 52), ("", 1)])
            self.assertEqual([f.name for f in result.large_files], [f"{i:02}.TXT" for i in range(2, 52)])
            self.assertEqual(result.warning_count, 1)
            self.assertEqual([item.path for item in result.warnings], [str(sub / "blocked")])
            self.assertTrue(w.warning_button.isEnabled())
            self.addCleanup(w.language_picker.setCurrentIndex, 0)
            for index, text in ((0, "上次扫描结果"), (1, "Previous scan"), (2, "前回のスキャン結果")):
                w.language_picker.setCurrentIndex(index)
                self.assertIn(text, w.status.text())
                self.assertIn("1", w.status.text())
                self.assertIs(w.result_data, result)

    def test_explicit_scan_in_folder_menu_reads_changes_and_resets_scan_scope(self):
        w = self.window
        with tempfile.TemporaryDirectory() as folder:
            child = Path(folder) / "child"
            child.mkdir()
            file = child / "file"
            file.write_bytes(b"old")
            w.scan_path(folder)
            self.wait_for_scan()
            file.write_bytes(b"updated")
            table = w.folder_table

            def choose_scan():
                menu = self.app.activePopupWidget()
                menu.close()
                next(a for a in menu.actions() if a.text() == "扫描此文件夹").trigger()

            QTimer.singleShot(50, choose_scan)
            w.result_menu(table, table.view.visualRect(table.model.index(0, 0)).center())
            self.wait_for_scan()
            self.assertEqual(w.result_data.root_path, str(child))
            self.assertEqual(w.result_data.total_size, 7)
            (Path(folder) / "other").write_bytes(b"x")
            w.up.click()
            self.wait_for_scan()
            self.assertEqual(w.result_data.total_size, 8)

    def test_folder_context_menu_opens_explorer_only_when_chosen(self):
        with tempfile.TemporaryDirectory(prefix="dkse-explorer-") as folder:
            root = Path(folder)
            child = root / "中文 & notes #1"
            child.mkdir()
            (child / "file.txt").write_text("data")
            (root / "larger").write_bytes(b"123456")
            self.window.show_page(1)
            self.window.display_result(scan(root))
            self.window.set_busy(False)
            self.app.processEvents()
            table = self.window.folder_table
            table.view.sortByColumn(2, Qt.SortOrder.AscendingOrder)
            point = table.view.visualRect(table.model.index(0, 0)).center()
            with patch("dkse.gui.QDesktopServices.openUrl", return_value=True) as opener:
                from PySide6.QtCore import QTimer
                observed = {}

                def choose_open():
                    menu = self.app.activePopupWidget()
                    observed["opened_before_choice"] = opener.called
                    if menu is None:
                        return
                    actions = menu.actions()
                    observed["names"] = [action.text() for action in actions]
                    observed["can_scan"] = any(a.isEnabled() and a.text() == "扫描此文件夹" for a in actions)
                    menu.close()
                    next(action for action in actions
                         if action.text() == "在文件资源管理器中打开").trigger()

                QTimer.singleShot(50, choose_open)
                self.window.result_menu(table, point)
                self.assertFalse(observed["opened_before_choice"])
                self.assertIn("复制完整路径", observed["names"])
                self.assertIn("扫描此文件夹", observed["names"])
                self.assertTrue(observed["can_scan"])
                opener.assert_called_once()
                url = opener.call_args.args[0]
                self.assertTrue(url.isLocalFile())
                self.assertEqual(Path(url.toLocalFile()), child)
                self.assertIsNone(self.window.job)

    def test_explorer_missing_folder_and_launch_failure(self):
        with tempfile.TemporaryDirectory(prefix="dkse-explorer-") as folder:
            root = Path(folder)
            (root / "file.txt").write_text("data")
            self.window.display_result(scan(root))
            table = self.window.folder_table
            table.view.setCurrentIndex(table.model.index(0, 0))
            # Root-files aggregate opens the actual scanned folder.
            with patch("dkse.gui.QDesktopServices.openUrl", return_value=False) as opener, patch(
                "dkse.gui.QMessageBox.warning"
            ) as warning:
                self.window.open_folder_in_explorer()
                self.assertEqual(Path(opener.call_args.args[0].toLocalFile()), root)
                warning.assert_called_once()
            with patch("dkse.gui.Path.is_dir", return_value=False), patch(
                "dkse.gui.QDesktopServices.openUrl"
            ) as opener, patch("dkse.gui.QMessageBox.warning") as warning:
                self.window.open_folder_in_explorer()
                opener.assert_not_called()
                warning.assert_called_once()

    def test_language_switch_preserves_scan_and_names(self):
        picker = self.window.language_picker
        self.addCleanup(picker.setCurrentIndex, 0)
        with tempfile.TemporaryDirectory() as folder:
            child = Path(folder) / "文件夹"
            child.mkdir()
            (child / "扫描分析.txt").write_text("123")
            self.window.path.setText(folder)
            self.window.start_scan()
            job = self.window.job
            picker.setCurrentIndex(1)
            self.assertIs(self.window.job, job)
            self.assertEqual(self.window.windowTitle(), "DKSE — Scanning")
            self.wait_for_scan()
            result = self.window.result_data
            table = self.window.folder_table
            name = table.model.index(0, 0)
            table.view.setCurrentIndex(name)
            for index, title, status in ((2, "フォルダー別の使用量", "スキャン完了"),
                                         (1, "Folders by size", "Scan complete"),
                                         (0, "文件夹占用排行", "扫描完成")):
                picker.setCurrentIndex(index)
                self.assertEqual(self.window.status.text(), status)
                self.assertIs(self.window.result_data, result)
                self.assertEqual(table.view.currentIndex().data(), "文件夹")
                self.assertEqual(self.window.path.text(), folder)
                dest = Path(folder) / "report.md"
                export_report(result, str(dest), "md", language=picker.currentData())
                report = dest.read_text(encoding="utf-8")
                self.assertIn(title, report)
                self.assertIn("扫描分析.txt", report)

    def test_cancelled_result_and_warning_state(self):
        from threading import Event
        with tempfile.TemporaryDirectory(prefix="dkse-ui-") as folder:
            cancel = Event()
            cancel.set()
            self.window.display_result(scan(folder, cancel_event=cancel))
            self.window.set_busy(False)
            self.assertIn("结果不完整", self.window.status.text())
            self.assertTrue(self.window.export_md.isEnabled())
            self.assertFalse(self.window.warning_button.isEnabled())

    def test_skipped_items_copy_selected_path_from_any_column(self):
        path = "D:\\" + "中文 long folder\\" * 25 + "file&name.txt"
        warnings = (ScanWarning("other", "permission_denied", ""),
                    ScanWarning(path, "path_too_long", ""))
        with tempfile.TemporaryDirectory() as folder:
            self.window.display_result(replace(scan(folder), warning_count=2, warnings=warnings))

        def interact(dialog):
            dialog.show()
            table = dialog.findChild(ResultTable)
            view = table.view
            view.setFocus()
            self.app.processEvents()
            self.assertEqual(view.columnWidth(0), 350)
            self.assertLess(view.columnWidth(1), view.columnWidth(0))
            self.assertGreater(view.columnWidth(2), view.columnWidth(1))
            self.click_header(table, 0)
            with patch("dkse.gui.QApplication.clipboard") as clipboard:
                view.setCurrentIndex(table.model.index(0, 2))
                QTest.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
                clipboard.return_value.setText.assert_called_once_with(path)
                self.assertIn("已复制完整路径", [w.text() for w in dialog.findChildren(QLabel)])
                view.clearSelection()
                self.assertTrue(any("Ctrl+C" in w.text() for w in dialog.findChildren(QLabel)))
                QTest.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
                clipboard.return_value.setText.assert_called_once_with(path)
            dialog.accept()

        with patch.object(QDialog, "exec", interact):
            self.window.show_warnings()

    def test_invalid_export_path_displays_error(self):
        with tempfile.TemporaryDirectory() as folder:
            self.window.display_result(scan(folder))
            with patch("dkse.gui.QFileDialog.getSaveFileName", return_value=("bad\0name", "")), \
                 patch("dkse.gui.QMessageBox.warning") as warning:
                self.window.export("md")
            warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
