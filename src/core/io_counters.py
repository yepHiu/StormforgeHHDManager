"""Disk I/O snapshots for software auto-sleep.

Auto-sleep must prove the disk has been idle. If counters cannot be read,
the caller must fail closed and refuse to SLEEP.

This module never issues ATA/SCSI commands. On non-Windows hosts the default
implementation returns None (no proof of idle). Tests inject snapshots via
`set_snapshot_provider`.
"""
import logging

# IOCTL_DISK_PERFORMANCE = CTL_CODE(IOCTL_DISK_BASE=7, 0, METHOD_BUFFERED, FILE_ANY_ACCESS)
IOCTL_DISK_PERFORMANCE = 0x00070020

_provider = None


def set_snapshot_provider(func):
    """Install a test/double provider: func(disk_index) -> tuple or None."""
    global _provider
    _provider = func
    return func


def reset_snapshot_provider():
    set_snapshot_provider(None)


def get_disk_io_snapshot(disk_index):
    """Return a comparable I/O tuple, or None if idle cannot be proven.

    Tuple is (bytes_read, bytes_written, read_count, write_count). Any change
    means the disk was not idle.
    """
    if _provider is not None:
        try:
            return _provider(disk_index)
        except Exception as exc:
            logging.warning("I/O 计数提供者失败，拒绝将磁盘 %s 视为空闲: %s", disk_index, exc)
            return None
    return _read_windows_disk_performance(disk_index)


def io_activity_changed(previous, current):
    """True when counters show new I/O, or when a sample is missing (not idle)."""
    if previous is None or current is None:
        return True
    return tuple(previous) != tuple(current)


def _read_windows_disk_performance(disk_index):
    """Best-effort read of IOCTL_DISK_PERFORMANCE. Returns None on any failure.

    The handle is opened read-only and is never used for ATA commands.
    """
    try:
        import ctypes
        from ctypes import wintypes
        from src.hal.win32_api import (
            FILE_SHARE_READ, FILE_SHARE_WRITE, GENERIC_READ, OPEN_EXISTING,
        )
        if not hasattr(ctypes, "WinDLL"):
            return None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except Exception:
        return None

    if disk_index is None or int(disk_index) < 0:
        return None
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    path = f"\\\\.\\PhysicalDrive{int(disk_index)}"
    handle = kernel32.CreateFileW(
        path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
        None, OPEN_EXISTING, 0, None,
    )
    invalid = (0, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFF, -1)
    if handle in invalid:
        return None
    try:
        class DISK_PERFORMANCE(ctypes.Structure):
            _fields_ = [
                ("BytesRead", ctypes.c_int64),
                ("BytesWritten", ctypes.c_int64),
                ("ReadTime", ctypes.c_int64),
                ("WriteTime", ctypes.c_int64),
                ("IdleTime", ctypes.c_int64),
                ("ReadCount", wintypes.DWORD),
                ("WriteCount", wintypes.DWORD),
                ("QueueDepth", wintypes.DWORD),
                ("SplitCount", wintypes.DWORD),
                ("QueryTime", ctypes.c_int64),
                ("StorageDeviceNumber", wintypes.DWORD),
                ("StorageManagerName", wintypes.WCHAR * 8),
            ]
        perf = DISK_PERFORMANCE()
        returned = wintypes.DWORD(0)
        ok = kernel32.DeviceIoControl(
            ctypes.c_void_p(handle), IOCTL_DISK_PERFORMANCE,
            None, 0, ctypes.byref(perf), ctypes.sizeof(perf),
            ctypes.byref(returned), None,
        )
        if not ok:
            return None
        return (int(perf.BytesRead), int(perf.BytesWritten),
                int(perf.ReadCount), int(perf.WriteCount))
    except Exception as exc:
        logging.debug("IOCTL_DISK_PERFORMANCE 失败 (disk %s): %s", disk_index, exc)
        return None
    finally:
        kernel32.CloseHandle(handle)
