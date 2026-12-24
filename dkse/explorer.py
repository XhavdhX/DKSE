"""Select one item in Windows Explorer without invoking its default action."""
import ctypes as ct
import os


def select_file(path: str) -> bool:
    """Return False if the caller should open only the parent directory."""
    if os.name != "nt":
        return False
    try:
        return _select_item(path, ct.WinDLL("shell32"), ct.WinDLL("ole32"))
    except (AttributeError, OSError):
        return False


def _select_item(path, shell, ole):
    pidl = ct.c_void_p()
    parse = shell.SHParseDisplayName
    parse.argtypes = [ct.c_wchar_p, ct.c_void_p, ct.POINTER(ct.c_void_p), ct.c_ulong, ct.c_void_p]
    parse.restype = ct.c_long
    select = shell.SHOpenFolderAndSelectItems
    select.argtypes = [ct.c_void_p, ct.c_uint, ct.c_void_p, ct.c_ulong]
    select.restype = ct.c_long
    ole.CoTaskMemFree.argtypes = [ct.c_void_p]
    ole.CoTaskMemFree.restype = None
    ole.CoInitializeEx.argtypes = [ct.c_void_p, ct.c_ulong]
    ole.CoInitializeEx.restype = ct.c_long
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    if ole.CoInitializeEx(None, 2) < 0:  # COINIT_APARTMENTTHREADED
        return False
    try:
        if parse(path, None, ct.byref(pidl), 0, None) < 0 or not pidl.value:
            return False
        # With zero children, the absolute PIDL identifies the item to select.
        return select(pidl, 0, None, 0) >= 0
    finally:
        if pidl.value:
            ole.CoTaskMemFree(pidl)
        ole.CoUninitialize()
