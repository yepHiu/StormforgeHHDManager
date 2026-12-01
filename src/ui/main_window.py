from PySide6.QtWidgets import (
    QMainWindow, QLabel, QVBoxLayout, QHBoxLayout, QWidget,
    QMessageBox, QSystemTrayIcon, QMenu, QApplication, QStyle,
    QTableWidget, QTableWidgetItem, QHeaderView, QListWidget,
    QListWidgetItem, QFrame, QScrollArea, QPushButton, QSlider,
    QDialog, QTextEdit, QFileDialog, QCheckBox, QInputDialog,
    QTabWidget, QGridLayout, QProgressBar,
)
from PySide6.QtGui import QIcon, QAction, QColor, QFont, QPalette, QPixmap, QKeySequence, QShortcut
from PySide6.QtCore import Qt, Slot, Signal, QSize, QThread, QTimer
import logging
import os
import sys
import time
import zipfile
import shutil
import subprocess
import requests
import webbrowser
import ctypes
import threading
from ctypes import wintypes
from datetime import datetime

from src.hal.win32_api import Win32API, SafeRemovalPatcher, WM_DEVICECHANGE
from src.hal.removal_notifications import BCAST_QUERY_DENY
from src.core.native_eject import native_devicechange_reply
from src.core.user_notices import (
    TRAY_SAFE_REMOVE_HINT,
    shutdown_service_warning,
    smart_interval_warning,
)
from src.core.monitor_service import MonitorService
from src.core.device_manager import DeviceManager
from src.core.config_manager import ConfigManager
from src.core.shutdown_guard import ShutdownGuard
from src.utils.paths import get_resource_path, get_base_path
from src.utils.log_reporter import LogReporter, load_report_server_config
from src.utils.atomic_json import atomic_write_json
from src.ui.dialogs import (
    UpdateCheckThread, ListHandler, LogDialog, SlotHistoryDialog, ReportDialog,
)
from src.ui.list_model import (
    choose_selection, identity_signature, material_signature, selection_identity,
    sort_disks, detail_identity, row_key,
)
from src.ui.slot_table import SlotTable
from src.ui.inspector import InspectorPane
from src.ui.settings import SettingsDialog
from src.ui import theme

logging.debug("UI 模块加载完成")

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


def unmanaged_external_disks(data, whitelist):
    """挑出"外置、有 managed_id、但不在白名单里"的盘。"""
    from src.core.disk_whitelist import is_external_disk
    whitelist = set(whitelist or ())
    result = []
    for disk in data or []:
        if not disk.get("is_removable") or disk.get("slot_missing"):
            continue
        managed_id = disk.get("managed_id") or ""
        if not managed_id or managed_id in whitelist:
            continue
        if is_external_disk(disk):
            result.append(disk)
    return result


