"""Read Windows volume and device metadata without opening any file contents."""
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import os
import struct


if os.name == "nt":
    _kernel = ct.WinDLL("kernel32", use_last_error=True)
    _open = _kernel.CreateFileW
    _open.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
    _open.restype = wt.HANDLE
    _close = _kernel.CloseHandle
    _close.argtypes = [wt.HANDLE]
    _close.restype = wt.BOOL
    _ioctl = _kernel.DeviceIoControl
    _ioctl.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, wt.LPVOID,
                       wt.DWORD, wt.LPDWORD, wt.LPVOID]
    _ioctl.restype = wt.BOOL
    _volume = _kernel.GetVolumeInformationW
    _volume.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD, wt.LPDWORD, wt.LPDWORD,
                        wt.LPDWORD, wt.LPWSTR, wt.DWORD]
    _volume.restype = wt.BOOL
    _drive_type = _kernel.GetDriveTypeW
    _drive_type.argtypes = [wt.LPCWSTR]
    _drive_type.restype = wt.UINT
    _get_mode = _kernel.GetThreadErrorMode
    _get_mode.argtypes = []
    _get_mode.restype = wt.DWORD
    _set_mode = _kernel.SetThreadErrorMode
    _set_mode.argtypes = [wt.DWORD, wt.LPDWORD]
    _set_mode.restype = wt.BOOL


_VOLUME_EXTENTS = 0x00560000  # IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS
_STORAGE_QUERY = 0x002D1400   # IOCTL_STORAGE_QUERY_PROPERTY
_BUSES = {1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "IEEE 1394", 6: "Fibre Channel",
          7: "USB", 8: "RAID", 9: "iSCSI", 10: "SAS", 11: "SATA", 12: "SD",
          13: "MMC", 14: "Virtual", 15: "VHD", 16: "Storage Spaces", 17: "NVMe",
          18: "SCM", 19: "UFS"}


@contextmanager
def suppress_media_prompts():
    """Return errors for empty removable drives instead of asking for a disk."""
    previous = _get_mode()
    changed = _set_mode(previous | 0x0001, None)  # SEM_FAILCRITICALERRORS
    try:
        yield
    finally:
        if changed:
            _set_mode(previous, None)


@contextmanager
def _device(name: str):
    # Metadata only, shared read/write, OPEN_EXISTING.
    handle = _open(name, 0, 3, None, 3, 0, None)
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        yield handle
    finally:
        _close(handle)


def _query(handle, code: int, request: bytes = b"") -> bytes:
    # A truncated response isn't sufficient to assign a volume to one disk.
    buffer = ct.create_string_buffer(4096)
    used = wt.DWORD()
    if not _ioctl(handle, code, request or None, len(request), buffer, len(buffer),
                  ct.byref(used), None):
        return b""
    return buffer[:used.value]


def drive_type(root: str) -> int:
    return _drive_type(root)


def volume_info(root: str) -> tuple[str, str]:
    label = ct.create_unicode_buffer(261)
    fs = ct.create_unicode_buffer(261)
    if not _volume(root, label, len(label), None, None, None, fs, len(fs)):
        raise ct.WinError(ct.get_last_error())
    return label.value, fs.value


def _extent_disk(data: bytes) -> int | None:
    # VOLUME_DISK_EXTENTS has an aligned 8-byte header, then DISK_EXTENTs.
    if len(data) < 8:
        return None
    count = struct.unpack_from("<I", data)[0]
    if not count or count > (len(data) - 8) // 24:
        return None
    disks = {struct.unpack_from("<I", data, 8 + i * 24)[0] for i in range(count)}
    return disks.pop() if len(disks) == 1 and 0xFFFFFFFF not in disks else None


def disk_number(root: str) -> int | None:
    """Map a previously classified removable or fixed local drive."""
    if len(root) != 3 or root[1:] != ":\\" or not (root[0].isascii() and root[0].isalpha()):
        return None
    with _device("\\\\.\\" + root[:2]) as handle:
        return _extent_disk(_query(handle, _VOLUME_EXTENTS))


