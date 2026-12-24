"""Test the native shell boundary without displaying Explorer or opening files."""
import ctypes
import unittest
from unittest.mock import Mock

from dkse.explorer import _select_item


class ExplorerTests(unittest.TestCase):
    def test_selects_absolute_item_and_releases_resources(self):
        def parse(path, context, item, flags, attributes):
            ctypes.cast(item, ctypes.POINTER(ctypes.c_void_p))[0] = 1234
            return 0

        shell, ole = Mock(), Mock()
        shell.SHParseDisplayName.side_effect = parse
        shell.SHOpenFolderAndSelectItems.return_value = 0
        ole.CoInitializeEx.return_value = 1
        path = r"C:\A & B\中文, data.exe"
        self.assertTrue(_select_item(path, shell, ole))
        self.assertEqual(shell.SHParseDisplayName.call_args.args[0], path)
        pidl = shell.SHOpenFolderAndSelectItems.call_args.args[0]
        self.assertEqual(pidl.value, 1234)
        shell.SHOpenFolderAndSelectItems.assert_called_once_with(pidl, 0, None, 0)
        ole.CoTaskMemFree.assert_called_once_with(pidl)
        ole.CoUninitialize.assert_called_once_with()

    def test_failed_shell_parse_never_activates_the_item(self):
        shell, ole = Mock(), Mock()
        shell.SHParseDisplayName.return_value = -1
        ole.CoInitializeEx.return_value = 0
        self.assertFalse(_select_item("missing.txt", shell, ole))
        shell.SHOpenFolderAndSelectItems.assert_not_called()
        ole.CoUninitialize.assert_called_once()
