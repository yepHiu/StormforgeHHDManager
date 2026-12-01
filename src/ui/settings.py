"""Settings dialog opened from the top-right 设置 button (not a permanent tab)."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
    QCheckBox, QFrame, QScrollArea, QDialog, QDialogButtonBox,
)
from src.core.user_notices import TRAY_SAFE_REMOVE_HINT


class SettingsPane(QWidget):
    """Inner form used by SettingsDialog. Intervals apply to the selected disk."""

    interval_changed = Signal(int)
    interval_committed = Signal()
    sleep_changed = Signal(int)
    sleep_committed = Signal()
    autostart_changed = Signal(int)
    shutdown_eject_changed = Signal(int)
    spindown_patch_changed = Signal(int)
    check_update = Signal()
    export_logs = Signal()
    reactivate_all = Signal()
    # Kept so older signal names still exist if a test connects to them.
    refresh_list = Signal()
    recheck_health = Signal()
    cancel_health = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(8, 8, 8, 16)
        layout.setSpacing(16)

        refresh_card = QFrame()
        refresh_card.setObjectName("Card")
        r = QVBoxLayout(refresh_card)
        r.setContentsMargins(14, 12, 14, 14)
        title = QLabel("列表与健康检测")
        title.setObjectName("SectionTitle")
        r.addWidget(title)
        help_l = QLabel(
            "主界面工具栏的「刷新列表」只重新枚举设备，不向硬盘发送 SMART/ATA 命令，"
            "不会把已休眠的盘唤醒，也无法恢复被弹出的盘位（请使用盘位表行内的「恢复槽位」）。\n"
            "「重新检测健康」会读取已管理硬盘的 SMART，可能让已停转的盘重新旋转；可随时取消尚未开始的检测。\n"
            "快捷键：F5 刷新列表，Ctrl+Shift+R 重新检测健康，Ctrl+E 弹出。"
        )
        help_l.setWordWrap(True)
        help_l.setObjectName("MutedLabel")
        r.addWidget(help_l)
        layout.addWidget(refresh_card)

        mon = QFrame()
        mon.setObjectName("Card")
        m = QVBoxLayout(mon)
        m.setContentsMargins(14, 12, 14, 14)
        mt = QLabel("检测与休眠定时")
        mt.setObjectName("SectionTitle")
        m.addWidget(mt)
        mh = QLabel("下列滑块只作用于当前选中、且已纳入管理的硬盘。")
        mh.setObjectName("MutedLabel")
        m.addWidget(mh)

        self.interval_container = QWidget()
        il = QHBoxLayout(self.interval_container)
        il.setContentsMargins(0, 0, 0, 0)
        self.interval_label = QLabel("SMART 检测频率")
        self.interval_slider = QSlider(Qt.Horizontal)
        self.interval_slider.setMinimum(5)
        self.interval_slider.setMaximum(1440)
        self.interval_slider.setValue(1440)
        self.interval_slider.valueChanged.connect(self.interval_changed)
        self.interval_slider.sliderReleased.connect(self.interval_committed)
        il.addWidget(self.interval_label, 1)
        il.addWidget(self.interval_slider, 2)
        m.addWidget(self.interval_container)

        self.sleep_timer_container = QWidget()
        sl = QHBoxLayout(self.sleep_timer_container)
        sl.setContentsMargins(0, 0, 0, 0)
        self.sleep_timer_label = QLabel("硬盘休眠时间: 从不休眠")
        self.sleep_timer_slider = QSlider(Qt.Horizontal)
        self.sleep_timer_slider.setMinimum(0)
        self.sleep_timer_slider.setMaximum(60)
        self.sleep_timer_slider.setValue(0)
        self.sleep_timer_slider.setSingleStep(1)
        self.sleep_timer_slider.setPageStep(5)
        self.sleep_timer_slider.valueChanged.connect(self.sleep_changed)
        self.sleep_timer_slider.sliderReleased.connect(self.sleep_committed)
        sl.addWidget(self.sleep_timer_label, 1)
        sl.addWidget(self.sleep_timer_slider, 2)
        m.addWidget(self.sleep_timer_container)
        layout.addWidget(mon)

        prot = QFrame()
        prot.setObjectName("Card")
        p = QVBoxLayout(prot)
        p.setContentsMargins(14, 12, 14, 14)
        pt = QLabel("保护与启动")
        pt.setObjectName("SectionTitle")
        p.addWidget(pt)
        self.autostart_checkbox = QCheckBox("开机时自动启动本程序")
        self.shutdown_eject_checkbox = QCheckBox("关机/休眠前安全停转已管理的外置硬盘")
        self.spindown_patch_checkbox = QCheckBox("接管系统托盘「安全删除」并先停转（需管理员）")
        self.autostart_checkbox.stateChanged.connect(self.autostart_changed)
        self.shutdown_eject_checkbox.stateChanged.connect(self.shutdown_eject_changed)
        self.spindown_patch_checkbox.stateChanged.connect(self.spindown_patch_changed)
        p.addWidget(self.autostart_checkbox)
        p.addWidget(self.shutdown_eject_checkbox)
        p.addWidget(self.spindown_patch_checkbox)
        self.windows_sleep_hint = QLabel("")
        self.windows_sleep_hint.setWordWrap(True)
        self.windows_sleep_hint.setObjectName("MutedLabel")
        p.addWidget(self.windows_sleep_hint)
        self.tray_eject_hint = QLabel(TRAY_SAFE_REMOVE_HINT)
        self.tray_eject_hint.setWordWrap(True)
        self.tray_eject_hint.setObjectName("MutedLabel")
        p.addWidget(self.tray_eject_hint)
        self.service_warning_label = QLabel("")
        self.service_warning_label.setObjectName("Banner")
        self.service_warning_label.setWordWrap(True)
        self.service_warning_label.setVisible(False)
        p.addWidget(self.service_warning_label)
        layout.addWidget(prot)

        maint = QFrame()
        maint.setObjectName("Card")
        g = QVBoxLayout(maint)
        g.setContentsMargins(14, 12, 14, 14)
        gt = QLabel("维护")
        gt.setObjectName("SectionTitle")
        g.addWidget(gt)
        self.reactivate_btn = QPushButton("重新识别全部槽位")
        self.reactivate_btn.setToolTip("让 Windows 重新枚举硬盘柜的全部盘位节点，不是恢复盘内数据。")
        self.reactivate_btn.clicked.connect(self.reactivate_all)
        g.addWidget(self.reactivate_btn)
        brow = QHBoxLayout()
        self.check_update_btn = QPushButton("检查更新")
        self.export_logs_btn = QPushButton("导出 / 上报日志")
        self.check_update_btn.clicked.connect(self.check_update)
        self.export_logs_btn.clicked.connect(self.export_logs)
        brow.addWidget(self.check_update_btn)
        brow.addWidget(self.export_logs_btn)
        brow.addStretch()
        g.addLayout(brow)
        layout.addWidget(maint)
        layout.addStretch()

        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        # Placeholders so older MainWindow bindings that expected toolbar
        # controls on this pane do not AttributeError if still referenced.
        self.refresh_btn = None
        self.health_btn = None
        self.cancel_health_btn = None
        self.health_progress = None
        self.health_progress_label = None
        self.refresh_warning = help_l


class SettingsDialog(QDialog):
    """Modal-style settings overlay; closing it returns to the slot table."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setModal(True)
        self.resize(640, 640)
        self.pane = SettingsPane(self)
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        box.accepted.connect(self.accept)
        close_btn = box.button(QDialogButtonBox.Close)
        if close_btn is not None:
            close_btn.setText("关闭")
        layout = QVBoxLayout(self)
        layout.addWidget(self.pane, 1)
        layout.addWidget(box)

        # Promote pane attributes so MainWindow can bind to the dialog.
        for name in (
            "interval_container", "interval_label", "interval_slider",
            "sleep_timer_container", "sleep_timer_label", "sleep_timer_slider",
            "autostart_checkbox", "shutdown_eject_checkbox", "spindown_patch_checkbox",
            "windows_sleep_hint", "tray_eject_hint", "service_warning_label",
            "check_update_btn", "export_logs_btn", "reactivate_btn", "refresh_warning",
        ):
            setattr(self, name, getattr(self.pane, name))