def _model_and_bus(data: bytes) -> tuple[str, str]:
    # STORAGE_DEVICE_DESCRIPTOR. Only decode the vendor and product fields.
    if len(data) < 36:
        return "", ""
    size, vendor_offset, product_offset, bus = struct.unpack_from("<4xI4xII8xI", data)
    data = data[:size]

    def field(offset):
        if offset < 36 or offset >= len(data):
            return ""
        end = data.find(b"\0", offset)
        return data[offset:end].decode("ascii", "replace").strip() if end >= 0 else ""

    vendor, product = field(vendor_offset), field(product_offset)
    if vendor.casefold() in {"ata", "nvme", "scsi"} or product.casefold().startswith(vendor.casefold()):
        vendor = ""
    return f"{vendor} {product}".strip(), _BUSES.get(bus, "")


def _friendly_name(number: int) -> str:
    """Some USB bridges omit the model. Match a PnP name by device number only."""
    from uuid import UUID

    setup = ct.WinDLL("setupapi")
    devices = setup.SetupDiGetClassDevsW
    devices.argtypes = [wt.LPVOID, wt.LPCWSTR, wt.HWND, wt.DWORD]
    devices.restype = wt.HANDLE
    enumerate_disk = setup.SetupDiEnumDeviceInterfaces
    enumerate_disk.argtypes = [wt.HANDLE, wt.LPVOID, wt.LPVOID, wt.DWORD, wt.LPVOID]
    detail = setup.SetupDiGetDeviceInterfaceDetailW
    detail.argtypes = [wt.HANDLE, wt.LPVOID, wt.LPVOID, wt.DWORD, wt.LPDWORD, wt.LPVOID]
    property_value = setup.SetupDiGetDeviceRegistryPropertyW
    property_value.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, wt.LPDWORD, wt.LPVOID, wt.DWORD, wt.LPDWORD]
    destroy = setup.SetupDiDestroyDeviceInfoList
    destroy.argtypes = [wt.HANDLE]

    guid = UUID("53f56307-b6bf-11d0-94f2-00a0c91efb8b").bytes_le  # GUID_DEVINTERFACE_DISK
    pool = devices(guid, None, None, 0x12)  # DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    if pool == wt.HANDLE(-1).value:
        return ""
    try:
        # SP_DEVICE_INTERFACE_DATA and SP_DEVINFO_DATA have the same layout.
        header_size = 24 + ct.sizeof(ct.c_void_p)
        interface = ct.create_string_buffer(header_size)
        info = ct.create_string_buffer(header_size)
        struct.pack_into("<I", interface, 0, header_size)
        struct.pack_into("<I", info, 0, header_size)
        path = ct.create_string_buffer(4096)
        struct.pack_into("<I", path, 0, 8 if header_size == 32 else 6)
        index = 0
        while enumerate_disk(pool, None, guid, index, interface):
            index += 1
            if not detail(pool, interface, path, len(path), None, info):
                continue
            try:
                device_path = (ct.c_wchar * ((len(path) - 4) // 2)).from_buffer(path, 4)
                with _device(device_path.value) as handle:
                    data = _query(handle, 0x002D1080)  # IOCTL_STORAGE_GET_DEVICE_NUMBER
            except OSError:
                continue
            if len(data) < 12 or struct.unpack_from("<II", data) != (7, number):
                continue
            name = ct.create_unicode_buffer(512)
            if property_value(pool, info, 12, None, name, ct.sizeof(name), None):  # SPDRP_FRIENDLYNAME
                return name.value.strip()
    finally:
        destroy(pool)
    return ""


def disk_info(number: int) -> tuple[str, str, str]:
    # STORAGE_PROPERTY_QUERY with PropertyStandardQuery, device (0) and seek penalty (7).
    with _device(rf"\\.\PhysicalDrive{number}") as handle:
        name, bus = _model_and_bus(_query(handle, _STORAGE_QUERY, struct.pack("<III", 0, 0, 0)))
        seek = _query(handle, _STORAGE_QUERY, struct.pack("<III", 7, 0, 0))
    if not name:
        try:
            name = _friendly_name(number)
        except (AttributeError, OSError):
            pass
    media = ""
    if len(seek) >= 9 and seek[8] in (0, 1) and bus in {"ATA", "USB", "SATA", "SAS", "NVMe", "SCSI"}:
        media = "HDD" if seek[8] else "SSD"
    return name, bus, media
