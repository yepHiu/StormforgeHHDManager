"""Offscreen UI tests for the slot-table + inspector layout and incremental updates."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_stubs
linux_stubs.install()

from PySide6.QtWidgets import QApplication, QMessageBox, QLabel, QPushButton, QDialog
from PySide6.QtCore import Qt, QTimer

from src.ui.list_model import (
    TABLE_COLUMNS, choose_selection, display_model, inspector_title,
    identity_signature, material_signature, row_action, row_key,
    selection_identity, slot_number, sort_disks,
)
from src.ui.main_window import MainWindow, unmanaged_external_disks
from src.core.config_manager import ConfigManager


def _app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _disk(**kw):
    row = {
        "index": 3, "model": "WDC WD80EAZZ", "serial": "BRIDGE-A",
        "pnp_id": "USB\\VID_174C&PID_2074\\A",
        "managed_id": "USB\\VID_174C&PID_2074\\A|BRIDGE-A",
        "is_removable": True, "interface": "USB",
        "status": "Healthy", "temp": "32", "attributes": [],
        "health_advice": "状态良好。",
    }
    row.update(kw)
    return row


def _window(rows=None, whitelist=None):
    _app()
    rows = list(rows or [])
    if whitelist is None:
        whitelist = [d["managed_id"] for d in rows if d.get("managed_id") and d.get("is_removable")
                     and not d.get("slot_missing")]
    with patch.object(ConfigManager, "get_managed_disk_whitelist", return_value=list(whitelist)):
        win = MainWindow(preview=True, preview_data=[])
        # Prevent the delayed preview SMART fill from racing tests.
        for child in win.findChildren(QTimer):
            child.stop()
        win._pending_ui_data = None
        win._ui_coalesce_timer.stop()
        if rows:
            win._apply_disk_data(rows)
        return win


class ListModelTests(unittest.TestCase):
    def test_restore_by_managed_id_not_first_row(self):
        a = _disk(index=3, serial="A", managed_id="ID-A", model="Disk A")
        b = _disk(index=4, serial="B", managed_id="ID-B", model="Disk B")
        previous = selection_identity(b)
        chosen = choose_selection(previous, [a, b])
        self.assertEqual(chosen["managed_id"], "ID-B")

    def test_restore_by_slot_key(self):
        missing = _disk(index=None, serial="", managed_id="", model="Old",
                        slot_missing=True, slot_key="SLOT-9", slot_id="SLOT-9",
                        status="槽位未识别")
        other = _disk(index=3)
        chosen = choose_selection({"slot_key": "SLOT-9"}, [other, missing])
        self.assertEqual(chosen["slot_key"], "SLOT-9")

    def test_missing_identity_does_not_default_to_first(self):
        a = _disk(managed_id="ID-A")
        b = _disk(index=4, serial="B", managed_id="ID-B")
        self.assertIsNone(choose_selection({"managed_id": "GONE"}, [a, b]))
        self.assertIsNone(choose_selection(None, [a, b], allow_default_first=False))
        first = choose_selection(None, [a, b], allow_default_first=True)
        self.assertEqual(first["managed_id"], "ID-A")


    def test_missing_slot_display_and_action(self):
        missing = _disk(index=None, serial="", managed_id="", model="HGST HUH",
                        slot_missing=True, slot_key="SLOT-4", slot_id="SLOT-4",
                        status="槽位未识别")
        internal = _disk(index=0, serial="SSD1", managed_id="", model="Samsung SSD",
                         is_removable=False, status="内置磁盘（不管理）")
        self.assertEqual(display_model(missing), "上次 HGST HUH")
        self.assertEqual(slot_number(missing, [missing, internal]), "4")
        self.assertEqual(slot_number(internal, [missing, internal]), "—")
        self.assertEqual(row_action(missing), "restore")
        self.assertIsNone(row_action(internal))
        self.assertEqual(inspector_title(missing, [missing]), "槽位 4 · 上次 HGST HUH")
        self.assertTrue(inspector_title(internal).startswith("内置 · "))




class IncrementalUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _app()

    def test_incremental_list_reuses_rows(self):
        a = _disk()
        b = _disk(index=4, serial="BRIDGE-B",
                  pnp_id="USB\\VID_174C&PID_2074\\B",
                  managed_id="USB\\VID_174C&PID_2074\\B|BRIDGE-B",
                  model="TOSHIBA MG08")
        win = _window([a])
        first_updates = win.disk_sidebar.structure_updates
        first_item = win.sidebar.item(0)
        win._apply_disk_data([a, b])
        self.assertEqual(win.sidebar.count(), 2)
        # First row should be reused, only an add is structural.
        self.assertIs(win.sidebar.item(0), first_item)
        self.assertEqual(win.disk_sidebar.structure_updates, first_updates + 1)
        # Removing b is also structural; a is reused.
        win._apply_disk_data([a])
        self.assertEqual(win.sidebar.count(), 1)
        self.assertIs(win.sidebar.item(0), first_item)
        win.close()

    def test_selection_restored_by_managed_id(self):
        a = _disk()
        b = _disk(index=4, serial="BRIDGE-B",
                  pnp_id="USB\\VID_174C&PID_2074\\B",
                  managed_id="USB\\VID_174C&PID_2074\\B|BRIDGE-B",
                  model="TOSHIBA MG08")
        win = _window([a, b])
        win._selection = selection_identity(b)
        win._last_signature = None
        win._apply_disk_data([a, b])
        current = win.disk_sidebar.current_disk()
        self.assertEqual(current["managed_id"], b["managed_id"])
        # If the selected disk disappears, do not jump to the first row.
        win._apply_disk_data([a])
        self.assertIsNone(win.sidebar.currentItem())
        win.close()

    def test_scroll_preserved(self):
        rows = [_disk(index=i, serial="S%d" % i,
                      pnp_id="USB\\PNP\\%d" % i,
                      managed_id="USB\\PNP\\%d|S%d" % (i, i),
                      model="Disk %d" % i) for i in range(12)]
        win = _window(rows)
        bar = win.sidebar.verticalScrollBar()
        bar.setValue(40)
        before = bar.value()
        updated = [dict(r, temp="40") for r in rows]
        win._apply_disk_data(updated)
        self.assertEqual(win.disk_sidebar.last_scroll, before)
        self.assertEqual(bar.value(), before)
        win.close()

    def test_noop_update_does_not_rebuild(self):
        a = _disk()
        win = _window([a])
        applies = win.disk_sidebar.apply_calls
        structural = win.disk_sidebar.structure_updates
        full = win.overview.full_renders
        win._apply_disk_data([dict(a)])
        self.assertEqual(win.disk_sidebar.apply_calls, applies)
        self.assertEqual(win.disk_sidebar.structure_updates, structural)
        self.assertEqual(win.overview.full_renders, full)
        win.close()

    def test_same_identity_patches_detail_not_full_rerender(self):
        a = _disk()
        win = _window([a])
        full = win.overview.full_renders
        patches = win.overview.patch_renders
        win._apply_disk_data([dict(a, temp="45", status="Healthy")])
        self.assertGreaterEqual(win.overview.patch_renders, patches + 1)
        self.assertEqual(win.overview.full_renders, full)
        win.close()

    def test_list_refresh_vs_health_recheck(self):
        win = _window([_disk()])
        self.assertEqual(win.refresh_btn.text(), "刷新列表")
        self.assertEqual(win.health_btn.text(), "重新检测健康")
        self.assertIn("不读取 SMART", win.refresh_btn.toolTip())
        self.assertIn("SMART", win.health_btn.toolTip())
        called = {"list": 0, "health": 0}
        win.monitor_service.rescan_devices = lambda reason="": called.__setitem__("list", called["list"] + 1) or {"ok": True}
        win.monitor_service.check_all_smart = lambda force=False: called.__setitem__("health", called["health"] + 1) or {"ok": True}
        # Run workers inline.
        with patch("src.ui.main_window.threading.Thread") as th:
            th.side_effect = lambda target=None, daemon=None: SimpleNamespace(start=target)
            win.on_list_refresh_clicked()
            win.on_health_recheck_clicked()
        self.assertEqual(called["list"], 1)
        self.assertEqual(called["health"], 1)
        win.close()

    def test_busy_skip_uses_status_not_dialog(self):
        win = _window([_disk()])
        boxes = []
        original = QMessageBox.information
        def boom(*a, **k):
            boxes.append(True)
            return original(*a, **k) if False else QMessageBox.Ok
        with patch.object(QMessageBox, "information", side_effect=boom), \
             patch.object(QMessageBox, "warning", side_effect=boom):
            win._on_health_done({"ok": True, "outcome": {"busy": True, "skipped": "lock_timeout"}})
            self.assertIn("未执行", win.status_label.text())
            win._on_list_refresh_done({"ok": True, "outcome": {"skipped": "removal_pending"}})
            self.assertIn("跳过", win.status_label.text())
        self.assertEqual(boxes, [])
        win.close()

    def test_service_warning_not_overwritten_by_status(self):
        win = _window([_disk()])
        win._shutdown_svc_available = False
        win._apply_shutdown_service_warning()
        self.assertFalse(win.service_banner.isHidden())
        banner = win.service_banner.text()
        self.assertTrue(banner)
        win.set_status("已刷新硬盘列表（未读取 SMART）。")
        self.assertEqual(win.service_banner.text(), banner)
        self.assertFalse(win.service_banner.isHidden())
        self.assertIn("已刷新", win.status_label.text())
        self.assertNotEqual(win.status_label.text(), banner)
        win.close()

    def test_startup_inventory_before_smart(self):
        managed = _disk(status="Healthy", attributes=[{"id": "05", "name": "Reallocated", "raw": "0"}])
        _app()
        with patch.object(ConfigManager, "get_managed_disk_whitelist",
                          return_value=[managed["managed_id"]]):
            win = MainWindow(preview=True, preview_data=[dict(managed, managed=True)])
            # Stop delayed fill so we can inspect the first push only.
            for child in win.findChildren(QTimer):
                child.stop()
            win._ui_coalesce_timer.stop()
            win.monitor_service.rescan_devices("startup-inventory")
            # Flush coalesce immediately.
            win._flush_pending_ui()
            row = win.disk_sidebar.current_disk() or (win.disk_data[0] if win.disk_data else {})
            self.assertTrue(win.disk_data)
            self.assertFalse(row.get("attributes"))
            self.assertIn(row.get("status"), ("待检测", "正在读取健康信息…"))
            # Then SMART fill arrives.
            win.monitor_service.check_all_smart(force=True)
            win._flush_pending_ui()
            filled = next(d for d in win.disk_data if d.get("managed_id") == managed["managed_id"])
            self.assertEqual(filled.get("status"), "Healthy")
            self.assertTrue(filled.get("attributes"))
            win.close()

    def test_no_stormforge_logo_or_annotation_block(self):
        win = _window([_disk()])
        self.assertIn("疾风知硬盘柜管理程序", win.windowTitle())
        self.assertNotIn("Stormforge", win.windowTitle())
        self.assertNotIn("StormForge", win.windowTitle())
        self.assertTrue(win.logo_label is None)
        for label in win.findChildren(QLabel):
            text = label.text() or ""
            self.assertNotIn("Stormforge", text)
            self.assertNotIn("StormForge", text)
            self.assertNotIn("说明（仅示意图）", text)
        win.close()

    def test_table_columns(self):
        win = _window([_disk()])
        table = win.slot_table.table
        headers = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
        self.assertEqual(tuple(headers), TABLE_COLUMNS)
        self.assertEqual(headers, ["槽位", "型号", "管理", "状态", "温度", "操作"])
        win.close()

    def test_restore_slot_button_is_in_row(self):
        missing = _disk(index=None, serial="", managed_id="", model="HGST HUH",
                        slot_missing=True, slot_key="SLOT-4", slot_id="SLOT-4",
                        status="槽位未识别", temp="N/A")
        win = _window([missing])
        buttons = [b for b in win.slot_table.findChildren(QPushButton) if b.text() == "恢复槽位"]
        self.assertEqual(len(buttons), 1)
        self.assertTrue(buttons[0].isVisibleTo(win.slot_table) or buttons[0].isVisible())
        self.assertEqual(win.slot_table.item(0).text(), "4")
        self.assertEqual(win.slot_table.table.item(0, 1).text(), "上次 HGST HUH")
        # Inspector must not be the only place for this action.
        inspector_restore = [b for b in win.inspector.findChildren(QPushButton) if b.text() == "恢复槽位"]
        self.assertEqual(inspector_restore, [])
        win.close()

    def test_inspector_shows_only_selected_disk(self):
        a = _disk(model="WDC WD80EAZZ", slot_id="SLOT-1", slot_key="SLOT-1")
        b = _disk(index=4, serial="BRIDGE-B",
                  pnp_id="USB\\VID_174C&PID_2074\\B",
                  managed_id="USB\\VID_174C&PID_2074\\B|BRIDGE-B",
                  model="TOSHIBA MG08ACA16TE", slot_id="SLOT-2", slot_key="SLOT-2")
        win = _window([a, b])
        win._selection = selection_identity(a)
        win._last_signature = None
        win._apply_disk_data([a, b])
        title = win.inspector.title_label.text()
        self.assertIn("WDC WD80EAZZ", title)
        self.assertNotIn("TOSHIBA", title)
        win.sidebar.setCurrentItem(win.sidebar.item(1))
        title = win.inspector.title_label.text()
        self.assertIn("TOSHIBA MG08ACA16TE", title)
        self.assertNotIn("WDC WD80EAZZ", title)
        self.assertIn("槽位", title)
        win.close()

    def test_settings_opened_from_corner_button(self):
        win = _window([_disk()])
        self.assertEqual(win.settings_btn.text(), "设置")
        self.assertIsInstance(win.settings_dialog, QDialog)
        self.assertFalse(win.settings_dialog.isVisible())
        opened = []
        with patch.object(win.settings_dialog, "exec", side_effect=lambda: opened.append(True) or 0):
            win.settings_btn.click()
        self.assertEqual(opened, [True])
        self.assertEqual(win.reactivate_btn.text(), "重新识别全部槽位")
        # Settings is a dialog, not a permanent tab of help text.
        self.assertIsNone(win.tabs)
        win.close()

    def test_list_refresh_does_not_force_smart(self):
        win = _window([_disk()])
        called = {"list": 0, "health": 0, "force": []}
        def rescan(reason=""):
            called["list"] += 1
            return {"ok": True}
        def smart(force=False, target_disks=None):
            called["health"] += 1
            called["force"].append(force)
            return {"ok": True}
        win.monitor_service.rescan_devices = rescan
        win.monitor_service.check_all_smart = smart
        with patch("src.ui.main_window.threading.Thread") as th:
            th.side_effect = lambda target=None, daemon=None: type("T", (), {"start": staticmethod(target)})()
            win.on_list_refresh_clicked()
        self.assertEqual(called["list"], 1)
        self.assertEqual(called["health"], 0)
        self.assertIn("不读取 SMART", win.refresh_btn.toolTip())
        win.close()




if __name__ == "__main__":
    unittest.main(verbosity=2)
