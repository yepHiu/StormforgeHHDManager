"""WM_DEVICECHANGE reply helper used by the GUI nativeEvent hook.

Kept free of Qt so the defer/allow contract can be tested on Linux.
"""
from src.hal.removal_notifications import BCAST_QUERY_DENY

# DBT_DEVICEQUERYREMOVE
DBT_DEVICEQUERYREMOVE = 0x8001


def native_devicechange_reply(patcher, event, lparam):
    """Return the LRESULT Windows should see for WM_DEVICECHANGE.

    QUERYREMOVE may be BCAST_QUERY_DENY (defer until the in-app transaction
    can run). Other events return 1 (allow / acknowledged).
    If *patcher* is missing, return 1 so we never veto an unknown request.
    """
    if patcher is None or not lparam:
        return 1
    try:
        return patcher.handle_wm_devicechange(event, lparam)
    except Exception:
        # Fail open for the window procedure (do not hang device removal),
        # but never start a SLEEP in this exception path.
        if int(event or 0) == DBT_DEVICEQUERYREMOVE:
            return 1
        return 1


def is_query_deferred(reply):
    return reply == BCAST_QUERY_DENY