class MainWindow(QMainWindow):
    update_data_signal = Signal(list)
    _refresh_done_signal = Signal(dict)
    _list_refresh_done_signal = Signal(dict)
    _health_progress_signal = Signal(dict)
    _wake_done_signal = Signal(dict)
    _reactivate_done_signal = Signal(dict)
    _eject_done_signal = Signal(dict)
    _spindown_done_signal = Signal(dict)
    _eject_progress_signal = Signal(str)

    DEVICE_CHANGE_TRIGGERS = (0x8000, 0x8004, 0x0007)
    DEVICE_CHANGE_DEBOUNCE_MS = 1500
    UI_COALESCE_MS = 80

    HINT_NORMAL_TEXT = "勾选硬盘前的“纳入管理”，程序才会读取状态或执行休眠、弹出。"
    HINT_NORMAL_STYLE = ""
    HINT_WARN_STYLE = ""

    def __init__(self, silent_mode=False, preview=False, preview_data=None):
        logging.debug("正在初始化 MainWindow...")
        super().__init__()
        self._silent_mode = silent_mode
        self._preview = bool(preview)
        self._preview_data = preview_data
        self.version = "1.3.99"
        self._unmanaged_hint_key = ()
        self._hidden_slot_rows = []
        self.disk_data = []
        self._last_signature = None
        self._pending_ui_data = None
        self._selection = None
        self._startup_painted = False
        self.setWindowTitle(f"疾风知硬盘柜管理程序 v{self.version}")
        self.resize(theme.dpi_scale(1220, self), theme.dpi_scale(800, self))
        self.setMinimumSize(theme.dpi_scale(1040, self), theme.dpi_scale(680, self))
        theme.apply_theme(self)

        if not self._preview:
            try:
                ctypes.windll.kernel32.SetProcessShutdownParameters(0x280, 0)
                logging.debug("进程关机优先级已设置为 0x280")
            except Exception as e:
                logging.debug("设置关机优先级失败: %s", e)

        self.config_manager = ConfigManager()
        self.device_manager = DeviceManager()

        icon_path = get_resource_path(os.path.join("assets", "icon.png"))
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        if not self._preview:
            try:
                Win32API.set_dark_mode(int(self.winId()))
            except Exception as e:
                logging.debug("启用深色标题栏失败: %s", e)

        self.update_data_signal.connect(self.handle_data_update)
        self._refresh_done_signal.connect(self._on_health_done)
        self._list_refresh_done_signal.connect(self._on_list_refresh_done)
        self._health_progress_signal.connect(self._on_health_progress)
        self._wake_done_signal.connect(self._on_wake_complete)
        self._reactivate_done_signal.connect(self._on_reactivate_done)
        self._eject_done_signal.connect(self._on_eject_complete)
        self._spindown_done_signal.connect(self._on_spin_down_complete)
        self._eject_progress_signal.connect(self._on_eject_progress)
        self._eject_active = None
        self._hardware_refresh_active = False
        self._health_active = False

        self._pending_device_change = 0
        self._device_change_timer = QTimer(self)
        self._device_change_timer.setSingleShot(True)
        self._device_change_timer.setInterval(self.DEVICE_CHANGE_DEBOUNCE_MS)
        self._device_change_timer.timeout.connect(self._on_device_change_settled)

        self._ui_coalesce_timer = QTimer(self)
        self._ui_coalesce_timer.setSingleShot(True)
        self._ui_coalesce_timer.setInterval(self.UI_COALESCE_MS)
        self._ui_coalesce_timer.timeout.connect(self._flush_pending_ui)

        self._build_layout()
        self._install_shortcuts()
        self.setup_tray()
        self.current_disk_serial = None
        self.current_disk_index = None
        self.current_disk_model = None
        self.current_disk_managed = False

        if self._preview:
            self._init_preview_runtime()
        else:
            self._init_production_runtime()

        logging.debug("MainWindow 初始化完成")

    def _build_layout(self):
        central = QWidget()
        central.setObjectName("CentralWidget")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        self.service_banner = QLabel("")
        self.service_banner.setObjectName("Banner")
        self.service_banner.setWordWrap(True)
        self.service_banner.setVisible(False)
        self.service_warning_label = self.service_banner
        root.addWidget(self.service_banner)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.refresh_btn = QPushButton("刷新列表")
        self.refresh_btn.setToolTip("重新枚举已连接的硬盘（不读取 SMART，不唤醒休眠盘）。")
        self.health_btn = QPushButton("重新检测健康")
        self.health_btn.setToolTip("读取已管理硬盘的 SMART 健康数据。可能唤醒已休眠的盘。")
        self.cancel_health_btn = QPushButton("取消剩余检测")
        self.cancel_health_btn.setEnabled(False)
        self.cancel_health_btn.setVisible(False)
        self.shortcut_hint = QLabel("F5 刷新列表 · Ctrl+Shift+R 重检健康")
        self.shortcut_hint.setObjectName("ToolbarHint")
        toolbar.addWidget(self.refresh_btn)
        toolbar.addWidget(self.health_btn)
        toolbar.addWidget(self.cancel_health_btn)
        toolbar.addWidget(self.shortcut_hint)
        toolbar.addStretch()
        self.unmanaged_hint = QLabel("")
        self.unmanaged_hint.setObjectName("UnmanagedHint")
        self.unmanaged_hint.setVisible(False)
        self.settings_btn = QPushButton("设置")
        self.settings_btn.setObjectName("SettingsButton")
        toolbar.addWidget(self.unmanaged_hint)
        toolbar.addWidget(self.settings_btn)
        root.addLayout(toolbar)

        self.status_label = QLabel("正在发现已连接的硬盘…")
        self.status_label.setObjectName("StatusLine")
        root.addWidget(self.status_label)

        self.health_progress = QProgressBar()
        self.health_progress.setVisible(False)
        self.health_progress.setTextVisible(True)
        root.addWidget(self.health_progress)

        self.disk_sidebar = SlotTable()
        self.sidebar = self.disk_sidebar
        self.sidebar_container = self.disk_sidebar
        self.slot_table = self.disk_sidebar
        self._whitelist_checkboxes = {}
        self.logo_label = None
        self.disk_list_title = None
        self.disk_list_hint = self.unmanaged_hint
        self.disk_sidebar.row_selected.connect(self._on_sidebar_disk)
        self.disk_sidebar.restore_slot.connect(self._reactivate_slot_from_row)
        self.disk_sidebar.eject_row.connect(self._eject_from_row)
        self.disk_sidebar.open_history.connect(self._open_slot_history)
        root.addWidget(self.disk_sidebar, 1)

        self.inspector = InspectorPane()
        self.overview = self.inspector
        self.inspector.sleep_clicked.connect(self.on_spin_down_clicked)
        self.inspector.eject_clicked.connect(self.on_eject_clicked)
        self.inspector.manage_toggled.connect(self._on_inspector_manage)
        self.inspector.open_history.connect(self._open_slot_history)
        root.addWidget(self.inspector, 0)

        self.settings_dialog = SettingsDialog(self)
        self.settings_pane = self.settings_dialog.pane
        sp = self.settings_pane
        self.reactivate_btn = sp.reactivate_btn
        self.interval_container = sp.interval_container
        self.interval_label = sp.interval_label
        self.interval_slider = sp.interval_slider
        self.sleep_timer_container = sp.sleep_timer_container
        self.sleep_timer_label = sp.sleep_timer_label
        self.sleep_timer_slider = sp.sleep_timer_slider
        self.autostart_checkbox = sp.autostart_checkbox
        self.shutdown_eject_checkbox = sp.shutdown_eject_checkbox
        self.spindown_patch_checkbox = sp.spindown_patch_checkbox
        self.windows_sleep_hint = sp.windows_sleep_hint
        self.tray_eject_hint = sp.tray_eject_hint
        self.check_update_btn = sp.check_update_btn
        self.export_logs_btn = sp.export_logs_btn
        self.refresh_warning = sp.refresh_warning
        self._settings_service_warning = sp.service_warning_label

        self.title_label = self.inspector.title_label
        self.spin_down_button = self.inspector.spin_down_button
        self.eject_button = self.inspector.eject_button
        self.summary_table = self.inspector.summary_table
        self.summary_label = self.inspector.summary_label
        self.advice_card = self.inspector.advice_card
        self.advice_title = self.inspector.advice_title
        self.advice_text = self.inspector.advice_text
        self.smart_title = self.inspector.smart_title
        self.table = self.inspector.table
        self.tabs = None

        self.refresh_btn.clicked.connect(self.on_list_refresh_clicked)
        self.health_btn.clicked.connect(self.on_health_recheck_clicked)
        self.cancel_health_btn.clicked.connect(self.on_cancel_health)
        self.settings_btn.clicked.connect(self._open_settings)
        self.reactivate_btn.clicked.connect(lambda *_: self.on_reactivate_clicked())
        sp.interval_changed.connect(self.on_interval_changed)
        sp.interval_committed.connect(self.on_interval_set)
        sp.sleep_changed.connect(self.on_sleep_timer_changed)
        sp.sleep_committed.connect(self.on_sleep_timer_set)
        sp.autostart_changed.connect(self.on_autostart_changed)
        sp.shutdown_eject_changed.connect(self.on_shutdown_eject_changed)
        sp.spindown_patch_changed.connect(self.on_spindown_patch_changed)
        sp.check_update.connect(self.on_check_update_clicked)
        sp.export_logs.connect(self.export_logs)

        for box in (self.autostart_checkbox, self.shutdown_eject_checkbox, self.spindown_patch_checkbox):
            box.blockSignals(True)
        try:
            self.autostart_checkbox.setChecked(self.config_manager.is_autostart_enabled())
        except Exception:
            pass
        try:
            self.shutdown_eject_checkbox.setChecked(self.config_manager.get_shutdown_eject())
            self.spindown_patch_checkbox.setChecked(self.config_manager.get_safe_remove_spindown())
        except Exception:
            pass
        for box in (self.autostart_checkbox, self.shutdown_eject_checkbox, self.spindown_patch_checkbox):
            box.blockSignals(False)

    def _open_settings(self):
        self._apply_shutdown_service_warning()
        self.settings_dialog.exec()

    def set_health_busy(self, busy, text="", done=0, total=0):
        self.health_btn.setEnabled(not busy)
        self.cancel_health_btn.setVisible(busy)
        self.cancel_health_btn.setEnabled(busy)
        self.health_progress.setVisible(busy and total > 0)
        if total > 0:
            self.health_progress.setMaximum(total)
            self.health_progress.setValue(done)
        if text:
            self.set_status(text)
        if busy:
            self.health_btn.setText("正在检测健康…")
        else:
            self.health_btn.setText("重新检测健康")

    def _eject_from_row(self, item, disk):
        if item is not None:
            self.sidebar.setCurrentItem(item)
        if disk:
            self._render_details(disk, force_full=False)
        self.on_eject_clicked()

    def _on_inspector_manage(self, disk, managed_id, checked):
        item = self.disk_sidebar._items.get(row_key(disk)) if disk else None
        if item is None:
            item = self.sidebar.currentItem()
        self._on_whitelist_changed(item, managed_id, checked)

    def _install_shortcuts(self):
        QShortcut(QKeySequence("F5"), self, self.on_list_refresh_clicked)
        QShortcut(QKeySequence("Ctrl+R"), self, self.on_list_refresh_clicked)
        QShortcut(QKeySequence("Ctrl+Shift+R"), self, self.on_health_recheck_clicked)
        QShortcut(QKeySequence("Ctrl+E"), self, self.on_eject_clicked)
        QShortcut(QKeySequence("Ctrl+Tab"), self, self._open_settings)
        QShortcut(QKeySequence("Ctrl+PgDown"), self, self._open_settings)
        QShortcut(QKeySequence("Ctrl+M"), self, self._toggle_whitelist_shortcut)
        self.disk_sidebar.table.setFocusPolicy(Qt.StrongFocus)
        self.refresh_btn.setFocusPolicy(Qt.StrongFocus)
        self.health_btn.setFocusPolicy(Qt.StrongFocus)
        self.eject_button.setFocusPolicy(Qt.StrongFocus)
        self.setTabOrder(self.disk_sidebar.table, self.refresh_btn)
        self.setTabOrder(self.refresh_btn, self.health_btn)
        self.setTabOrder(self.health_btn, self.eject_button)
        self.setTabOrder(self.eject_button, self.settings_btn)

    def _toggle_tabs(self):
        self._open_settings()

    def _toggle_whitelist_shortcut(self):
        box = self.inspector.manage_checkbox
        if box.isVisible() and box.isEnabled():
            box.toggle()

    def _init_production_runtime(self):
        try:
            from src.core.shutdown_service import bring_all_external_disks_online
            if not self.config_manager.config.get("eject_quarantine"):
                bring_all_external_disks_online()
            else:
                logging.warning("存在未完成弹出隔离记录，跳过自动恢复在线")
        except Exception as e:
            logging.warning("开机恢复外置盘失败: %s", e)

        self.monitor_service = MonitorService(
            callback_notify=self.show_notification,
            callback_update_ui=self.emit_update_signal,
        )
        self.monitor_service.callback_smart_progress = (
            lambda info: self._health_progress_signal.emit(dict(info))
        )
        self.monitor_service.start()

        self.spindown_patcher = SafeRemovalPatcher()
        self.spindown_patcher.enabled = bool(self.config_manager.get_safe_remove_spindown())
        self.spindown_patcher.monitor_service = self.monitor_service
        self.spindown_patcher.on_native_request = self._on_native_eject
        self._register_spindown_patcher()

        self.shutdown_guard = ShutdownGuard(
            config_manager=self.config_manager,
            monitor_service=self.monitor_service,
        )
        try:
            if not self.config_manager.is_autostart_enabled():
                if self.config_manager.set_autostart(True):
                    logging.debug("已自动注册开机自启动")
            self.config_manager.set_shutdown_eject(True)
            self.config_manager.set_safe_remove_spindown(True)
        except Exception as e:
            logging.warning("常驻保护配置失败: %s", e)

        try:
            from src.core.shutdown_service import ensure_service_installed_and_running
            self._shutdown_svc_available = bool(
                ensure_service_installed_and_running(sys.executable)
            )
            if self._shutdown_svc_available:
                logging.debug("关机停转服务已就绪（PRESHUTDOWN，临时离线后 SLEEP）")
            else:
                logging.warning("关机停转服务不可用，关机时将使用 GUI 兜底路径")
        except Exception as e:
            self._shutdown_svc_available = False
            logging.warning("注册关机停转服务失败，关机时将使用 GUI 兜底路径: %s", e)
        self._apply_shutdown_service_warning()
        self._write_shutdown_disks_snapshot()
        self._svc_snapshot_timer = QTimer(self)
        self._svc_snapshot_timer.setInterval(60000)
        self._svc_snapshot_timer.timeout.connect(self._write_shutdown_disks_snapshot)
        self._svc_snapshot_timer.start()
        self.set_status("监控服务运行中，正在列举已连接的硬盘…")

    def _init_preview_runtime(self):
        from types import SimpleNamespace

        class PreviewMonitor:
            def __init__(self, window, rows):
                self.window = window
                self.cached_disks = []
                self.sleeping_disks = set()
                self.eject_quarantine = set()
                self.removal_pending = threading.Event()
                self.shutdown_mode = False
                self.running = True
                self.scan_lock = threading.RLock()
                self._rows = list(rows or [])
                self.config_manager = window.config_manager

            def start(self):
                return None

            def stop(self):
                self.running = False

            def get_slot_view(self, present_rows=None):
                present_keys = {
                    (r.get("slot_key") or r.get("slot_id") or "")
                    for r in (present_rows or []) if r.get("slot_missing")
                }
                placeholders, hidden = [], []
                for row in self._rows:
                    if row.get("_hidden"):
                        hidden.append(row)
                        continue
                    if row.get("slot_missing"):
                        key = row.get("slot_key") or row.get("slot_id") or ""
                        if key not in present_keys:
                            placeholders.append(row)
                return {"rows": placeholders, "hidden": hidden}

            def rescan_devices(self, reason="preview"):
                if self.window:
                    # Inventory only: keep loading status for managed disks without SMART.
                    self.window.emit_update_signal(self._inventory_rows())
                return {"ok": True, "total": len(self._rows), "skipped": None}

            def _inventory_rows(self):
                out = []
                for row in self._rows:
                    if row.get("slot_missing") or row.get("_hidden") or row.get("slot_summary"):
                        continue
                    item = dict(row)
                    if item.get("managed") and item.get("status") not in ("Sleeping",):
                        item["status"] = "待检测"
                        item["attributes"] = []
                        item["temp"] = "N/A"
                    out.append(item)
                return out

            def check_all_smart(self, force=False, target_disks=None):
                if getattr(self, "_busy", False):
                    return {"busy": True, "skipped": "lock_timeout"}
                rows = [dict(r) for r in self._rows if not r.get("_hidden")]
                if self.window:
                    self.window.emit_update_signal(rows)
                return {"ok": True, "skipped": None}

            def request_cancel_smart(self):
                return None

        rows = list(self._preview_data or [])
        self.monitor_service = PreviewMonitor(self, rows)
        self.shutdown_guard = SimpleNamespace(process_smart_data=lambda *_: None)
        self.spindown_patcher = SimpleNamespace(
            enabled=False, finish_managed=lambda *_: None, native_ready=lambda *_: True)
        self._shutdown_svc_available = False
        self._apply_shutdown_service_warning()
        # Startup: inventory first (loading health), then fill SMART asynchronously.
        QTimer.singleShot(0, lambda: self.monitor_service.rescan_devices("startup-inventory"))
        QTimer.singleShot(400, lambda: self.monitor_service.check_all_smart(force=True))
        self.set_status("预览模式：示例库存，未连接真实硬盘。")

    # ----- status / banner (item 11) -----
    def set_status(self, text):
        """Transient status only — never writes the service-warning banner."""
        if hasattr(self, "status_label") and self.status_label is not None:
            self.status_label.setText(text or "")

    def _apply_shutdown_service_warning(self):
        message = shutdown_service_warning(bool(getattr(self, "_shutdown_svc_available", False)))
        for label in (getattr(self, "service_banner", None),
                      getattr(self, "_settings_service_warning", None)):
            if label is None:
                continue
            if message:
                label.setText(message)
                label.setVisible(True)
            else:
                label.setText("")
                label.setVisible(False)
        if message and not hasattr(self, "service_banner"):
            logging.warning(message)

    def _write_shutdown_disks_snapshot(self):
        try:
            from src.core.disk_whitelist import disk_id
            cached = self._cached_disks_snapshot()
            sleeping = []
            if hasattr(self, "monitor_service") and self.monitor_service:
                sleeping = sorted(getattr(self.monitor_service, "sleeping_disks", set()) or set())
            allowed = self.config_manager.get_managed_disk_whitelist()
            data = {
                "written_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "sleeping": sleeping,
                "managed_disk_whitelist": sorted(allowed),
                "disks": [
                    {
                        "index": getattr(d, "index", None),
                        "model": getattr(d, "model", None) or "",
                        "serial_number": getattr(d, "serial_number", None) or "",
                        "managed_id": disk_id(d),
                        "is_removable": bool(getattr(d, "is_removable", False)),
                        "pnp_id": getattr(d, "pnp_id", "") or "",
                    }
                    for d in cached
                ],
            }
            path = os.path.join(get_base_path(), "shutdown_disks.json")
            atomic_write_json(path, data, indent=None)
        except Exception as e:
            logging.warning("写关机服务共享磁盘清单失败: %s", e)

    def emit_update_signal(self, data):
        self.update_data_signal.emit(data)

    def _update_unmanaged_hint(self, data):
        if not hasattr(self, "disk_sidebar"):
            return
        try:
            unmanaged = unmanaged_external_disks(
                [row for row in data if not row.get("slot_missing")],
                self.config_manager.get_managed_disk_whitelist())
        except Exception as exc:
            logging.debug("统计未纳入管理的外置盘失败: %s", exc)
            return
        if not unmanaged:
            self.unmanaged_hint.setText("")
            self.unmanaged_hint.setVisible(False)
            self.unmanaged_hint.setToolTip(self.HINT_NORMAL_TEXT)
            self._unmanaged_hint_key = ()
            return
        names = "、".join((d.get("model") or "未知型号")[:20] for d in unmanaged[:3])
        suffix = " 等 %d 块" % len(unmanaged) if len(unmanaged) > 3 else ""
        self.unmanaged_hint.setText("%d 块外置盘未纳入管理" % len(unmanaged))
        self.unmanaged_hint.setVisible(True)
        self.unmanaged_hint.setToolTip(
            "有 %d 块外置硬盘未纳入管理（%s%s）："
            "关机时不会为它们停转，也不读取健康状态。在检查区勾选“纳入管理”后生效。"
            % (len(unmanaged), names, suffix)
        )
        key = tuple(sorted(d.get("managed_id") or "" for d in unmanaged))
        if self._unmanaged_hint_key != key:
            self._unmanaged_hint_key = key
            try:
                self.show_notification(
                    "硬盘柜管理提示",
                    "检测到 %d 块外置硬盘未纳入管理，关机时不会被停转。\n"
                    "如需在关机时停转它们，请选中该盘并在检查区勾选“纳入管理”。" % len(unmanaged),
                )
            except Exception as exc:
                logging.debug("未纳入管理提示发送失败: %s", exc)

    @Slot(list)
    def handle_data_update(self, data):
        logging.debug("UI 收到数据更新: %s 条记录", len(data or []))
        self._pending_ui_data = list(data or [])
        if not self._ui_coalesce_timer.isActive():
            self._ui_coalesce_timer.start()

    def _flush_pending_ui(self):
        data = self._pending_ui_data
        self._pending_ui_data = None
        if data is None:
            return
        self._apply_disk_data(data)

    def _apply_disk_data(self, data):
        try:
            if hasattr(self, "shutdown_guard"):
                self.shutdown_guard.process_smart_data(data)
        except Exception as e:
            logging.debug("关机安全性核对失败: %s", e)
        try:
            self._write_shutdown_disks_snapshot()
        except Exception as e:
            logging.debug("刷新关机服务共享清单失败: %s", e)

        try:
            slot_view = self.monitor_service.get_slot_view(data)
            placeholders = slot_view.get("rows") or []
            self._hidden_slot_rows = slot_view.get("hidden") or []
            if placeholders:
                data = list(data) + placeholders
                logging.debug("界面补充 %d 个可恢复槽位: %s", len(placeholders),
                              [p.get("slot_key") for p in placeholders])
            if self._hidden_slot_rows:
                data = list(data) + [{
                    "slot_summary": True, "hidden_count": len(self._hidden_slot_rows),
                    "index": None, "sort_index": 9500, "is_removable": False,
                    "managed_id": "", "pnp_id": "", "serial": "",
                    "model": "", "status": "",
                }]
        except Exception as exc:
            logging.debug("补充槽位行失败: %s", exc)

        data = sort_disks(data)
        signature = material_signature(data)
        if signature == self._last_signature:
            logging.debug("UI 数据无实质变化，跳过刷新")
            return
        self._last_signature = signature
        self.disk_data = data
        self._update_unmanaged_hint(data)

        previous = self._selection
        allow_first = not self._startup_painted
        chosen = self.disk_sidebar.apply_rows(
            data,
            previous=previous,
            allow_default_first=allow_first,
            whitelist=self.config_manager.get_managed_disk_whitelist(),
        )
        self._startup_painted = True
        self._selection = selection_identity(chosen) if chosen else None
        self._render_details(chosen, force_full=False)
        self._refresh_tray_menu()

    def _on_sidebar_disk(self, disk):
        self._selection = selection_identity(disk) if disk else None
        self._render_details(disk, force_full=False)

    def on_disk_selected(self, item):
        disk = None
        if item is not None and hasattr(item, "data"):
            disk = item.data(Qt.UserRole) or {}
        elif isinstance(item, dict):
            disk = item
        self._render_details(disk, force_full=True)

    def _render_details(self, disk, *, force_full=False):
        from src.core.disk_whitelist import is_external_disk
        if not disk:
            self.title_label.setText("选择一块硬盘")
            self.spin_down_button.setEnabled(False)
            self.eject_button.setEnabled(False)
            self.current_disk_managed = False
            self.inspector.clear()
            return
        if disk.get("slot_summary"):
            self.title_label.setText("历史槽位 · %s 个" % disk.get("hidden_count", 0))
            self.set_status("点击列表中的「查看」打开历史槽位，可恢复或清除记录")
            self.spin_down_button.setEnabled(False)
            self.eject_button.setEnabled(False)
            self.current_disk_managed = False
            self.inspector.show_disk(disk, rows=self.disk_data, whitelist=self.config_manager.get_managed_disk_whitelist(), force_full=force_full)
            return

        is_managed = (is_external_disk(disk) and
                      disk.get("managed_id") in self.config_manager.get_managed_disk_whitelist())
        if disk.get("slot_missing"):
            self.title_label.setText("槽位（未识别） · 上次 %s" % (disk.get("model") or "未知硬盘"))
            self.spin_down_button.setText("深度休眠")
            self.spin_down_button.setEnabled(False)
            self.eject_button.setEnabled(False)
            self.eject_button.setToolTip("该槽位当前未识别到硬盘")
            self.current_disk_index = None
            self.current_disk_serial = disk.get("serial") or ""
            self.current_disk_model = disk.get("model") or ""
            self.current_disk_managed = is_managed
            self.interval_slider.setEnabled(False)
            self.sleep_timer_slider.setEnabled(False)
            self.inspector.show_disk(disk, rows=self.disk_data, whitelist=self.config_manager.get_managed_disk_whitelist(), force_full=force_full)
            return

        self.title_label.setText(disk.get("model", "未知型号"))
        status = disk.get("status", "")
        if status == "Sleeping":
            self.spin_down_button.setText("唤醒并解除黑名单")
            self.spin_down_button.setEnabled(is_managed)
        else:
            self.spin_down_button.setText("深度休眠")
            self.spin_down_button.setEnabled(is_managed)
        if is_external_disk(disk) and is_managed:
            self.eject_button.setEnabled(True)
            self.eject_button.setToolTip("安全弹出并停止该外置硬盘（休眠中的硬盘也可直接弹出）")
        else:
            self.eject_button.setEnabled(False)
            self.eject_button.setToolTip(
                "请先将硬盘加入管理白名单" if not is_managed else "内置硬盘不支持安全弹出")
        self.current_disk_index = disk.get("index")
        self.current_disk_serial = disk.get("serial")
        self.current_disk_model = disk.get("model")
        self.current_disk_managed = is_managed
        self.interval_slider.setEnabled(is_managed)
        self.sleep_timer_slider.setEnabled(is_managed)

        same = (detail_identity(disk) == getattr(self.overview, "_identity", "")) and not force_full
        if not same:
            interval_sec = self.config_manager.get_disk_interval(self.current_disk_serial)
            mins = max(5, interval_sec // 60)
            self.interval_slider.blockSignals(True)
            self.interval_slider.setValue(mins)
            self.interval_slider.blockSignals(False)
            self.on_interval_changed(mins)
            sleep_mins = self.config_manager.get_sleep_timer(self.current_disk_serial)
            self.sleep_timer_slider.blockSignals(True)
            self.sleep_timer_slider.setValue(sleep_mins)
            self.sleep_timer_slider.blockSignals(False)
            self.on_sleep_timer_changed(sleep_mins)
            if status not in ("Healthy", "待检测", "正在读取健康信息…", "Sleeping") and mins > 60:
                self.interval_label.setText(self.interval_label.text() + " (建议调高频率)")
        self.inspector.show_disk(disk, rows=self.disk_data, whitelist=self.config_manager.get_managed_disk_whitelist(), force_full=force_full)

    # ----- list refresh vs health recheck -----
    def on_refresh_clicked(self):
        """Backward-compatible name: list-only refresh (does not spin disks)."""
        self.on_list_refresh_clicked()

    def on_list_refresh_clicked(self):
        if self._eject_active is not None or getattr(self.monitor_service, "eject_quarantine", None):
            self.set_status("弹出事务或隔离状态尚未解除，未刷新列表。")
            return
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("正在刷新列表…")
        self.set_status("正在重新枚举已连接的硬盘（不读取 SMART）…")

        def worker():
            try:
                outcome = self.monitor_service.rescan_devices(reason="manual-list-refresh") or {}
                self._list_refresh_done_signal.emit({"ok": True, "outcome": outcome})
            except Exception as exc:
                logging.exception("刷新列表失败")
                self._list_refresh_done_signal.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=worker, daemon=True).start()

    def _on_list_refresh_done(self, result):
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("刷新列表")
        if result.get("ok"):
            outcome = result.get("outcome") or {}
            if outcome.get("skipped"):
                self.set_status("列表刷新已跳过：%s" % outcome.get("skipped"))
            else:
                self.set_status("已刷新硬盘列表（未读取 SMART）。")
        else:
            QMessageBox.warning(self, "刷新列表失败", result.get("error", "未知错误"))

    def on_health_recheck_clicked(self):
        if self._eject_active is not None or getattr(self.monitor_service, "eject_quarantine", None):
            self.set_status("弹出事务或隔离状态尚未解除，未开始健康检测。")
            return
        self._hardware_refresh_active = True
        self._health_active = True
        self.set_health_busy(True, "准备检测已管理硬盘…", 0, 0)
        self.set_status("正在重新检测健康（可能唤醒已休眠的盘）…")

        def worker():
            try:
                outcome = self.monitor_service.check_all_smart(force=True) or {}
                self._refresh_done_signal.emit({"ok": True, "outcome": outcome})
            except Exception as exc:
                logging.exception("健康检测失败")
                self._refresh_done_signal.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=worker, daemon=True).start()

    def on_cancel_health(self):
        mon = getattr(self, "monitor_service", None)
        if mon is not None and hasattr(mon, "request_cancel_smart"):
            mon.request_cancel_smart()
        self.set_status("已请求取消剩余的健康检测。")

    def _on_health_progress(self, info):
        done = int(info.get("done") or 0)
        total = int(info.get("total") or 0)
        model = info.get("model") or info.get("serial") or ""
        self.set_health_busy(
            True, "正在检测 %s（%s/%s）" % (model, done, total), done, total)
        self.set_status("健康检测进度 %s/%s：%s" % (done, total, model))

    def _on_health_done(self, result):
        self._hardware_refresh_active = False
        self._health_active = False
        self.set_health_busy(False)
        if result.get("ok"):
            outcome = result.get("outcome") or {}
            if outcome.get("busy") or outcome.get("skipped") in ("busy", "lock_timeout"):
                self.set_status("后台正在检测，本次健康检测未执行。请稍后重试。")
            elif outcome.get("skipped") == "cancelled":
                self.set_status("已取消剩余的健康检测。")
            else:
                self.set_status("已完成健康检测。")
        else:
            QMessageBox.warning(self, "健康检测失败", result.get("error", "未知错误"))

    def _on_refresh_done(self, result):
        """Alias kept for older call sites."""
        self._on_health_done(result)

    def setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logging.debug("系统托盘不可用（预览或无桌面环境时正常）")
            self.tray_icon = None
            return
        self.tray_icon = QSystemTrayIcon(self)
        icon_path = get_resource_path(os.path.join("assets", "icon.png"))
        if os.path.exists(icon_path):
            icon = QIcon(icon_path)
        else:
            icon = self.style().standardIcon(QStyle.SP_DriveHDIcon)
        self.tray_icon.setIcon(icon)
        self.tray_icon.activated.connect(self.on_tray_activated)
        self._tray_status = QAction("状态：启动中", self)
        self._tray_status.setEnabled(False)
        self._tray_counts = QAction("已管理硬盘：—", self)
        self._tray_counts.setEnabled(False)
        self._tray_errors = QAction("关键问题：无", self)
        self._tray_errors.setEnabled(False)
        self._tray_hint = QAction("单击显示状态，双击打开主窗口", self)
        self._tray_hint.setEnabled(False)
        show_action = QAction("显示主界面", self)
        quit_action = QAction("退出程序", self)
        show_action.triggered.connect(self.showNormal)
        quit_action.triggered.connect(self.quit_app)
        tray_menu = QMenu()
        tray_menu.addAction(self._tray_status)
        tray_menu.addAction(self._tray_counts)
        tray_menu.addAction(self._tray_errors)
        tray_menu.addAction(self._tray_hint)
        tray_menu.addSeparator()
        tray_menu.addAction(show_action)
        tray_menu.addSeparator()
        tray_menu.addAction(quit_action)
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.setToolTip(
            "疾风知硬盘柜管理程序\n单击托盘图标查看状态，双击打开主窗口。")
        self.tray_icon.show()
        self._refresh_tray_menu()

    def _refresh_tray_menu(self):
        if not getattr(self, "tray_icon", None):
            return
        svc = "运行中" if getattr(self, "_shutdown_svc_available", False) else "未运行"
        if hasattr(self, "_tray_status"):
            self._tray_status.setText("关机停转服务：%s" % svc)
        managed = 0
        errors = []
        try:
            allowed = set(self.config_manager.get_managed_disk_whitelist() or ())
            for row in self.disk_data or []:
                mid = row.get("managed_id") or ""
                if mid and mid in allowed and not row.get("slot_missing"):
                    managed += 1
                    status = row.get("status") or ""
                    if status in ("Warning", "Critical") or "Failed" in status or "Error" in status:
                        errors.append("%s: %s" % (row.get("model") or mid, status))
        except Exception:
            pass
        if hasattr(self, "_tray_counts"):
            self._tray_counts.setText("已管理硬盘：%s" % managed)
        if hasattr(self, "_tray_errors"):
            self._tray_errors.setText(
                "关键问题：%s" % ("；".join(errors[:3]) if errors else "无"))
        self.tray_icon.setToolTip(
            "疾风知硬盘柜  ·  服务%s  ·  已管理 %s 块\n单击查看状态，双击打开主窗口。"
            % (svc, managed))

    def on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.showNormal()
            self.activateWindow()
            self.raise_()
        elif reason == QSystemTrayIcon.Trigger:
            self._refresh_tray_menu()
            if self.isHidden():
                # Single click: just refresh tooltip/menu; do not toggle the window.
                pass

    def show_notification(self, title, message):
        logging.debug("NOTIFICATION: %s - %s", title, message)
        tray = getattr(self, "tray_icon", None)
        if tray is not None:
            try:
                tray.showMessage(title, message, QSystemTrayIcon.Information, 8000)
                return
            except Exception:
                pass
        self.set_status("%s：%s" % (title, message))


    def _refresh_slot_list(self):
        """槽位记录变化后刷新侧栏（只传真实磁盘行，槽位行由 monitor 重新计算）。"""
        rows = [row for row in (self.disk_data or [])
                if not row.get("slot_missing") and not row.get("slot_summary")]
        if rows:
            self.handle_data_update(rows)

    def _open_slot_history(self):
        rows = list(getattr(self, "_hidden_slot_rows", []) or [])
        if not rows:
            QMessageBox.information(self, "历史槽位", "没有其他历史槽位记录。")
            return
        dialog = SlotHistoryDialog(rows, self._restore_hidden_slot,
                                   self._remove_hidden_slot, self)
        dialog.exec()

    def _restore_hidden_slot(self, row):
        self.on_reactivate_clicked(slot_id=row.get("slot_key") or row.get("slot_id"),
                                   slot_row=row)

    def _remove_hidden_slot(self, row):
        key = row.get("slot_key") or row.get("slot_id")
        try:
            self.monitor_service.remove_slot_record(key)
        finally:
            self._refresh_slot_list()

    def _reactivate_slot_from_row(self, item, disk):
        """槽位行内的「重新识别」按钮：直接恢复该槽位。"""
        try:
            self.sidebar.setCurrentItem(item)
        except Exception:
            pass
        slot_id = ((disk or {}).get("slot_key")
                   or (disk or {}).get("slot_id")
                   or (disk or {}).get("managed_id"))
        self.on_reactivate_clicked(slot_id=slot_id, slot_row=disk)

    def _select_disk_row(self, item):
        self.sidebar.setCurrentItem(item)
        self.on_disk_selected(item)

    def _on_whitelist_changed(self, item, managed_id, checked):
        if not managed_id:
            return
        disk = item.data(Qt.UserRole) or {}
        from src.core.disk_whitelist import is_external_disk
        if checked and not is_external_disk(disk):
            checkbox = self._whitelist_checkboxes.get(managed_id)
            if checkbox:
                checkbox.setChecked(False)
            return
        self.sidebar.setCurrentItem(item)
        self.config_manager.set_disk_managed(managed_id, checked)
        checkbox = self._whitelist_checkboxes.get(managed_id)
        if checkbox:
            checkbox.setText("✓ 已管理" if checked else "纳入管理")
        try:
            from src.core.safe_shutdown import arm_whitelist
            arm_whitelist(self.config_manager.get_managed_disk_whitelist())
        except Exception:
            logging.exception("更新关机白名单状态失败")
        if hasattr(self, 'monitor_service'):
            self.monitor_service.reset_unmanaged_idle_timers()
            threading.Thread(target=self.monitor_service.check_all_smart,
                             kwargs={'force': True}, daemon=True).start()
        self._write_shutdown_disks_snapshot()
        self.on_disk_selected(item)

    def on_interval_changed(self, value):
        minutes = value
        if minutes < 60:
            text = f"{minutes}分钟（会打扰已转起来的硬盘）"
        else:
            hours = minutes / 60
            text = f"{hours:.1f}小时"
        self.interval_label.setText(f"SMART 检测频率: {text}/次")
        warning = smart_interval_warning(minutes)
        self.interval_label.setToolTip(warning)
        
    def on_interval_set(self):
        if not self.current_disk_serial or not getattr(self, "current_disk_managed", False):
            return
            
        minutes = self.interval_slider.value()
        seconds = minutes * 60
        logging.info(f"Setting interval for {self.current_disk_serial} to {seconds}s")
        self.config_manager.set_disk_interval(self.current_disk_serial, seconds)

        warning = smart_interval_warning(minutes)
        if warning:
            self.interval_label.setStyleSheet(
                "color: #ffcc66; font-size: 13px; font-weight: bold;")
            self.interval_label.setToolTip(warning)
            QMessageBox.warning(self, "SMART 间隔较短", warning)
        else:
            self.interval_label.setStyleSheet("color: #9147ff; font-size: 13px; font-weight: bold;")
            self.interval_label.setToolTip("")

    def on_sleep_timer_changed(self, value):
        if value == 0:
            text = "从不休眠"
        else:
            text = f"{value} 分钟"
        self.sleep_timer_label.setText(f"硬盘休眠时间: {text}")
        
    def on_sleep_timer_set(self):
        if (not self.current_disk_serial or not hasattr(self, 'current_disk_index')
                or not getattr(self, "current_disk_managed", False)):
            return
            
        minutes = self.sleep_timer_slider.value()
        logging.info(f"Setting sleep timer for {self.current_disk_serial} to {minutes} min")
        
        self.config_manager.set_sleep_timer(self.current_disk_serial, minutes)

        if hasattr(self, 'monitor_service'):
            self.monitor_service.reset_idle_timer(
                self.current_disk_serial, disk_index=self.current_disk_index
            )
            sleeping = self.current_disk_serial in getattr(
                self.monitor_service, "sleeping_disks", set())
        else:
            sleeping = False

        # Best-effort hardware timer (ATA IDLE 0xE3). Never send it to a
        # disk already in SLEEP; software idle detection remains the fallback.
        if not sleeping and getattr(self, "current_disk_managed", False):
            try:
                cached = list(getattr(self.monitor_service, "cached_disks", []) or [])
                pnp_id = ""
                disk = next((d for d in cached if getattr(d, "index", None) == self.current_disk_index), None)
                if disk is not None:
                    pnp_id = getattr(disk, "pnp_id", "") or ""
                ok, msg = DeviceManager.set_standby_timer(
                    self.current_disk_index, minutes,
                    model=getattr(self, "current_disk_model", None),
                    serial=self.current_disk_serial,
                    pnp_id=pnp_id, cached_disks=cached)
                logging.info("硬件待机定时器: ok=%s %s", ok, msg)
            except Exception as exc:
                logging.warning("设置硬件待机定时器失败（将仅使用软件空闲检测）: %s", exc)

        self.sleep_timer_label.setStyleSheet("color: #9147ff; font-size: 13px; font-weight: bold;")
    @Slot()

    def on_reactivate_clicked(self, slot_id=None, slot_row=None):
        """让 Windows 重新枚举被安全弹出卸载的盘位。

        背景：安全弹出会卸载盘位的 USB 桥节点；把盘插回**同一盘位**后系统不会
        自动重建它（连 WM_DEVICECHANGE 都不会发），表现为"插了盘却认不到"。
        这里在后台线程做 PnP 重枚举，完成后重扫并提示恢复了哪几个盘位。

        slot_id / slot_row 不为空时表示"只针对某个槽位"（按槽位显示的入口）。
        """
        if self._eject_active is not None:
            QMessageBox.warning(self, "操作进行中", "弹出事务尚未结束，请稍后再试。")
            return
        self.reactivate_btn.setText("正在重新识别全部槽位...")
        self.reactivate_btn.setEnabled(False)
        target = f"槽位 {slot_id}" if slot_id else "全部盘位"
        self.status_label.setText(f"正在让 Windows 重新枚举{target}（可能需要几秒）...")
        logging.info("[Reactivate] 用户点击重新识别: slot=%s", slot_id or "全部")

        def worker():
            try:
                from src.core.bay_reactivation import reactivate_bays
                extra = []
                if slot_row and slot_row.get("pnp_id"):
                    extra.append(slot_row["pnp_id"])
                result = reactivate_bays(self.monitor_service,
                                         extra_ids=extra, slot_id=slot_id)
                result["requested_slot"] = slot_id
                self._reactivate_done_signal.emit(result)
            except Exception as exc:
                logging.exception("[Reactivate] 重新识别盘位失败")
                self._reactivate_done_signal.emit({"ok": False, "error": str(exc),
                                                   "requested_slot": slot_id})

        threading.Thread(target=worker, daemon=True).start()

    def _on_reactivate_done(self, result):
        self.reactivate_btn.setText("重新识别全部槽位")
        self.reactivate_btn.setEnabled(True)
        # 按当前选中行重新计算按钮可用状态（占位槽位/内置盘不同）
        current = self.sidebar.currentItem()
        if current:
            self.on_disk_selected(current)
        if not result.get("ok"):
            self.status_label.setText("重新识别盘位失败")
            QMessageBox.warning(self, "重新识别盘位失败", result.get("error") or "未知错误")
            return

        requested_slot = result.get("requested_slot")
        if requested_slot:
            if result.get("slot_present"):
                self.status_label.setText("槽位已恢复，正在读取硬盘信息…")
                self._refresh_slot_list()
                self.show_notification("槽位已恢复", "该槽位已被系统重新识别，正在读取硬盘信息。")
                QMessageBox.information(
                    self, "槽位已恢复",
                    "该槽位已被系统重新识别。\n如果刚插回的是新硬盘，请按需勾选“纳入管理”；"
                    "健康信息会在几秒内读取出来。")
            else:
                self.status_label.setText("该槽位仍未被识别")
                QMessageBox.warning(
                    self, "该槽位仍未被识别",
                    "Windows 仍未重新枚举到这个槽位。请依次检查：\n"
                    "1. 硬盘是否插到底，槽位指示灯是否亮；\n"
                    "2. 硬盘柜电源与 USB 线是否正常（其它槽位还能看到吗）；\n"
                    "3. 再点一次本按钮；仍然无效时重启硬盘柜电源。")
            return

        added = result.get("added") or []
        if added:
            self.status_label.setText(f"已重新识别到 {len(added)} 块外置硬盘")
            self.show_notification("重新识别盘位完成",
                                   f"已重新识别到 {len(added)} 块外置硬盘：{'、'.join(added[:4])}")
            QMessageBox.information(
                self, "重新识别盘位完成",
                "已重新识别到 %d 块外置硬盘：\n%s\n\n"
                "如果是新插入的盘，请按需勾选“纳入管理”。"
                % (len(added), "\n".join(f"· {m}" for m in added[:8])))
            return

        self.status_label.setText("未识别到新盘位")
        logging.warning("[Reactivate] 未识别到新盘位: targeted=%s bus=%s deep=%s",
                        result.get("targeted"), result.get("bus_scan"), result.get("deep"))
        message = (
            "Windows 仍未重新枚举到插回的硬盘。请依次检查：\n"
            "1. 硬盘是否插到底，盘位指示灯是否亮；\n"
            "2. 硬盘柜电源与 USB 线是否正常（其它盘位还能看到吗）；\n"
            "3. 再点一次本按钮；仍然无效时重启硬盘柜电源。"
        )
        if result.get("targeted") or result.get("bus_scan") or result.get("deep"):
            message += "\n\n（本次已执行设备重枚举/总线扫描，耗时较长属正常。）"
        QMessageBox.warning(self, "未识别到新盘位", message)

    def show_refresh_result(self, has_issue, recovery_success, logs):
        """显示刷新结果对话框"""
        # 如果是 Shift 调试模式，总是显示日志
        modifiers = QApplication.keyboardModifiers()
        if modifiers & Qt.ShiftModifier:
            dialog = LogDialog(logs, self)
            dialog.exec()
            return

        # 正常模式下，根据结果显示提示
        if recovery_success:
            msg = "已成功恢复异常设备！\n硬件列表已更新。"
            icon = QMessageBox.Information
        elif has_issue:
            msg = "扫描过程中发现异常或错误。\n请查看日志了解详情。"
            icon = QMessageBox.Warning
        else:
            msg = "扫描完成，未发现异常设备。"
            icon = QMessageBox.Information
            
        # Create custom box
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle("刷新结果")
        msg_box.setText(msg)
        msg_box.setIcon(icon)
        
        btn_ok = msg_box.addButton("确定", QMessageBox.AcceptRole)
        btn_logs = msg_box.addButton("查看日志", QMessageBox.ActionRole)
        
        msg_box.exec()
        
        if msg_box.clickedButton() == btn_logs:
            dialog = LogDialog(logs, self)
            dialog.exec()

    def export_logs(self):
        """Show report dialog instead of just exporting"""
        dialog = ReportDialog(self)
        dialog.exec()

    def on_check_update_clicked(self):
        """Handle check update button click"""
        self.check_update_btn.setEnabled(False)
        self.check_update_btn.setText("正在检查更新...")
        
        self.update_thread = UpdateCheckThread(self.version)
        self.update_thread.finished_signal.connect(self.on_update_check_finished)
        self.update_thread.start()

    @Slot(dict)
    def on_update_check_finished(self, result):
        """Callback when update check is finished"""
        self.check_update_btn.setEnabled(True)
        self.check_update_btn.setText("检查软件更新")
        
        if not result.get("success"):
            QMessageBox.warning(self, "检查更新失败", f"无法连接到 Gitee 服务器: {result.get('error')}")
            return
            
        if result.get("is_newer"):
            latest_version = result.get("latest_version")
            changelog = result.get("changelog")
            download_url = result.get("download_url")
            
            msg = f"发现新版本: {latest_version}\n\n更新日志:\n{changelog}\n\n是否前往 Gitee 下载最新版本？"
            reply = QMessageBox.question(
                self, "发现更新", msg,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
            )
            
            if reply == QMessageBox.Yes:
                self.open_url(download_url)
        else:
            # If already latest, still offer to visit Gitee
            reply = QMessageBox.information(
                self, "检查更新", 
                "当前已是最新版本。\n\n是否前往项目主页查看更多信息？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                self.open_url("https://gitee.com/stormforge/JiFengZhiHDDManager")

    def open_url(self, url):
        """Robustly open URL in browser, especially when running as Admin"""
        if not url: return
        try:
            # Try webbrowser first
            import webbrowser
            webbrowser.open(url)
        except Exception as e:
            logging.warning(f"webbrowser.open failed: {e}")
            try:
                # Fallback to os.startfile on Windows
                import os
                os.startfile(url)
            except Exception as e2:
                logging.error(f"os.startfile failed: {e2}")
                QMessageBox.warning(self, "无法打开浏览器", f"请手动访问: {url}")

    @Slot()
    def on_autostart_changed(self, state):
        enabled = self.autostart_checkbox.isChecked()
        success = self.config_manager.set_autostart(enabled)
        if not success:
            # Revert checkbox if failed
            self.autostart_checkbox.blockSignals(True)
            self.autostart_checkbox.setChecked(not enabled)
            self.autostart_checkbox.blockSignals(False)
            QMessageBox.warning(self, "错误", "无法设置开机自启动，请检查管理员权限。")
        else:
            status = "已开启" if enabled else "已关闭"
            logging.info(f"用户通过 UI {status} 了开机自启动")

    @Slot(int)
    def on_shutdown_eject_changed(self, state):
        enabled = (state == Qt.Checked)
        self.config_manager.set_shutdown_eject(enabled)
        logging.info(f"关机自动休眠设置已更新: {enabled}")

    @Slot(int)
    def on_spindown_patch_changed(self, state):
        enabled = (state == Qt.Checked)
        self.config_manager.set_safe_remove_spindown(enabled)
        patcher = getattr(self, "spindown_patcher", None)
        if patcher is not None:
            patcher.enabled = enabled
        if enabled:
            self.config_manager.set_autostart(True)
            self.autostart_checkbox.setChecked(True)
        logging.info(f"系统弹出附加停转补丁设置已更新: {enabled}")

    def _register_spindown_patcher(self):
        try:
            hwnd = int(self.winId())
            self.spindown_patcher.register(hwnd)
        except Exception as e:
            logging.warning(f"注册停转补丁失败: {e}")

        # 兜底重试：设备到达风暴中 WMI 不可靠，句柄通知可能注册为 0 个外置盘
        # （实测：硬盘柜上电瞬间注册 0 个 → 托盘弹出无停转）。
        # 每 30 秒检查一次，为空则刷新缓存并重新注册，直到成功为止。
        self._patcher_retry_timer = QTimer(self)
        self._patcher_retry_timer.setInterval(5000)
        self._patcher_retry_timer.timeout.connect(self._retry_patcher_registration)
        self._patcher_retry_timer.start()

    def _retry_patcher_registration(self):
        try:
            patcher = getattr(self, "spindown_patcher", None)
            if not patcher:
                return
            patcher.refresh_cache()
            hwnd = int(self.winId())
            patcher.register(hwnd)
        except Exception as e:
            logging.warning(f"[SafeRemovalPatch] 重试注册失败: {e}")

    def nativeEvent(self, eventType, message):
        """Handle Windows native events to detect shutdown"""
        try:
            if eventType.data() == b"windows_generic_MSG":
                msg = MSG.from_address(int(message))

                if msg.message == WM_QUERYENDSESSION:
                    logging.info("收到系统关机信号 (WM_QUERYENDSESSION)")
                    # The service runs later, after application/volume handles
                    # are gone.  Starting SLEEP here would allow a later Windows
                    # flush to wake the disk again.
                    self.shutdown_guard.freeze_background_access()
                    try:
                        from src.core.shutdown_service import is_service_running
                        svc_ok = bool(is_service_running())
                    except Exception:
                        svc_ok = False
                    if not svc_ok:
                        logging.warning(
                            "关机停转服务未运行，使用 GUI 兜底停转；可能被后续系统收尾唤醒"
                        )
                        self.shutdown_guard.start_shutdown_parking(
                            self._cached_disks_snapshot(), event_type="关机兜底"
                        )
                    return True, 1

                elif msg.message == WM_ENDSESSION:
                    logging.info(f"系统会话结束 (WM_ENDSESSION, wParam={msg.wParam})")
                    if not msg.wParam:
                        # wParam==0 表示会话并未真正结束（关机被取消），必须恢复后台监控，
                        # 否则监控服务会永久停摆。
                        logging.info("关机被取消，恢复后台监控与设备事件处理")
                        self.shutdown_guard.thaw_background_access()

                elif msg.message == WM_POWERBROADCAST:
                    if msg.wParam == PBT_APMSUSPEND:
                        logging.info("收到系统休眠信号 (PBT_APMSUSPEND)")
                        # 系统休眠使用与“立即休眠”相同的白名单路径。
                        self.shutdown_guard.start_shutdown_parking(
                            self._cached_disks_snapshot(), event_type="系统休眠"
                        )
                    elif msg.wParam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
                        logging.info(f"系统已从休眠恢复 (wParam=0x{msg.wParam:04X})")
                        # 唤醒后恢复监控与设备事件处理
                        self.shutdown_guard.thaw_background_access()
                    return True, 0

                elif msg.message == WM_DEVICECHANGE:
                    # Hook first: QUERYREMOVE may return BCAST_QUERY_DENY so
                    # the in-app transaction can flush, offline, then SLEEP.
                    # Arrival/removal still debounce-rescans as before.
                    try:
                        if self.device_change_needs_rescan(msg.wParam):
                            self._schedule_device_rescan(msg.wParam)
                    except Exception as e:
                        logging.warning(f"处理设备变化事件失败: {e}")
                    patcher = getattr(self, "spindown_patcher", None)
                    reply = native_devicechange_reply(patcher, msg.wParam, msg.lParam)
                    return True, reply
        except Exception as e:
            logging.error(f"nativeEvent error: {e}")

        return super().nativeEvent(eventType, message)

    @classmethod
    def device_change_needs_rescan(cls, wparam):
        """该 WM_DEVICECHANGE 的 wParam 是否需要触发重扫。

        0x8000 DBT_DEVICEARRIVAL（新设备到位）、0x8004 DBT_DEVICEREMOVECOMPLETE（已移除）、
        0x0007 DBT_DEVNODES_CHANGED（设备树变化；TECH_NOTES §15 实测本机热插拔最先收到的
        就是它，且"任何设备变化"都会发 → 只能当触发器，必须重新枚举比对）。
        其余（如 0x8001 QUERYREMOVE）不触发：它们的返回值语义不允许改动。
        """
        try:
            return int(wparam or 0) in cls.DEVICE_CHANGE_TRIGGERS
        except (TypeError, ValueError):
            return False

    def _schedule_device_rescan(self, wparam):
        try:
            self._pending_device_change = int(wparam or 0)
        except (TypeError, ValueError):
            self._pending_device_change = 0
        timer = getattr(self, "_device_change_timer", None)
        if timer is None:
            return
        timer.start()      # 重复 start() 会重新计时 → 事件风暴合并成一次重扫

    def _on_device_change_settled(self):
        wparam = getattr(self, "_pending_device_change", 0)
        self._pending_device_change = 0
        service = getattr(self, "monitor_service", None)
        if service is None:
            return
        reason = "WM_DEVICECHANGE:0x%04X" % wparam

        def worker():
            try:
                result = service.rescan_devices(reason=reason)
                logging.info(f"设备变化重扫结果: {result}")
            except Exception:
                logging.exception("设备变化重扫失败")
        threading.Thread(target=worker, daemon=True).start()

    def prepare_disks_for_shutdown(self, event_type="关机", budget_seconds=4.0):
        """Compatibility entry for the allow-listed deep-sleep shutdown path."""
        try:
            cached = self._cached_disks_snapshot()
            if not cached:
                logging.warning("[ShutdownGuard] 缺少物理盘缓存，跳过关机停转以避免扫描唤醒硬盘")
                return
            self.shutdown_guard.start_shutdown_parking(cached, event_type=event_type)
        except Exception as e:
            logging.error(f"{event_type}停转保护执行异常: {e}")

    def _cached_disks_snapshot(self):
        """关机阶段只使用物理盘缓存，绝不做在线扫描（扫描会唤醒硬盘）。"""
        if hasattr(self, 'monitor_service') and self.monitor_service:
            return list(getattr(self.monitor_service, 'cached_disks', []) or [])
        return []

    def eject_all_removable_disks(self, is_system_sleep=False):
        """兼容旧调用点：转交给新的关机停转策略。"""
        self.prepare_disks_for_shutdown(
            event_type="系统休眠" if is_system_sleep else "关机"
        )


    def on_spin_down_clicked(self):
        if self._eject_active is not None or self.monitor_service.eject_quarantine:
            return
        if not getattr(self, 'current_disk_managed', False):
            return
        if not hasattr(self, 'current_disk_index'):
            return

        current_item = self.sidebar.currentItem()
        if current_item:
            disk = current_item.data(Qt.UserRole)
            if disk.get("status") == "Sleeping":
                self._wake_sleeping_disk()
                return

        reply = QMessageBox.question(
            self, '确认深度休眠', 
            f"确定要让磁盘 {self.current_disk_index} 进入深度休眠吗？\n\n"
            "深度休眠后硬盘将停止转动并进入黑名单，任何程序（包括本程序）都无法访问它。\n\n"
            "要再次访问该硬盘，请在本程序中点击「唤醒并解除黑名单」把它从黑名单移除。\n\n"
            "注意：如果磁盘正在读写数据，此操作可能会导致数据传输中断。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            logging.info(f"用户触发磁盘 {self.current_disk_index} 休眠")
            if hasattr(self, 'monitor_service') and self.current_disk_serial:
                self.monitor_service.mark_disk_sleeping(self.current_disk_serial)

            self.spin_down_button.setEnabled(False)
            self.spin_down_button.setText("正在深度休眠...")
            self.status_label.setText("正在发送深度休眠命令...")
            QApplication.processEvents()
            
            threading.Thread(
                target=self._spin_down_and_verify_thread,
                args=(self.current_disk_index, self.current_disk_model, self.current_disk_serial),
                daemon=True,
            ).start()

    def _spin_down_and_verify_thread(self, disk_index, model, serial):
        result = {}
        try:
            cached = list(getattr(self.monitor_service, "cached_disks", []) or [])
            disk = next((d for d in cached if getattr(d, "index", None) == disk_index), None)
            pnp_id = getattr(disk, "pnp_id", "") if disk is not None else ""
            gate = getattr(self.monitor_service, "disk_gate", None)
            held = False
            if gate is not None:
                held = gate.acquire(disk_index, "sleep", timeout=30)
                if not held:
                    raise RuntimeError("该磁盘正在弹出或检测，取消休眠操作")
            try:
                if self.monitor_service.removal_pending.is_set():
                    raise RuntimeError("正在执行安全弹出，取消休眠操作")
                success, message = DeviceManager.spin_down_disk(
                    disk_index, model=model, serial=serial, pnp_id=pnp_id,
                    cached_disks=cached)
            finally:
                if held:
                    gate.release(disk_index)
            result = {"success": success, "message": message, "serial": serial}
        except Exception as e:
            result = {"success": False, "message": str(e), "serial": serial}
        self._spindown_done_signal.emit(result)

    def _on_spin_down_complete(self, result):
        success = result.get("success", False)
        message = result.get("message", "")
        serial = result.get("serial")

        if success:
            self._mark_current_disk_sleeping_in_ui()
            full_message = (
                message
                + "\n\n硬盘已进入黑名单：任何程序（包括本程序）都无法访问它。\n"
                "要再次访问，请点击「唤醒并解除黑名单」将硬盘从黑名单移除。"
                + self._build_windows_sleep_guidance()
            )
            QMessageBox.information(self, "深度休眠成功", full_message)
            self.status_label.setText("硬盘已深度休眠并进入黑名单")
        else:
            if hasattr(self, 'monitor_service') and serial:
                self.monitor_service.mark_disk_awake(serial)
            QMessageBox.warning(self, "深度休眠失败", message)
            self.spin_down_button.setText("深度休眠")
            self.spin_down_button.setEnabled(getattr(self, 'current_disk_managed', False))
            self.status_label.setText("深度休眠失败")

    def on_eject_clicked(self):
        if self._eject_active is not None or not hasattr(self, 'current_disk_index'):
            return
        if not getattr(self, 'current_disk_managed', False):
            QMessageBox.warning(self, '白名单限制', '请先勾选该硬盘名前的白名单框。')
            return
        disk = next((d for d in self.monitor_service.cached_disks
                     if d.index == self.current_disk_index), None)
        if disk is None:
            QMessageBox.warning(self, "设备信息已过期", "请等待设备列表自动更新。若设备仍未恢复，请先关闭读写任务，再重启对应硬盘柜后重试。")
            return
        identity = {"index": disk.index, "model": disk.model,
                    "serial": disk.serial_number, "pnp_id": disk.pnp_id,
                    "is_removable": disk.is_removable,
                    "ui_serial": self.current_disk_serial, "source": "gui"}
        if QMessageBox.question(self, "停转并安全弹出",
                f"确定要停转并安全弹出磁盘 {disk.index} 吗？\n全部关联卷将被锁定、卸载并离线。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self._start_eject(identity)

    def _on_native_eject(self, identity):
        identity = dict(identity, source="windows_tray")
        index = identity["index"]
        if self._eject_active is not None or self._hardware_refresh_active:
            self.show_notification("暂不能弹出", "另一项磁盘操作尚未完成，请稍后重试。")
            return
        started = time.monotonic()
        def wait_for_native_cancel():
            if self.spindown_patcher.native_ready(index):
                self._start_eject(identity)
            elif time.monotonic() - started < 10:
                QTimer.singleShot(100, wait_for_native_cancel)
            else:
                self.show_notification("未启动停转", "Windows 未确认原弹出请求已结束，请使用程序内的弹出按钮。")
        wait_for_native_cancel()

    def _start_eject(self, identity):
        from src.core.disk_whitelist import disk_id
        if disk_id(identity) not in self.config_manager.get_managed_disk_whitelist():
            self.show_notification("白名单限制", "未勾选的硬盘不会执行弹出操作。")
            return
        if self._eject_active is not None or self._hardware_refresh_active:
            self.show_notification("暂不能弹出", "另一项磁盘操作尚未完成。")
            return
        self._eject_active = identity
        self.monitor_service.removal_pending.set()
        self.eject_button.setEnabled(False)
        self.spin_down_button.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        self.eject_button.setText("正在停转并弹出...")
        self.status_label.setText(f"磁盘 {identity['index']}：等待后台访问结束，随后锁卷、离线并停转...")
        threading.Thread(target=self._eject_disk_thread, args=(identity,), daemon=True).start()

    def _eject_disk_thread(self, identity):
        from src.core.eject_service import execute_eject
        result = execute_eject(self.monitor_service, identity, self._eject_progress_signal.emit)
        self._eject_done_signal.emit(dict(identity, **result))

    def _on_eject_progress(self, event):
        labels = {"volume_locked": "卷已锁定", "disk_offline": "磁盘已离线",
                  "sleep_dispatch": "正在发送 SLEEP 停转命令",
                  "pnp_request": "等待 Windows 完成安全弹出（请勿重复操作）",
                  "volume_dismounted_without_lock": "该文件系统不支持锁卷，已直接卸载卷",
                  "volume_lock_failed": "锁定卷被拒绝，正在诊断占用者",
                  "volume_isolation_failed": "卷无法锁定也无法卸载",
                  "volume_less_disk": "该盘无分区表（RAW），直接整盘停转并弹出"}
        if event in labels:
            self.status_label.setText(labels[event])

    def _on_eject_complete(self, result):
        index = result["index"]
        self.monitor_service.removal_pending.clear()
        self._eject_active = None
        self.eject_button.setText("停转并安全弹出")
        self.refresh_btn.setEnabled(True)
        if result.get("ejected"):
            message = "Windows 已完成安全弹出，SLEEP 命令已接受。"
            self._remove_ejected_disk_from_ui(result.get("ui_serial") or result.get("serial"), index)
            self.status_label.setText(message)
            if result.get("source") == "windows_tray":
                self.show_notification("停转并弹出完成", message)
            else:
                QMessageBox.information(self, "安全弹出完成", message)
        else:
            isolated = result.get("sleep_attempted") or result.get("state") == "recovery_required"
            message = result.get("error") or "Windows 未完成设备移除。"
            if isolated:
                message += ("\n磁盘保持隔离（已停转并离线）。"
                            "要恢复使用，请点「重新识别此盘位」（会解除离线并重新挂载）。")
            self.status_label.setText(message)
            self.eject_button.setEnabled(not isolated and getattr(self, 'current_disk_managed', False))
            self.spin_down_button.setEnabled(not isolated and getattr(self, 'current_disk_managed', False))
            if result.get("source") == "windows_tray":
                self.show_notification("弹出未完成", message)
            else:
                QMessageBox.warning(self, "弹出未完成", message)

    def _remove_ejected_disk_from_ui(self, serial, disk_index):
        """先本地更新列表，避免成功弹出后同步刷新阻塞 UI。"""
        if not hasattr(self, "disk_data") or not self.disk_data:
            self.sidebar.clearSelection()
            return

        remaining_disks = [
            disk for disk in self.disk_data
            if not (
                (serial and disk.get("serial") == serial) or
                (disk_index is not None and disk.get("index") == disk_index)
            )
        ]
        self.handle_data_update(remaining_disks)

    def _mark_current_disk_sleeping_in_ui(self):
        """本地直接把当前磁盘标记为休眠（黑名单），避免立即触发一次全盘扫描导致再次唤醒。"""
        if not hasattr(self, "disk_data") or not self.disk_data:
            self.status_label.setText("硬盘已深度休眠并进入黑名单")
            return

        updated_disks = []
        for disk in self.disk_data:
            updated_disk = dict(disk)
            if self.current_disk_serial and updated_disk.get("serial") == self.current_disk_serial:
                updated_disk["status"] = "Sleeping"
                updated_disk["temp"] = "N/A"
                updated_disk["reallocated"] = "N/A"
                updated_disk["pending"] = "N/A"
            updated_disks.append(updated_disk)

        self.handle_data_update(updated_disks)
        self.status_label.setText("硬盘已深度休眠并进入黑名单")

    def _build_windows_sleep_guidance(self):
        """根据当前电源计划补充休眠建议，避免客户被 Windows 周期性唤醒硬盘。"""
        settings = Win32API.get_windows_disk_idle_settings()
        if not settings:
            return (
                "\n\n如果硬盘之后又被系统自动唤醒，请检查 Windows 电源计划中的“在此时间后关闭硬盘”设置，"
                "不要设为“从不”。建议设置为 10-20 分钟。"
            )

        warnings = []
        if settings.get("is_never_sleep_ac"):
            warnings.append("交流电源")
        if settings.get("is_never_sleep_dc"):
            warnings.append("电池电源")

        if not warnings:
            return ""

        warning_text = "、".join(warnings)
        return (
            f"\n\n检测到当前 Windows 电源计划的{warning_text}已设置为“从不关闭硬盘”。"
            "在这种情况下，系统和部分驱动可能会周期性重新唤醒已休眠的机械盘。\n"
            "建议客户在“控制面板 -> 电源选项 -> 更改计划设置 -> 更改高级电源设置 -> 硬盘 -> 在此时间后关闭硬盘”中，"
            "把对应项改为 600-1200 秒（10-20 分钟）。"
        )

    def _wake_sleeping_disk(self):
        if not hasattr(self, 'monitor_service'):
            return

        serial = self.current_disk_serial
        disk_index = self.current_disk_index

        self.spin_down_button.setEnabled(False)
        self.spin_down_button.setText("正在唤醒...")
        self.status_label.setText(f"正在发送 SMART 查询唤醒硬盘 {disk_index}（机械盘起转可能需要 10-30 秒）...")
        QApplication.processEvents()

        # 注意：暂不调用 mark_disk_awake——唤醒成功后再解除休眠黑名单，
        # 失败则保持“休眠”标记，避免后台监控反复访问起转中的硬盘。

        threading.Thread(
            target=self._wake_via_smart_thread,
            args=(disk_index, serial),
            daemon=True,
        ).start()

    def _wake_via_smart_thread(self, disk_index, serial):
        """发送 SMART 查询 = I/O 唤醒。

        深睡中的盘（sense 3A/00, MEDIUM NOT PRESENT）第一次查询往往不响应，
        需要等待马达起转后重试，最多尝试 4 次。
        """
        import pythoncom
        pythoncom.CoInitialize()
        self.monitor_service.scan_lock.acquire()
        try:
            if self.monitor_service.removal_pending.is_set():
                raise RuntimeError("正在执行安全弹出，取消唤醒")
            from src.core.disk_whitelist import disk_id, is_external_disk
            from src.core.device_manager import DeviceManager
            disk = next((d for d in self.monitor_service.cached_disks
                         if d.index == disk_index and d.serial_number == serial), None)
            if (disk is None or not is_external_disk(disk) or
                    disk_id(disk) not in self.config_manager.get_managed_disk_whitelist() or
                    not DeviceManager.is_managed_disk(
                        disk_index,
                        cached_disks=self.monitor_service.cached_disks,
                        expected_serial=serial,
                        expected_pnp=getattr(disk, "pnp_id", None))):
                raise RuntimeError("硬盘已不在当前管理白名单中，取消唤醒")
            from src.hal.asm_commander import ASMCommander

            data = None
            last_error = ""
            for attempt in range(1, 5):
                try:
                    with ASMCommander(disk_index) as cmd:
                        if attempt == 1:
                            # ATA IDLE IMMEDIATE：显式唤醒 STANDBY/SLEEP 状态
                            try:
                                cmd.idle()
                            except Exception:
                                pass
                        data = cmd.get_smart_data()
                except Exception as e:
                    last_error = str(e)
                if data:
                    break
                logging.warning(
                    f"SMART 唤醒: Disk {disk_index} 第 {attempt}/4 次未响应，"
                    f"等待起转后重试...{('错误: ' + last_error) if last_error else ''}"
                )
                time.sleep(3)

            logging.info(f"SMART 唤醒: Disk {disk_index}, SMART={'OK' if data else 'FAIL'}")
            self._wake_done_signal.emit({
                "success": bool(data),
                "serial": serial,
                "data": data,
            })
        except Exception as e:
            logging.error(f"SMART 唤醒异常: {e}")
            self._wake_done_signal.emit({"success": False, "serial": serial})
        finally:
            self.monitor_service.scan_lock.release()
            pythoncom.CoUninitialize()

    def _on_wake_complete(self, result):
        wake_serial = result.get("serial")
        success = result.get("success", False)

        if not success:
            # 唤醒失败：保持“休眠”状态，允许稍后重试或直接弹出
            self.spin_down_button.setText("唤醒并解除黑名单")
            self.spin_down_button.setEnabled(getattr(self, 'current_disk_managed', False))
            self.status_label.setText("唤醒失败，硬盘未响应")
            QMessageBox.warning(
                self,
                "唤醒失败",
                "硬盘未响应唤醒命令，可能仍在起转或处于深度休眠状态。\n\n"
                "请等待 10-20 秒后，点击「唤醒并解除黑名单」重试；"
                "也可以直接点击「安全弹出设备」移除硬盘。"
            )
            return

        # 唤醒成功：正式解除休眠黑名单
        if hasattr(self, 'monitor_service'):
            self.monitor_service.mark_disk_awake(wake_serial)

        updated_disks = []
        for disk in (self.disk_data if hasattr(self, 'disk_data') and self.disk_data else []):
            d = dict(disk)
            if d.get("serial") == wake_serial and d.get("status") == "Sleeping":
                d["status"] = "Healthy"
                d["temp"] = "---"
                d["reallocated"] = "---"
                d["pending"] = "---"
            updated_disks.append(d)

        if updated_disks:
            self.handle_data_update(updated_disks)

        self.spin_down_button.setText("深度休眠")
        self.spin_down_button.setEnabled(getattr(self, 'current_disk_managed', False))
        self.status_label.setText("就绪")

        threading.Thread(
            target=lambda: self.monitor_service.check_all_smart(force=True),
            daemon=True,
        ).start()


    def quit_app(self):
        logging.info("正在退出应用程序...")
        if hasattr(self, 'monitor_service'):
            self.monitor_service.stop()
        QApplication.quit()

    def closeEvent(self, event):
        if hasattr(self, 'monitor_service') and self.monitor_service.shutdown_mode:
            event.accept()
            return
        # 托盘创建失败（极少数环境）时不能因此卡住关不掉窗口
        tray = getattr(self, 'tray_icon', None)
        if tray is not None and tray.isVisible():
            self.hide()
            event.ignore()

