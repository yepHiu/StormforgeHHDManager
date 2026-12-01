"""Compact incremental slot table (槽位 / 型号 / 管理 / 状态 / 温度 / 操作)."""
from PySide6.QtCore import Qt, Signal, QSize, QRect
from PySide6.QtGui import QColor, QPainter, QPen, QBrush
from PySide6.QtWidgets import (
    QWidget, QTableWidget, QTableWidgetItem, QHeaderView, QLabel,
    QPushButton, QHBoxLayout, QAbstractItemView, QStyledItemDelegate,
    QStyle, QStyleOptionViewItem,
)

from src.ui import theme
from src.ui.list_model import (
    TABLE_COLUMNS, display_model, display_status, display_temp, manage_kind,
    manage_label, row_action, row_key, slot_number, choose_selection,
)


class _AccentDelegate(QStyledItemDelegate):
    """Selected row: steel-blue fill plus a left accent bar, like the mockup."""

    def paint(self, painter, option, index):
        selected = bool(option.state & QStyle.State_Selected)
        rect = option.rect
        painter.save()
        if selected:
            painter.fillRect(rect, QColor("#243044"))
            if index.column() == 0:
                bar = QRect(rect.x(), rect.y(), 3, rect.height())
                painter.fillRect(bar, QColor(theme.ACCENT))
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, QColor(theme.ROW_HOVER))
        painter.restore()
        if index.column() in (0, 1, 4):
            option_c = QStyleOptionViewItem(option)
            option_c.state &= ~QStyle.State_Selected
            super().paint(painter, option_c, index)


