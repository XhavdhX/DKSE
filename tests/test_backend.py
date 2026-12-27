"""Use only isolated temporary fixtures, never user data."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import asdict
from io import StringIO
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dkse import ScanJob, scan
from dkse.__main__ import main
from dkse.models import LargeFile
from dkse.scanner import ScanSnapshot, _is_link


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="dkse-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, relative, size):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def test_totals_rankings_and_metadata_only(self):
        self.put("root.txt", 7)
        self.put("a/nested/image.JPG", 20)
        self.put("a/README", 3)
        self.put("b/image.jpg", 10)
        (self.root / "empty").mkdir()
        with patch("builtins.open", side_effect=AssertionError("content read")), patch(
            "pathlib.Path.open", side_effect=AssertionError("content read")
        ):
            result = scan(self.root)
        self.assertEqual((result.total_size, result.file_count, result.folder_count), (40, 4, 4))
        self.assertEqual([item.size for item in result.folders], [23, 10, 7])
        self.assertEqual(result.folders[-1].name, "(根目录文件)")
        self.assertAlmostEqual(sum(item.percentage for item in result.folders), 100)
        self.assertEqual(result.file_types[0].extension, "jpg")
        self.assertEqual((result.file_types[0].size, result.file_types[0].file_count), (30, 2))
        self.assertEqual([item.size for item in result.large_files], [20, 10, 7, 3])
        self.assertTrue(result.is_complete)
        json.dumps(asdict(result))

    def test_empty_and_zero_size(self):
        self.assertEqual(scan(self.root).file_count, 0)
        self.put("zero", 0)
        result = scan(self.root)
        self.assertEqual(result.file_types[0].percentage, 0)
        self.assertEqual(result.folders[0].percentage, 0)

    def test_top_50_is_bounded_and_correct(self):
        for i in range(75):
            self.put(f"{i}.bin", i)
        result = scan(self.root)
        self.assertEqual(len(result.large_files), 50)
        self.assertEqual([item.size for item in result.large_files], list(range(74, 24, -1)))

    def test_top_50_ties_keep_larger_paths_and_only_build_final_items(self):
        paths = [str(self.put(f"file-{i:03d}.dat", 8)) for i in range(80)]
        with patch("dkse.scanner.LargeFile", wraps=LargeFile) as make_file:
            result = scan(self.root)
        self.assertEqual([item.path for item in result.large_files], paths[-50:])
        self.assertEqual(make_file.call_count, 50)

    def test_small_files_still_count_in_progress_and_suffix_groups(self):
        for i in range(50):
            self.put(f"{i}.bin", 100)
        for name in (".config", "..hidden", "archive.TAR.GZ", "a..TxT", "README", "a.中文"):
            self.put(name, 1)
        updates = []
        result = scan(self.root, on_progress=updates.append, progress_interval=0)
        groups = {t.extension: t.file_count for t in result.file_types}
        self.assertEqual(groups, {"bin": 50, "": 2, "hidden": 1, "gz": 1, "txt": 1, "中文": 1})
        self.assertEqual({p.current_path for p in updates[1:]}, {str(p) for p in self.root.iterdir()})
        self.assertEqual(updates[-1].file_count, 56)
        self.assertTrue(all(item.size == 100 for item in result.large_files))

    def test_invalid_roots(self):
        file = self.put("file", 1)
        for path in ("", " ", file):
            with self.subTest(path=path), self.assertRaises(ValueError):
                scan(path)
        with self.assertRaises(FileNotFoundError):
            scan(self.root / "missing")

    def test_hard_links_count_logical_size_per_path(self):
        original = self.put("a.bin", 37)
        os.link(original, self.root / "b.bin")
        result = scan(self.root)
        self.assertEqual((result.file_count, result.total_size), (2, 74))

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_drive_and_quoted_inputs_never_scan_working_directory(self):
        drive = Path.cwd().drive
        for raw in (drive, drive + '"', f'"{drive}\\"'):
            with self.subTest(raw=raw), patch("dkse.scanner.os.stat", side_effect=PermissionError) as check:
                with self.assertRaises(PermissionError):
                    scan(raw)
                self.assertEqual(check.call_args.args[0].removeprefix("\\\\?\\"), drive + "\\")
        target = self.root / "space here"
        target.mkdir()
        for raw in (str(target) + '"', f'"{target}\\"'):
            self.assertEqual(scan(raw).root_path, str(target))
        for raw in ('""', '"', '  "  "  '):
            with self.assertRaises(ValueError):
                scan(raw)

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_literal_names_survive_drill_down_and_quoted_input(self):
        from dkse.paths import io_path
        with tempfile.TemporaryDirectory(dir=io_path(tempfile.gettempdir())) as temp:
            root = Path(temp)
            for n, name in enumerate(("child", "child.", "child ", "O'Brien"), 1):
                (root / name).mkdir()
                (root / name / "data").write_bytes(b"x" * n)
            result = scan(root)
            self.assertEqual(len(result.folders), 4)
            for item in result.folders:
                for raw in (item.path, io_path(item.path), f"'{item.path}'", f'"{item.path}"'):
                    with self.subTest(raw=raw):
                        child = scan(raw)
                        self.assertEqual((child.root_path, child.total_size), (item.path, item.size))

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_reject_ambiguous_paths_before_io(self):
        for raw in ("E:sub", "'E:sub'", r"\\.\NUL", r"\\?\GLOBALROOT\Device",
                    r"C:\NUL", "CON.txt", r"C:\LPT1.\child", r"\\server", "bad\x00path"):
            with self.subTest(raw=raw), patch("os.stat") as check:
                with self.assertRaises(ValueError):
                    scan(raw)
                check.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_long_local_paths_scan_and_display_without_prefix(self):
        with tempfile.TemporaryDirectory(dir="\\\\?\\" + tempfile.gettempdir()) as folder:
            root = Path(folder)
            nested = root.joinpath(*(["segment" * 8] * 6))
            nested.mkdir(parents=True)
            file = nested / "deep.bin"
            file.write_bytes(b"abc")
            visible = str(root).removeprefix("\\\\?\\")
            progress = []
            result = scan(visible, on_progress=progress.append, progress_interval=0)
            self.assertEqual(result.total_size, 3)
            self.assertEqual(result.large_files[0].path, str(file)[4:])
            self.assertEqual(result.folders[0].path, str(root / ("segment" * 8))[4:])
            self.assertTrue(all(not p.current_path.startswith("\\\\?\\") for p in progress))
            self.assertEqual(scan(nested).root_path, str(nested)[4:])
            self.assertEqual(scan(str(nested)[4:]).file_count, 1)

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_unc_is_extended_only_for_io(self):
        unc = r"\\server\share\folder"
        for raw in (unc, r"\\?\UNC\server\share\folder"):
            with patch("dkse.scanner.os.stat", side_effect=PermissionError) as check:
                with self.assertRaises(PermissionError):
                    scan(raw)
                self.assertEqual(check.call_args.args[0], r"\\?\UNC\server\share\folder")

    def test_root_open_failure_propagates(self):
        with patch("dkse.scanner.os.scandir", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                scan(self.root)

    def test_winerror_206_is_not_a_missing_path(self):
        self.put("blocked/file", 4)
        original = os.scandir

        def scandir(path):
            if Path(path).name == "blocked":
                error = FileNotFoundError("too long")
                error.winerror = 206
                raise error
            return original(path)

        with patch("dkse.scanner.os.scandir", side_effect=scandir):
            result = scan(self.root)
        self.assertEqual(result.warnings[0].kind, "path_too_long")
        self.assertEqual(result.warnings[0].path, str(self.root / "blocked"))

    def test_only_resident_cloud_tags_are_allowed(self):
        attrs = stat.FILE_ATTRIBUTE_REPARSE_POINT
        for tag in (0x9000001A, 0x9000F01A):
            info = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=attrs, st_reparse_tag=tag)
            self.assertFalse(_is_link(info))
            for flag in (stat.FILE_ATTRIBUTE_OFFLINE, 0x40000, 0x400000):
                info.st_file_attributes = attrs | flag
                self.assertTrue(_is_link(info))
        for tag in (0, 0xA0000003, 0xA000000C, 0x9000001B, 0x9001001A):
            self.assertTrue(_is_link(SimpleNamespace(st_mode=stat.S_IFDIR,
                            st_file_attributes=attrs, st_reparse_tag=tag)))

    def test_cloud_directory_counts_only_local_files_and_rechecks_pending_folders(self):
        attrs = stat.FILE_ATTRIBUTE_REPARSE_POINT
        local = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=attrs,
                                st_reparse_tag=0x9000001A)
        online = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=attrs | 0x00400000,
                                 st_reparse_tag=0x9000001A)
        self.put("local.txt", 3)
        self.put("pending/hidden.txt", 30)
        with patch("dkse.scanner.os.stat", side_effect=[local, online]):
            result = scan(self.root)
        self.assertEqual(result.total_size, 3)
        self.assertEqual(result.warnings[0].kind, "cloud_skipped")
        with patch("dkse.scanner.os.stat", return_value=online), \
             patch("dkse.scanner.os.scandir") as listing:
            with self.assertRaises(ValueError):
                scan(self.root)
            listing.assert_not_called()

    def test_no_extension_collision_and_cli_compatibility(self):
        self.put("README", 6)
        self.put("real.(no extension)", 3)
        self.assertEqual([(t.extension, t.size) for t in scan(self.root).file_types],
                         [("", 6), ("(no extension)", 3)])
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main([str(self.root)]), 0)
        rows = json.loads(output.getvalue())["file_types"]
        self.assertEqual([(r["extension"], r["has_extension"]) for r in rows],
                         [("(no extension)", False), ("(no extension)", True)])

    def test_cli_can_run_in_worker_thread(self):
        with redirect_stdout(StringIO()) as output, ThreadPoolExecutor(max_workers=1) as pool:
            self.assertEqual(pool.submit(main, [str(self.root)]).result(timeout=5), 0)
        self.assertTrue(json.loads(output.getvalue())["is_complete"])

    def test_pre_cancel_and_mid_scan_return_partial_results(self):
        for i in range(10):
            self.put(str(i), 2)
        cancel = Event()
        cancel.set()
        result = scan(self.root, cancel_event=cancel)
        self.assertTrue(result.was_cancelled)
        self.assertEqual(result.file_count, 0)
        cancel.clear()
        snapshots = []

        def progress(snapshot):
            snapshots.append(snapshot)
            if snapshot.file_count >= 3:
                cancel.set()

        result = scan(self.root, cancel_event=cancel, on_progress=progress, progress_interval=0)
        self.assertTrue(result.was_cancelled)
        self.assertFalse(result.is_complete)
        self.assertEqual((result.file_count, result.total_size), (3, 6))
        self.assertEqual(sum(item.size for item in result.folders), 6)
        self.assertEqual(snapshots[-1].total_size, 6)

    def test_cancelled_snapshot_rolls_up_the_active_branch_and_marks_it_partial(self):
        for i in range(5):
            self.put(f"child/deep/{i}.txt", 2)
        cancel = Event()
        snapshot = ScanSnapshot()
        updates = []

        def progress(update):
            updates.append(update)
            if update.file_count == 2:
                cancel.set()

        root = scan(self.root, snapshot=snapshot, cancel_event=cancel,
                    on_progress=progress, progress_interval=0)
        self.assertEqual((updates[-1].total_size, updates[-1].folder_count), (4, 2))
        for result, folders in ((root, 2), (snapshot.get(str(self.root / "child")), 1),
                                (snapshot.get(str(self.root / "child/deep")), 0)):
            self.assertTrue(result.was_cancelled)
            self.assertEqual((result.file_count, result.total_size, result.folder_count), (2, 4, folders))
            self.assertEqual(result.folders[0].size, 4)

    def test_snapshot_ranks_ties_across_siblings_and_excludes_other_branches(self):
        for prefix in ("a", "b"):
            for i in range(30):
                self.put(f"{prefix}/{i:02}.txt", 1)
        self.put("b/nested/zero", 0)
        snapshot = ScanSnapshot()
        result = scan(self.root, snapshot=snapshot)
        self.assertEqual([f.path for f in result.large_files],
                         [str(self.root / "a" / f"{i:02}.txt") for i in range(10, 30)] +
                         [str(self.root / "b" / f"{i:02}.txt") for i in range(30)])
        self.assertEqual(snapshot.get(str(self.root / "a")).file_count, 30)
        child = snapshot.get(str(self.root / "b"))
        self.assertEqual((child.file_count, child.folder_count), (31, 1))
        self.assertEqual([(f.name, f.size) for f in child.folders if f.path], [("nested", 0)])
        self.assertEqual(snapshot.get(str(self.root / "b/nested")).file_types[0].percentage, 0)

    def test_permission_error_does_not_abort_other_directories(self):
        self.put("blocked/file", 100)
        self.put("good/file", 5)
        original = os.scandir

        def scandir(path):
            if Path(path).name == "blocked":
                raise PermissionError("denied")
            return original(path)

        with patch("dkse.scanner.os.scandir", side_effect=scandir):
            result = scan(self.root)
        self.assertEqual(result.total_size, 5)
        self.assertEqual(result.warning_count, 1)
        self.assertEqual(result.warnings[0].kind, "permission_denied")
        self.assertFalse(result.is_complete)

    def test_iterator_failure_keeps_partial_result(self):
        self.put("file", 9)
        original = os.scandir

        class BrokenIterator:
            def __enter__(inner):
                return inner
            def __exit__(inner, *args):
                inner.iterator.close()
            def __next__(inner):
                if inner.read:
                    raise OSError("enumeration failed")
                inner.read = True
                return next(inner.iterator)
            def __init__(inner):
                inner.iterator = original(self.root)
                inner.read = False

        with patch("dkse.scanner.os.scandir", return_value=BrokenIterator()):
            result = scan(self.root)
        self.assertEqual(result.total_size, 9)
        self.assertEqual(result.warning_count, 1)

    def test_symlink_loop_is_skipped(self):
        self.put("file", 4)
        try:
            (self.root / "loop").symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("OS does not permit creating symlinks")
        result = scan(self.root)
        self.assertEqual(result.total_size, 4)
        self.assertEqual(result.warnings[0].kind, "link_skipped")
        with self.assertRaises(ValueError):
            scan(self.root / "loop")

    def test_windows_junction_loop_is_skipped(self):
        if os.name != "nt":
            self.skipTest("Windows junction test")
        self.put("file", 6)
        link = self.root / "junction"
        # Both paths belong to the temporary fixture and contain no user input.
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(self.root)],
            capture_output=True,
        )
        if created.returncode:
            self.skipTest("OS does not permit junction creation")
        try:
            result = scan(self.root)
            self.assertEqual(result.total_size, 6)
            self.assertEqual(result.warnings[0].kind, "link_skipped")
        finally:
            link.rmdir()

    def test_reparse_metadata_detection(self):
        class Metadata:
            st_mode = stat.S_IFDIR
            st_file_attributes = stat.FILE_ATTRIBUTE_REPARSE_POINT
        self.assertTrue(_is_link(Metadata()))

    def test_warning_samples_are_bounded(self):
        for i in range(5):
            (self.root / str(i)).mkdir()
        original = os.scandir

        def scandir(path):
            if Path(path).name != self.root.name:
                raise PermissionError("denied")
            return original(path)

        with patch("dkse.scanner.os.scandir", side_effect=scandir), patch(
            "dkse.scanner.WARNING_SAMPLE_LIMIT", 2
        ):
            result = scan(self.root)
        self.assertEqual(result.warning_count, 5)
        self.assertEqual(len(result.warnings), 2)

    def test_background_job_and_errors(self):
        self.put("file", 12)
        job = ScanJob(str(self.root)).start()
        self.assertEqual(job.result(timeout=5).total_size, 12)
        self.assertTrue(job.done)
        self.assertEqual(job.progress.file_count, 1)
        with self.assertRaises(RuntimeError):
            job.start()
        with self.assertRaises(RuntimeError):
            ScanJob(str(self.root)).result()
        bad = ScanJob(str(self.root / "missing")).start()
        with self.assertRaises(FileNotFoundError):
            bad.result(timeout=5)
        cancelled = ScanJob(str(self.root))
        cancelled.cancel()
        self.assertTrue(cancelled.start().result(timeout=5).was_cancelled)

    def test_cli_json_and_error_status(self):
        self.put("中文.JPG", 13)
        completed = subprocess.run(
            [sys.executable, "-B", "-m", "dkse", str(self.root)],
            capture_output=True, text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["total_size"], 13)
        failed = subprocess.run(
            [sys.executable, "-B", "-m", "dkse", str(self.root / "missing")],
            capture_output=True,
        )
        self.assertEqual(failed.returncode, 2)
        self.assertEqual(failed.stdout, b"")


if __name__ == "__main__":
    unittest.main()
