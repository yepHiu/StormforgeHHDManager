"""Pure list/selection helpers for the slot table (no Qt, no hardware)."""
import re

LOADING_STATUSES = ("待检测", "正在读取健康信息…", "Unknown", "", "检测中")
TABLE_COLUMNS = ("槽位", "型号", "管理", "状态", "温度", "操作")


def row_key(disk):
    """Stable identity for a row across incremental updates.

    Slot placeholders often have an empty serial; the key must still be stable
    via slot_key / slot_id.
    """
    disk = disk or {}
    if disk.get("slot_summary"):
        return "summary:history"
    slot = disk.get("slot_key") or disk.get("slot_id") or ""
    if disk.get("slot_missing"):
        return "slot:" + (slot or disk.get("managed_id") or "")
    managed_id = disk.get("managed_id") or ""
    if managed_id:
        return "id:" + managed_id
    serial = disk.get("serial") or ""
    index = disk.get("index")
    return "disk:%s:%s" % (index, serial)


def selection_identity(disk):
    disk = disk or {}
    return {
        "managed_id": disk.get("managed_id") or "",
        "slot_key": disk.get("slot_key") or disk.get("slot_id") or "",
        "serial": disk.get("serial") or "",
        "row_key": row_key(disk),
    }


def _match(row, attr, value):
    if attr == "row_key":
        return row_key(row) == value
    if attr == "slot_key":
        return (row.get("slot_key") or row.get("slot_id") or "") == value
    return (row.get(attr) or "") == value


def choose_selection(previous, rows, *, allow_default_first=False):
    """Restore selection by managed_id, then slot key, then serial.

    If the previous identity is gone, return None (do not jump to the first
    row). A default first-row pick is allowed only when *allow_default_first*
    is set, which is reserved for the initial paint so the window has focus.
    """
    rows = list(rows or [])
    if not rows:
        return None
    if previous:
        for attr in ("managed_id", "slot_key", "serial", "row_key"):
            value = previous.get(attr) or ""
            if not value:
                continue
            for row in rows:
                if _match(row, attr, value):
                    return row
        return None
    if not allow_default_first:
        return None
    for row in rows:
        if row.get("slot_summary") or row.get("slot_missing"):
            continue
        if row.get("managed_id") and row.get("is_removable"):
            return row
    for row in rows:
        if not row.get("slot_summary"):
            return row
    return rows[0]


def sort_disks(data):
    data = list(data or [])
    data.sort(key=lambda x: (
        not x.get("is_removable", False),
        x.get("sort_index", x.get("index") if x.get("index") is not None else 9000),
        row_key(x),
    ))
    return data


def is_internal_disk(disk):
    disk = disk or {}
    return (not disk.get("is_removable")
            and not disk.get("slot_missing")
            and not disk.get("slot_summary"))


def slot_number(disk, rows=None):
    """Bay number shown in the 槽位 column. Internal disks are '—'."""
    disk = disk or {}
    if disk.get("slot_summary") or is_internal_disk(disk):
        return "—"
    for key in (disk.get("slot_id"), disk.get("slot_key")):
        if not key:
            continue
        match = re.search(r"(\d+)\s*$", str(key))
        if match:
            return str(int(match.group(1)))
    if rows:
        number = 0
        target = row_key(disk)
        for row in rows:
            if row.get("slot_summary") or is_internal_disk(row):
                continue
            number += 1
            if row_key(row) == target:
                return str(number)
    return "—"


def display_name(disk):
    """Model text for the 型号 column (and inspector titles)."""
    return display_model(disk)


def display_model(disk):
    model = (disk or {}).get("model") or ""
    if disk.get("slot_summary"):
        return "历史槽位 %s 个" % disk.get("hidden_count", 0)
    if disk.get("slot_missing"):
        return "上次 %s" % (model or "未知硬盘")
    return model or "未知型号"


def manage_kind(disk, whitelist=None):
    whitelist = set(whitelist or ())
    disk = disk or {}
    if disk.get("slot_summary"):
        return "history"
    if disk.get("slot_missing"):
        return "none"
    if is_internal_disk(disk):
        return "internal"
    managed_id = disk.get("managed_id") or ""
    if managed_id and managed_id in whitelist:
        return "managed"
    return "unmanaged"


def manage_label(kind):
    return {
        "managed": "已管理",
        "unmanaged": "未管理",
        "internal": "内置",
        "none": "—",
        "history": "—",
    }.get(kind, "—")


def display_status(disk, kind=None):
    """Short status text matching the approved table copy."""
    disk = disk or {}
    status = disk.get("status") or ""
    if disk.get("slot_missing") or "槽位未识别" in status:
        return "槽位未识别"
    if status in ("Sleeping", "休眠"):
        return "休眠"
    if status == "Healthy":
        return "健康"
    if status == "Warning":
        return "警告"
    if "Failed" in status or "Error" in status or status == "Critical":
        return "异常"
    if kind is None:
        kind = manage_kind(disk)
    if kind == "unmanaged" or status.startswith("未加入白名单"):
        return "未检测"
    if kind == "internal" or "不管理" in status:
        return "不管理"
    if status in LOADING_STATUSES or status == "待检测":
        return "检测中"
    return status or "—"


def display_temp(disk):
    temp = (disk or {}).get("temp")
    if temp in (None, "", "N/A", "—"):
        return "—"
    text = str(temp).strip()
    text = text.replace("℃", "°C")
    if text.endswith("°C") or text.endswith("C"):
        if text.endswith("C") and not text.endswith("°C"):
            text = text[:-1] + "°C"
        return text
    return text + "°C"


def row_action(disk, kind=None):
    disk = disk or {}
    if disk.get("slot_missing"):
        return "restore"
    if disk.get("slot_summary"):
        return "history"
    kind = kind or manage_kind(disk)
    if kind == "managed":
        return "eject"
    return None


def inspector_title(disk, rows=None):
    disk = disk or {}
    model = display_model(disk)
    if disk.get("slot_summary"):
        return model
    if is_internal_disk(disk):
        return "内置 · %s" % model
    slot = slot_number(disk, rows)
    if slot and slot != "—":
        return "槽位 %s · %s" % (slot, model)
    return model


def material_signature(rows):
    """Identity + user-visible fields; used to skip no-op UI refreshes."""
    parts = []
    for disk in rows or []:
        attrs = disk.get("attributes") or []
        parts.append((
            row_key(disk),
            disk.get("model"),
            disk.get("status"),
            disk.get("temp"),
            disk.get("serial"),
            disk.get("managed_id"),
            bool(disk.get("slot_missing")),
            bool(disk.get("slot_summary")),
            disk.get("is_removable"),
            disk.get("index"),
            disk.get("power_on_hours"),
            disk.get("reallocated"),
            disk.get("pending"),
            disk.get("health_advice"),
            len(attrs),
            disk.get("hidden_count"),
        ))
    return tuple(parts)


def identity_signature(rows):
    return tuple(row_key(d) for d in rows or [])


def detail_identity(disk):
    if not disk:
        return ""
    return row_key(disk)