class SlotTable(QWidget):
    """Table of all slots/disks. Reuses items across incremental updates."""

    row_selected = Signal(object)
    restore_slot = Signal(object, object)   # item, disk
    eject_row = Signal(object, object)
    open_history = Signal()
    whitelist_changed = Signal(object, str, bool)  # unused on the table (inspector)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = {}
        self._first_paint = True
        self.structure_updates = 0
        self.apply_calls = 0
        self.last_scroll = 0
        self._whitelist = set()
        self._rows = []
        self._whitelist_checkboxes = {}

        self.table = QTableWidget(0, len(TABLE_COLUMNS))
        self.table.setObjectName("SlotTable")
        self.table.setHorizontalHeaderLabels(list(TABLE_COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setFocusPolicy(Qt.StrongFocus)
        self.table.setItemDelegate(_AccentDelegate(self.table))
        header = self.table.horizontalHeader()
        header.setObjectName("SlotHeader")
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        header.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 64)
        self.table.setColumnWidth(2, 90)
        self.table.setColumnWidth(3, 100)
        self.table.setColumnWidth(4, 72)
        self.table.setColumnWidth(5, 108)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)

        # Aliases so existing tests can talk to this widget like the old list.
        self.list = self
        self.reactivate_btn = None  # global restore lives in SettingsDialog

    # ---- QListWidget-like API used by tests / MainWindow ----
    def count(self):
        return self.table.rowCount()

    def item(self, row):
        return self.table.item(row, 0)

    def currentItem(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        return self.table.item(row, 0)

    def setCurrentItem(self, item):
        if item is None:
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            return
        self.table.setCurrentItem(item)
        if item.row() >= 0:
            self.table.selectRow(item.row())

    def clearSelection(self):
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)

    def current_item(self):
        return self.currentItem()

    def set_current_item(self, item):
        self.setCurrentItem(item)

    def verticalScrollBar(self):
        return self.table.verticalScrollBar()

    def current_disk(self):
        item = self.currentItem()
        return (item.data(Qt.UserRole) if item else None)

    # ---- incremental apply ----
    def apply_rows(self, rows, *, previous=None, allow_default_first=None, whitelist=None):
        self.apply_calls += 1
        rows = list(rows or [])
        self._rows = rows
        self._whitelist = set(whitelist or ())
        bar = self.verticalScrollBar()
        self.last_scroll = bar.value()
        first = self._first_paint if allow_default_first is None else allow_default_first

        new_keys = [row_key(d) for d in rows]
        new_set = set(new_keys)
        structural = False

        stale = []
        for key, item in self._items.items():
            if key not in new_set:
                stale.append((item.row(), key))
        for row, key in sorted(stale, reverse=True):
            if row >= 0:
                self.table.removeRow(row)
            del self._items[key]
            structural = True

        self.table.setRowCount(len(rows))
        for index, disk in enumerate(rows):
            key = new_keys[index]
            item = self._items.get(key)
            if item is None:
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                dest = self.table.item(index, 0)
                if dest is not None:
                    self.table.takeItem(index, 0)
                self.table.setItem(index, 0, item)
                self._items[key] = item
                structural = True
            elif item.row() != index:
                dest = self.table.item(index, 0)
                if dest is not None and dest is not item:
                    self.table.takeItem(index, 0)
                current = item.row()
                if current >= 0 and current != index and self.table.item(current, 0) is item:
                    self.table.takeItem(current, 0)
                self.table.setItem(index, 0, item)
                structural = True
            item.setData(Qt.UserRole, disk)
            self._fill_row(index, disk, item)

        if structural:
            self.structure_updates += 1

        chosen = choose_selection(previous, rows, allow_default_first=first)
        self._first_paint = False
        self._apply_selection(chosen)
        bar.setValue(self.last_scroll)
        return chosen

    def _fill_row(self, index, disk, item):
        kind = manage_kind(disk, self._whitelist)
        slot = slot_number(disk, self._rows)
        item.setText(slot)
        item.setTextAlignment(Qt.AlignCenter)
        item.setForeground(QColor(theme.TEXT))

        model_item = self.table.item(index, 1)
        if model_item is None:
            model_item = QTableWidgetItem()
            self.table.setItem(index, 1, model_item)
        model_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        model_item.setText(display_model(disk))
        model_item.setData(Qt.UserRole, disk)

        temp_item = self.table.item(index, 4)
        if temp_item is None:
            temp_item = QTableWidgetItem()
            self.table.setItem(index, 4, temp_item)
        temp_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        temp_item.setText(display_temp(disk))
        temp_item.setTextAlignment(Qt.AlignCenter)
        temp_item.setForeground(QColor(theme.MUTED if display_temp(disk) == "—" else theme.TEXT))

        self.table.setCellWidget(index, 2, self._badge("ManageBadge", manage_label(kind), kind))
        status_text = display_status(disk, kind)
        self.table.setCellWidget(index, 3, self._badge("StatusBadge", status_text, status_text))
        self.table.setCellWidget(index, 5, self._action_widget(item, disk, kind))
        self.table.setRowHeight(index, 44)

    def _badge(self, name, text, kind):
        label = QLabel(text)
        label.setObjectName(name)
        label.setProperty("kind", kind)
        label.setAlignment(Qt.AlignCenter)
        label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        # Re-apply style after dynamic property change.
        label.style().unpolish(label)
        label.style().polish(label)
        return label

    def _action_widget(self, item, disk, kind):
        holder = QWidget()
        holder.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(4, 4, 8, 4)
        layout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        action = row_action(disk, kind)
        if action == "restore":
            btn = QPushButton("恢复槽位")
            btn.setObjectName("WarningButton")
            btn.setProperty("class", "RowAction")
            btn.clicked.connect(lambda *_: self.restore_slot.emit(item, disk))
            layout.addWidget(btn)
        elif action == "eject":
            btn = QPushButton("弹出")
            btn.setObjectName("RowAction")
            btn.clicked.connect(lambda *_: self.eject_row.emit(item, disk))
            layout.addWidget(btn)
        elif action == "history":
            btn = QPushButton("查看")
            btn.setObjectName("RowAction")
            btn.clicked.connect(lambda *_: self.open_history.emit())
            layout.addWidget(btn)
        else:
            layout.addStretch()
        return holder

    def _apply_selection(self, disk):
        self.table.blockSignals(True)
        if disk is None:
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
        else:
            key = row_key(disk)
            item = self._items.get(key)
            if item is not None:
                self.table.setCurrentItem(item)
                self.table.selectRow(item.row())
        self.table.blockSignals(False)

    def _on_selection_changed(self):
        self.row_selected.emit(self.current_disk())

    def set_unmanaged_hint(self, text, warning=False):
        # Hint lives on the toolbar; kept so older call sites do not break.
        self._unmanaged_hint = (text, warning)
