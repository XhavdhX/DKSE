"""Isolated drive metadata and grouping tests. Never query the user's disks."""
import os
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch, MagicMock

from dkse.drives import load_drives, _display_text


class DriveTests(unittest.TestCase):
    def test_load_never_starts_external_process(self):
        with patch("subprocess.run", side_effect=OSError) as process, patch("os.listdrives", return_value=[], create=True), \
             patch("shutil.disk_usage", side_effect=OSError):
            drives, note = load_drives()
            process.assert_not_called()
        expected = [] if os.name == "nt" else [os.path.abspath(os.sep)]
        self.assertEqual([p.path for d in drives for p in d.partitions], expected)
        self.assertIn("逻辑卷", note)

    @unittest.skipUnless(os.name == "nt", "Windows volumes")
    def test_offline_network_volume_does_not_trigger_a_second_probe(self):
        from dkse import win_storage
        with patch("os.listdrives", return_value=["Z:\\"]), \
             patch.object(win_storage, "_drive_type", return_value=4) as kind, \
             patch.object(win_storage, "_volume", return_value=False) as volume, \
             patch.object(win_storage, "_device") as device, patch("shutil.disk_usage") as usage:
            drives, _ = load_drives()
        kind.assert_called_once_with("Z:\\")
        volume.assert_called_once()
        usage.assert_not_called()
        device.assert_not_called()
        self.assertEqual((drives[0].name, drives[0].total), ("Z:\\", 0))

    @unittest.skipUnless(os.name == "nt", "Windows volumes")
    def test_online_share_and_local_label_failure_keep_capacity(self):
        with patch("os.listdrives", return_value=["Z:\\", "D:\\"]), \
             patch("dkse.win_storage._drive_type", side_effect=[4, 3]), \
             patch("dkse.win_storage.volume_info", side_effect=[("Share", "NTFS"), PermissionError()]), \
             patch("dkse.win_storage.disk_number", return_value=None) as number, \
             patch("shutil.disk_usage", return_value=SimpleNamespace(total=10, free=3)):
            drives, _ = load_drives()
        number.assert_called_once_with("D:\\")
        self.assertEqual([(d.partitions[0].label, d.free) for d in drives], [("Share", 3), ("", 3)])

    @unittest.skipUnless(os.name == "nt", "Windows volumes")
    def test_empty_drive_prompts_suppressed_only_during_query(self):
        from dkse import win_storage

        def read_volume(_):
            mode.assert_called_once_with(0x8001, None)
            raise RuntimeError("interrupted")

        with patch("os.listdrives", return_value=["D:\\"]), \
             patch.object(win_storage, "_drive_type", return_value=3), \
             patch.object(win_storage, "_get_mode", return_value=0x8000), \
             patch.object(win_storage, "_set_mode", return_value=True) as mode, \
             patch.object(win_storage, "volume_info", side_effect=read_volume):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                load_drives()
            self.assertEqual(mode.call_args_list, [call(0x8001, None), call(0x8000, None)])

    def test_empty_metadata(self):
        self.assertEqual(_display_text("  "), "未知")
        self.assertEqual(_display_text(" Unspecified "), "未知")
        self.assertEqual(_display_text(" SSD "), "SSD")

    @unittest.skipUnless(os.name == "nt", "Windows volumes")
    def test_preserve_windows_device_names_when_available(self):
        from dkse.drives import _physical_drive
        for name, bus, expected in (
            ("SCSI Disk Device", "USB", "SCSI Disk Device"),
            ("  usb   DISK\x00 ", "USB", "usb   DISK"),
            ("Disk drive", "SATA", "Disk drive"),
            ("USB Disk Device", "USB", "USB Disk Device"),
            ("", "USB", "USB 磁盘（型号未知）"),
            ("", "SATA", "磁盘（型号未知）"),
            ("Example SCSI Disk Device", "USB", "Example SCSI Disk Device"),
            ("USB Disk 3.0", "USB", "USB Disk 3.0"),
        ):
            with self.subTest(name=name), patch("dkse.win_storage.disk_info", return_value=(name, bus, "")):
                drive = _physical_drive(0, [])
                self.assertEqual((drive.name, drive.bus), (expected, bus))

    @unittest.skipUnless(os.name == "nt", "Windows volumes")
    def test_group_once_per_disk_and_isolate_errors(self):
        roots = ["C:\\", "E:\\", "F:\\", "X:\\", "Z:\\"]
        usage = SimpleNamespace(total=100, free=48)
        with patch("os.listdrives", return_value=roots), \
             patch("dkse.win_storage._drive_type", side_effect=[3, 3, 2, 3, 4]), \
             patch("shutil.disk_usage", side_effect=[usage, usage, usage, OSError("locked"), usage]), \
             patch("dkse.win_storage.volume_info", side_effect=[
                 ("System", "NTFS"), ("Data", "NTFS"), ("USB", "exFAT"), OSError(), ("", "")]), \
             patch("dkse.win_storage.disk_number", side_effect=[0, 0, 2, 3]), \
             patch("dkse.win_storage.disk_info", side_effect=[
                 (" My Disk ", "NVMe", "SSD"), ("", "USB", ""), PermissionError()]) as info:
            drives, _ = load_drives()
        self.assertEqual(info.call_count, 3)
        self.assertEqual([p.path for d in drives for p in d.partitions], roots)
        self.assertEqual((drives[0].name, drives[0].total, drives[0].free), ("My Disk", 200, 96))
        self.assertEqual(drives[0].partitions[1].label, "Data")
        self.assertEqual((drives[1].name, drives[1].media), ("USB 磁盘（型号未知）", "未知"))
        self.assertEqual(drives[2].total, 0)
        self.assertEqual(drives[2].partitions[0].filesystem, "未知")
        self.assertEqual(drives[-1].name, "其他逻辑卷")

    @unittest.skipUnless(os.name == "nt", "Windows volumes")
    def test_unmapped_drives_keep_logical_capacity(self):
        with patch("os.listdrives", return_value=["G:\\"]), \
             patch("dkse.win_storage._drive_type", return_value=3), \
             patch("dkse.win_storage.disk_number", side_effect=PermissionError), \
             patch("dkse.win_storage.volume_info", return_value=("中文", "NTFS")), \
             patch("shutil.disk_usage", return_value=SimpleNamespace(total=10, free=2)):
            drives, note = load_drives()
        self.assertIn("逻辑卷", note)
        self.assertEqual((drives[0].used, drives[0].partitions[0].label), (8, "中文"))

    def test_disk_extents_must_identify_one_disk(self):
        from dkse.win_storage import _extent_disk
        data = struct.pack("<I4xI4xQQI4xQQ", 2, 7, 0, 100, 7, 200, 100)
        self.assertEqual(_extent_disk(data), 7)
        self.assertIsNone(_extent_disk(data[:32]))
        self.assertIsNone(_extent_disk(data[:32] + struct.pack("<I4xQQ", 8, 0, 100)))
        self.assertIsNone(_extent_disk(b""))

    def test_device_fields_ignore_serial_and_invalid_offsets(self):
        from dkse.win_storage import _model_and_bus
        strings = b"Vendor  \x00Model X \x00SECRET\x00"
        header = struct.pack("<II4x6I", 40, 36 + len(strings), 36, 45, 0, 54, 17, 0)
        self.assertEqual(_model_and_bus(header + strings), ("Vendor Model X", "NVMe"))
        self.assertEqual(_model_and_bus(b""), ("", ""))
        invalid = struct.pack("<II4x6I", 40, 36, 0, 65535, 0, 0, 7, 0)
        self.assertEqual(_model_and_bus(invalid), ("", "USB"))

    @unittest.skipUnless(os.name == "nt", "Windows handles")
    def test_missing_model_uses_matching_windows_device_name(self):
        from dkse import win_storage
        usb = struct.pack("<II4x6I", 40, 36, 0, 0, 0, 0, 7, 0)
        with patch.object(win_storage, "_device", return_value=MagicMock()), \
             patch.object(win_storage, "_query", side_effect=[usb, b""]), \
             patch.object(win_storage, "_friendly_name", return_value="USB Drive") as lookup:
            self.assertEqual(win_storage.disk_info(3), ("USB Drive", "USB", ""))
            lookup.assert_called_once_with(3)

    @unittest.skipUnless(os.name == "nt", "Windows handles")
    def test_seek_penalty_on_local_disk_and_no_extra_lookup(self):
        from dkse import win_storage
        meta = struct.pack("<II4x6I", 40, 40, 0, 36, 0, 0, 11, 0) + b"ABC\0"
        for flag, media in [(0, "SSD"), (1, "HDD"), (4, "")]:
            with patch.object(win_storage, "_device", return_value=MagicMock()), \
                 patch.object(win_storage, "_query", side_effect=[meta, struct.pack("<IIB3x", 12, 12, flag)]), \
                 patch.object(win_storage, "_friendly_name") as lookup:
                self.assertEqual(win_storage.disk_info(0), ("ABC", "SATA", media))
                lookup.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows handles")
    def test_metadata_access_only_and_handle_closed_on_failure(self):
        from dkse import win_storage
        with patch.object(win_storage, "_open", return_value=341) as opened, \
             patch.object(win_storage, "_close") as close, \
             patch.object(win_storage, "_query", side_effect=OSError):
            with self.assertRaises(OSError):
                win_storage.disk_info(2)
            self.assertEqual(opened.call_args.args[:2], (r"\\.\PhysicalDrive2", 0))
            close.assert_called_once_with(341)
