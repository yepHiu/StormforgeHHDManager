"""Bottom inspector: selected-row details, actions, chips, compact SMART."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QHeaderView, QFrame, QCheckBox, QSizePolicy,
)

from src.ui import theme
from src.ui.list_model import (
    detail_identity, display_status, display_temp, inspector_title,
    is_internal_disk, manage_kind,
)


SMART_COLUMNS = ("ID", "名称", "Value", "Worst", "RAW")


def _set_cell(table, row, col, text, *, fg=None, bg=None, tooltip=None):
    item = table.item(row, col)
    text = "" if text is None else str(text)
    if item is None:
        item = QTableWidgetItem(text)
        table.setItem(row, col, item)
    elif item.text() != text:
        item.setText(text)
    item.setForeground(fg if fg is not None else QColor(theme.TEXT))
    if bg is not None:
        item.setBackground(bg)
    else:
        item.setBackground(QColor(0, 0, 0, 0))
    if tooltip is not None:
        item.setToolTip(tooltip)
    return item


def _chip(text, kind=""):
    label = QLabel(text)
    label.setObjectName("Chip")
    if kind:
        label.setProperty("kind", kind)
        label.style().unpolish(label)
        label.style().polish(label)
    label.setVisible(bool(text))
    return label


class InspectorPane(QWidget):
    """Details for the currently selected slot/disk only."""

    sleep_clicked = Signal()
    eject_clicked = Signal()
    manage_toggled = Signal(object, str, bool)  # disk, managed_id, checked
    open_history = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.full_renders = 0
        self.patch_renders = 0
        self._identity = ""
        self._disk = None
        self._rows = []
        self._whitelist = set()
        self._updating_manage = False

        card = QFrame()
        card.setObjectName("InspectorCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        self.title_label = QLabel("选择一块硬盘")
        self.title_label.setObjectName("DiskTitle")
        header.addWidget(self.title_label, 1)
        self.manage_checkbox = QCheckBox("纳入管理")
        self.manage_checkbox.setVisible(False)
        self.manage_checkbox.toggled.connect(self._on_manage_toggled)
        self.spin_down_button = QPushButton("深度休眠")
        self.spin_down_button.setEnabled(False)
        self.spin_down_button.setVisible(False)
        self.eject_button = QPushButton("停转并安全弹出")
        self.eject_button.setObjectName("PrimaryButton")
        self.eject_button.setEnabled(False)
        self.eject_button.setVisible(False)
        self.eject_button.setShortcut("Ctrl+E")
        self.history_btn = QPushButton("查看历史槽位")
        self.history_btn.setVisible(False)
        header.addWidget(self.manage_checkbox, 0, Qt.AlignBottom)
        header.addWidget(self.history_btn, 0, Qt.AlignBottom)
        header.addWidget(self.spin_down_button, 0, Qt.AlignBottom)
        header.addWidget(self.eject_button, 0, Qt.AlignBottom)
        layout.addLayout(header)

        self.chip_row = QHBoxLayout()
        self.chip_row.setSpacing(8)
        self.health_chip = _chip("")
        self.temp_chip = _chip("")
        self.hours_chip = _chip("")
        self.serial_chip = _chip("")
        for chip in (self.health_chip, self.temp_chip, self.hours_chip, self.serial_chip):
            self.chip_row.addWidget(chip)
        self.chip_row.addStretch()
        layout.addLayout(self.chip_row)

        self.advice_text = QLabel("选择一块硬盘以查看详情。")
        self.advice_text.setWordWrap(True)
        self.advice_text.setObjectName("MutedLabel")
        layout.addWidget(self.advice_text)

        self.table = QTableWidget(0, len(SMART_COLUMNS))
        self.table.setObjectName("SmartTable")
        self.table.setHorizontalHeaderLabels(list(SMART_COLUMNS))
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.Stretch)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header_view.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setMaximumHeight(180)
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout.addWidget(self.table)

        # Kept so older call sites that hide/show the advice card still work.
        self.advice_card = self
        self.advice_title = QLabel("健康建议")
        self.advice_title.setVisible(False)
        self.summary_label = self.title_label
        self.summary_table = self.table
        self.smart_title = QLabel("SMART")
        self.smart_title.setVisible(False)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)

        self.spin_down_button.clicked.connect(self.sleep_clicked)
        self.eject_button.clicked.connect(self.eject_clicked)
        self.history_btn.clicked.connect(self.open_history)

    def _on_manage_toggled(self, checked):
        if self._updating_manage or not self._disk:
            return
        mid = self._disk.get("managed_id") or ""
        if mid:
            self.manage_toggled.emit(self._disk, mid, bool(checked))

    def current_disk(self):
        return self._disk

    def clear(self):
        self._identity = ""
        self._disk = None
        self.title_label.setText("选择一块硬盘")
        self.advice_text.setText("选择一块硬盘以查看详情。")
        self.table.setRowCount(0)
        self.table.hide()
        self._set_chips("", "", "", "")
        self._set_actions(None, managed=False, sleeping=False)
        self.full_renders += 1

    def show_disk(self, disk, *, rows=None, whitelist=None, force_full=False):
        if rows is not None:
            self._rows = list(rows)
        if whitelist is not None:
            self._whitelist = set(whitelist or ())
        if not disk:
            self.clear()
            return "full"
        ident = detail_identity(disk)
        same = ident == self._identity and not force_full
        if same:
            self.patch_renders += 1
            kind = "patch"
        else:
            self.full_renders += 1
            self._identity = ident
            kind = "full"
        self._disk = disk
        self._fill(disk)
        return kind

    def _set_chips(self, health, temp, hours, serial, health_kind=""):
        def apply(chip, text, kind=""):
            chip.setText(text)
            chip.setProperty("kind", kind)
            chip.style().unpolish(chip)
            chip.style().polish(chip)
            chip.setVisible(bool(text))

        apply(self.health_chip, health, health_kind)
        apply(self.temp_chip, temp)
        apply(self.hours_chip, hours)
        apply(self.serial_chip, serial)

    def _set_actions(self, disk, *, managed, sleeping):
        self._updating_manage = True
        try:
            if not disk or disk.get("slot_summary") or disk.get("slot_missing") or is_internal_disk(disk):
                self.manage_checkbox.setVisible(False)
                self.manage_checkbox.setEnabled(False)
            else:
                mid = disk.get("managed_id") or ""
                self.manage_checkbox.setVisible(bool(mid))
                self.manage_checkbox.setEnabled(bool(mid))
                self.manage_checkbox.setChecked(bool(managed))
            if disk and disk.get("slot_summary"):
                self.history_btn.setVisible(True)
            else:
                self.history_btn.setVisible(False)

            show_sleep = bool(disk and managed and not disk.get("slot_missing")
                              and not disk.get("slot_summary") and not is_internal_disk(disk))
            show_eject = show_sleep  # eject allowed while sleeping
            if sleeping:
                self.spin_down_button.setText("唤醒并解除黑名单")
            else:
                self.spin_down_button.setText("深度休眠")
            self.spin_down_button.setVisible(show_sleep)
            self.spin_down_button.setEnabled(show_sleep)
            self.eject_button.setVisible(show_eject)
            self.eject_button.setEnabled(show_eject)
            if show_eject:
                self.eject_button.setToolTip("安全弹出并停止该外置硬盘（休眠中的硬盘也可直接弹出）")
            elif disk and is_internal_disk(disk):
                self.eject_button.setToolTip("内置硬盘不支持安全弹出")
            elif disk and disk.get("slot_missing"):
                self.eject_button.setToolTip("该槽位当前未识别到硬盘")
            else:
                self.eject_button.setToolTip("请先将硬盘加入管理白名单")
        finally:
            self._updating_manage = False

    def _fill(self, disk):
        kind = manage_kind(disk, self._whitelist)
        managed = kind == "managed"
        status = display_status(disk, kind)
        sleeping = status == "休眠" or disk.get("status") in ("Sleeping", "休眠")
        self.title_label.setText(inspector_title(disk, self._rows))
        self._set_actions(disk, managed=managed, sleeping=sleeping)

        if disk.get("slot_summary"):
            self._set_chips("", "", "", "")
            self.advice_text.setText("点击「查看历史槽位」打开列表，可恢复或清除记录。")
            self.table.setRowCount(0)
            self.table.hide()
            return

        if disk.get("slot_missing"):
            serial = disk.get("slot_ata_serial") or disk.get("serial") or ""
            self._set_chips(
                "槽位未识别", "", "",
                ("上次序列号 %s" % serial) if serial else "",
                health_kind="warn",
            )
            self.advice_text.setText(
                "这个槽位当前没有被系统识别（通常是上次「安全弹出」卸载了盘位节点，"
                "或者槽位里没有插盘）。请使用行内「恢复槽位」让 Windows 重新枚举它；"
                "如果仍不出现，请确认盘已插到底、槽位指示灯亮，并检查硬盘柜电源与 USB 线。"
            )
            self.table.setRowCount(0)
            self.table.hide()
            return

        if kind in ("unmanaged", "internal"):
            health = "未检测" if kind == "unmanaged" else "不管理"
            serial = disk.get("serial") or ""
            self._set_chips(
                health, "", "",
                ("序列号 %s" % serial) if serial else "",
            )
            if kind == "unmanaged":
                self.advice_text.setText(
                    "此外置盘尚未纳入管理。勾选「纳入管理」后才会读取健康状态，"
                    "并在关机时为其停转。"
                )
            else:
                self.advice_text.setText("内置磁盘不由本程序管理，也不会被弹出或深度休眠。")
            self.table.setRowCount(0)
            self.table.hide()
            return

        if sleeping:
            serial = disk.get("serial") or ""
            self._set_chips(
                "休眠", "", "",
                ("序列号 %s" % serial) if serial else "",
                health_kind="sleep",
            )
            self.advice_text.setText(disk.get("health_advice") or "该盘处于软件休眠状态。唤醒后才会读取 SMART。")
            self.table.setRowCount(0)
            self.table.hide()
            return

        health_kind = "ok" if status == "健康" else ("warn" if status in ("警告", "异常") else "")
        hours = disk.get("power_on_hours")
        hours_text = ("通电 %s 小时" % hours) if hours not in (None, "", "N/A") else ""
        serial = disk.get("serial") or ""
        temp = display_temp(disk)
        self._set_chips(
            status,
            temp if temp != "—" else "",
            hours_text,
            ("序列号 %s" % serial) if serial else "",
            health_kind=health_kind,
        )
        self.advice_text.setText(disk.get("health_advice") or "状态良好。")
        self._fill_smart(disk)

    def _fill_smart(self, disk):
        attributes = disk.get("attributes") or []
        if not attributes:
            self.table.setRowCount(0)
            self.table.hide()
            return
        analysis_map = disk.get("attributes_analysis") or {}
        self.table.show()
        self.table.setRowCount(len(attributes))
        for row, attr in enumerate(attributes):
            attr_id = attr.get("id", "")
            analysis = analysis_map.get(attr_id, {})
            interpretation = analysis.get("interpretation", "")
            warn = "警告" in interpretation or "严重" in interpretation
            bg = QColor(60, 40, 30) if warn else None
            name = attr.get("name_cn") or attr.get("name") or ""
            _set_cell(self.table, row, 0, attr_id, bg=bg)
            _set_cell(self.table, row, 1, name, bg=bg)
            _set_cell(self.table, row, 2, attr.get("value", ""), bg=bg)
            _set_cell(self.table, row, 3, attr.get("worst", ""), bg=bg)
            _set_cell(self.table, row, 4, attr.get("raw", ""), bg=bg,
                      tooltip=("分析: %s" % interpretation) if interpretation else "")
        rows = len(attributes)
        self.table.setFixedHeight(min(180, 28 + rows * 28 + 8))
