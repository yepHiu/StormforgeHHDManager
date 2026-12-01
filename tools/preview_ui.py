#!/usr/bin/env python3
"""Safe Linux / desktop preview of the management UI.

This is NOT the production entry point (main.py stays Windows-oriented).
It installs Windows API stubs, never opens a real disk, and never sends
ATA/SCSI commands. A realistic sample inventory is injected so the new
theme, slot table, bottom inspector, and settings dialog can be reviewed.

Launch (from the repo root, on a machine with a display):

    /tmp/sf-test-venv/bin/python tools/preview_ui.py

If the venv is missing:

    python3 -m venv /tmp/sf-test-venv
    /tmp/sf-test-venv/bin/pip install PySide6 requests
    /tmp/sf-test-venv/bin/python tools/preview_ui.py

Do not set QT_QPA_PLATFORM=offscreen when you want a visible window.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import linux_stubs
linux_stubs.install()

from PySide6.QtWidgets import QApplication
from src.ui.main_window import MainWindow
from src.core.config_manager import ConfigManager
from src.ui import theme


def sample_inventory():
    managed_id = "USB\\VID_174C&PID_2074\\BAY1|BRIDGEAA"
    unmanaged_id = "USB\\VID_174C&PID_2074\\BAY2|BRIDGEBB"
    sleeping_id = "USB\\VID_174C&PID_2074\\BAY3|BRIDGECC"
    return [
        {
            "index": 3, "model": "WDC WD80EAZZ-00BKWB0", "serial": "BRIDGEAA",
            "pnp_id": "USB\\VID_174C&PID_2074\\BAY1", "managed_id": managed_id,
            "is_removable": True, "interface": "USB (SATA)",
            "status": "Healthy", "temp": "36", "power_on_hours": "12480",
            "reallocated": 0, "pending": 0,
            "health_advice": "状态良好。重映射与待处理扇区均为 0。",
            "attributes": [
                {"id": "05", "name": "Reallocated", "name_cn": "重映射扇区",
                 "value": "100", "worst": "100", "raw": "0"},
                {"id": "C5", "name": "Pending", "name_cn": "待处理扇区",
                 "value": "100", "worst": "100", "raw": "0"},
                {"id": "C6", "name": "Offline Uncorrectable", "name_cn": "离线不可纠正",
                 "value": "100", "worst": "100", "raw": "0"},
            ],
            "managed": True,
        },
        {
            "index": 4, "model": "TOSHIBA MG08ACA16TE", "serial": "BRIDGEBB",
            "pnp_id": "USB\\VID_174C&PID_2074\\BAY2", "managed_id": unmanaged_id,
            "is_removable": True, "interface": "USB",
            "status": "未加入白名单（不管理）", "temp": "N/A", "attributes": [],
        },
        {
            "index": 5, "model": "SEAGATE ST16000NM001G", "serial": "BRIDGECC",
            "pnp_id": "USB\\VID_174C&PID_2074\\BAY3", "managed_id": sleeping_id,
            "is_removable": True, "interface": "USB",
            "status": "Sleeping", "temp": "N/A", "attributes": [],
            "health_advice": "该盘处于软件休眠状态。唤醒后才会读取 SMART。",
            "managed": True,
        },
        {
            "index": None, "model": "HGST HUH721010ALE600", "serial": "",
            "pnp_id": "", "managed_id": "",
            "is_removable": True, "interface": "USB",
            "status": "槽位未识别", "temp": "N/A", "attributes": [],
            "slot_missing": True, "slot_key": "SLOT-4", "slot_id": "SLOT-4",
            "slot_ata_serial": "7JJLH50C", "sort_index": 6,
        },
        {
            "index": 0, "model": "Samsung SSD 980 PRO 1TB", "serial": "S5GXNX0",
            "pnp_id": "PCI\\VEN_144D&DEV_A80A", "managed_id": "",
            "is_removable": False, "interface": "NVMe",
            "status": "内置磁盘（不管理）", "temp": "N/A", "attributes": [],
        },
    ]


def main():
    # Visible desktop preview — do not force offscreen here.
    import tempfile
    from src.utils import paths
    preview_dir = tempfile.mkdtemp(prefix="sf-ui-preview-")
    paths.get_base_path = lambda: preview_dir
    app = QApplication(sys.argv)
    theme.apply_theme(app)
    rows = sample_inventory()
    whitelist = [
        "USB\\VID_174C&PID_2074\\BAY1|BRIDGEAA",
        "USB\\VID_174C&PID_2074\\BAY3|BRIDGECC",
    ]

    def _wl(self=None):
        return list(whitelist)

    ConfigManager.get_managed_disk_whitelist = _wl
    window = MainWindow(preview=True, preview_data=rows)
    window.setWindowTitle(window.windowTitle() + "  [UI 预览 · 无真实磁盘]")
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
