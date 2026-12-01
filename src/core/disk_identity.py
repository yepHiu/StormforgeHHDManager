"""Handle identity checks for privileged ATA / offline commands.

Every SLEEP, STANDBY, offline, or hardware-timer command must validate the
*opened* handle, not just a PhysicalDrive index that can be reused after hotplug.
Fail closed: any mismatch or read failure refuses the command.
"""
import logging

from src.core.disk_whitelist import disk_id, is_external_disk

# STORAGE_BUS_TYPE_USB in ntddstor.h
STORAGE_BUS_TYPE_USB = 7
# IOCTL_STORAGE_QUERY_PROPERTY
IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400


def normalize_serial(value):
    return "".join(str(value or "").split()).upper()


def as_disk_dict(disk):
    if isinstance(disk, dict):
        return {
            "index": disk.get("index"),
            "serial_number": disk.get("serial_number") or disk.get("serial") or "",
            "pnp_id": disk.get("pnp_id") or "",
            "model": disk.get("model") or "",
            "is_removable": bool(disk.get("is_removable", False)),
        }
    return {
        "index": getattr(disk, "index", None),
        "serial_number": getattr(disk, "serial_number", "") or "",
        "pnp_id": getattr(disk, "pnp_id", "") or "",
        "model": getattr(disk, "model", "") or "",
        "is_removable": bool(getattr(disk, "is_removable", False)),
    }


def find_cached_disk(cached_disks, disk_index=None, serial=None, pnp_id=None):
    """Locate a disk in a cache. All provided identity fields must match."""
    want_serial = normalize_serial(serial) if serial else ""
    want_pnp = (pnp_id or "").strip().upper()
    for item in cached_disks or []:
        info = as_disk_dict(item)
        if disk_index is not None and info["index"] != disk_index:
            continue
        if want_serial and normalize_serial(info["serial_number"]) != want_serial:
            continue
        if want_pnp and (info["pnp_id"] or "").strip().upper() != want_pnp:
            continue
        return item
    return None


def is_managed_from_cache(disk_index, cached_disks, allowed, expected_serial=None,
                          expected_pnp=None):
    """Fail-closed whitelist check against a provided inventory cache.

    Never enumerates WMI. Returns the matching disk object or None.
    """
    if not allowed:
        return None
    disk = find_cached_disk(
        cached_disks, disk_index=disk_index,
        serial=expected_serial, pnp_id=expected_pnp,
    )
    if disk is None:
        return None
    if not is_external_disk(disk):
        return None
    ident = disk_id(disk)
    if not ident or ident not in set(allowed):
        return None
    return disk


def parse_storage_device_descriptor(raw):
    """Parse a STORAGE_DEVICE_DESCRIPTOR buffer. raw[28] is the bus type."""
    if not raw or len(raw) < 36:
        raise RuntimeError("无法核对磁盘身份: 描述符过短")
    offset = int.from_bytes(raw[24:28], "little")
    if not 36 <= offset < len(raw):
        raise RuntimeError("磁盘序列号描述符无效")
    serial = raw[offset:].split(b"\0", 1)[0].decode("ascii", "replace")
    bus_type = raw[28]
    return {"serial": serial, "bus_type": bus_type}


def read_handle_identity(handle, device_io_control=None, get_device_number=None):
    """Read index, serial and bus type from an already opened disk handle."""
    import ctypes as C

    if get_device_number is None or device_io_control is None:
        from src.hal.win32_api import Win32API
        if get_device_number is None:
            get_device_number = Win32API.get_device_number
        if device_io_control is None:
            device_io_control = Win32API.device_io_control
        handle = C.c_void_p(handle)

    index = get_device_number(handle)
    query = (C.c_ubyte * 12)()
    descriptor = (C.c_ubyte * 4096)()
    ok, count, error = device_io_control(
        handle, IOCTL_STORAGE_QUERY_PROPERTY, C.byref(query), C.sizeof(query),
        C.byref(descriptor), C.sizeof(descriptor))
    raw = bytes(descriptor[:count]) if count else b""
    if not ok:
        raise RuntimeError(f"无法核对磁盘身份: {error}")
    parsed = parse_storage_device_descriptor(raw)
    parsed["index"] = index
    return parsed


def validate_target_handle(handle, disk, read_identity=None):
    """Check the actual opened disk before sending any modifying commands.

    Raises RuntimeError on mismatch. This is the shared implementation used by
    the shutdown service and every other SLEEP/STANDBY/offline path.
    """
    disk = as_disk_dict(disk)
    reader = read_identity or read_handle_identity
    ident = reader(handle)
    if ident.get("index") != disk["index"]:
        raise RuntimeError("磁盘编号已变化，拒绝操作")
    if normalize_serial(ident.get("serial")) != normalize_serial(disk["serial_number"]):
        raise RuntimeError("实际句柄序列号与白名单目标不匹配")
    if ident.get("bus_type") != STORAGE_BUS_TYPE_USB:
        raise RuntimeError("实际句柄不是 USB 总线，拒绝操作")
    return ident
