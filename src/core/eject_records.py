"""Eject transaction journal hooks (quarantine / slot state).

Separated so a successful eject cannot mark the slot as failed just because
a progress event was recorded.
"""


def apply_eject_event(monitor, disk_index, pnp_id, eject_target, event, data=None):
    """Update monitor state for one backend.record() event.

    Returns a short status note or "".
    """
    data = data or {}
    note = ""
    if event == "validated" and isinstance(data, dict):
        instance_id = data.get("eject_target") or ""
        if instance_id:
            eject_target["instance_id"] = instance_id
    if event == "sleep_dispatch":
        # Persist intent before E6: a crash must not restart SMART on this PnP.
        if pnp_id:
            monitor.quarantine_eject(pnp_id)
    elif event == "outcome":
        ejected = bool(data.get("ejected"))
        sleep_attempted = bool(data.get("sleep_attempted"))
        if ejected:
            return note
        if sleep_attempted or data.get("state") == "recovery_required":
            # Partial / failed after a SLEEP attempt: keep the disk isolated
            # in the UI so the user can restore the slot instead of probing it.
            if hasattr(monitor, "mark_slot_failed"):
                monitor.mark_slot_failed(disk_index)
            note = (
                "；磁盘已停转并保持在离线状态，"
                "可点「恢复槽位」恢复在线后继续使用。"
            )
    return note
