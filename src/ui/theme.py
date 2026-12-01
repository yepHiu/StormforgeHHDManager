"""Single coherent dark theme for the disk-protection utility.

Fonts are specified in points; spacing helpers scale with the screen DPI so
hardcoded 11–12 px labels are not left unreadably small on high-DPI displays.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QApplication

# Slate / steel palette — readable, professional, not a game overlay.
BG = "#12151a"
SURFACE = "#1b2028"
SURFACE_ALT = "#222833"
BORDER = "#2c3440"
TEXT = "#e8edf2"
MUTED = "#8b95a3"
ACCENT = "#3d8fd1"
ACCENT_HOVER = "#5aa3dc"
ACCENT_MUTED = "#2a5f8a"
SUCCESS = "#5aa06a"
WARNING = "#d4a017"
DANGER = "#c9705a"
ROW = "#1f252e"
ROW_HOVER = "#262d38"
ROW_SELECTED = "#2a3340"
BANNER_BG = "#3a2e16"
BANNER_TEXT = "#f3d28a"


def dpi_scale(value, widget=None):
    """Scale a CSS-pixel size by the logical DPI (96 = 1.0)."""
    screen = None
    if widget is not None:
        try:
            screen = widget.screen()
        except Exception:
            screen = None
    if screen is None:
        app = QApplication.instance() or QGuiApplication.instance()
        if app is not None:
            screen = app.primaryScreen()
    dpi = 96.0
    if screen is not None:
        try:
            dpi = float(screen.logicalDotsPerInch()) or 96.0
        except Exception:
            dpi = 96.0
    return max(1, int(round(value * (dpi / 96.0))))


def app_font():
    font = QFont("Microsoft YaHei UI")
    font.setStyleHint(QFont.SansSerif)
    font.setPointSize(10)
    return font


def stylesheet():
    return f"""
QMainWindow, QDialog, QWidget#CentralWidget {{
    background-color: {BG};
    color: {TEXT};
    font-family: "Microsoft YaHei UI", "Noto Sans CJK SC", "Segoe UI", sans-serif;
    font-size: 10.5pt;
}}
QWidget {{
    color: {TEXT};
    font-family: "Microsoft YaHei UI", "Noto Sans CJK SC", "Segoe UI", sans-serif;
}}
QLabel {{
    color: {TEXT};
    background: transparent;
}}
QLabel#MutedLabel, QLabel[role="muted"] {{
    color: {MUTED};
    font-size: 9.5pt;
}}
QLabel#SectionTitle {{
    color: {TEXT};
    font-size: 12pt;
    font-weight: 600;
}}
QLabel#DiskTitle {{
    color: {TEXT};
    font-size: 16pt;
    font-weight: 600;
}}
QLabel#Banner {{
    background-color: {BANNER_BG};
    color: {BANNER_TEXT};
    font-size: 10.5pt;
    font-weight: 600;
    padding: 8px 12px;
    border: 1px solid {WARNING};
    border-radius: 4px;
}}
QLabel#StatusLine {{
    color: {MUTED};
    font-size: 9.5pt;
    padding: 4px 2px;
}}
QListWidget {{
    background-color: {SURFACE};
    border: none;
    outline: none;
    padding: 0px;
}}
QListWidget::item {{
    background-color: {ROW};
    border: 1px solid {BORDER};
    border-radius: 6px;
    margin: 3px 8px;
    padding: 0px;
}}
QListWidget::item:selected {{
    background-color: {ROW_SELECTED};
    border: 1px solid {ACCENT};
}}
QListWidget::item:hover {{
    background-color: {ROW_HOVER};
}}
QPushButton {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 6px 12px;
    font-size: 10.5pt;
}}
QPushButton:hover {{
    background-color: {ROW_HOVER};
    border-color: {ACCENT};
}}
QPushButton:disabled {{
    color: #66707a;
    background-color: {SURFACE};
    border-color: {BORDER};
}}
QPushButton#PrimaryButton {{
    background-color: {ACCENT};
    color: #0e141b;
    border: none;
    font-weight: 600;
}}
QPushButton#PrimaryButton:hover {{
    background-color: {ACCENT_HOVER};
}}
QPushButton#DangerButton {{
    background-color: {DANGER};
    color: #1a1010;
    border: none;
    font-weight: 600;
}}
QPushButton#WarningButton {{
    background-color: {WARNING};
    color: #1a1408;
    border: none;
    font-weight: 600;
}}
QPushButton#WarningButton:hover {{
    background-color: #e0b020;
}}
QPushButton#WarningButton:disabled {{
    background-color: #6b5a1e;
    color: #c8c8c8;
}}
QTabWidget::pane {{
    border: 1px solid {BORDER};
    background: {BG};
    top: -1px;
}}
QTabBar::tab {{
    background: {SURFACE};
    color: {MUTED};
    padding: 8px 18px;
    border: 1px solid {BORDER};
    border-bottom: none;
    margin-right: 2px;
    font-size: 10.5pt;
}}
QTabBar::tab:selected {{
    background: {BG};
    color: {TEXT};
    border-bottom: 1px solid {BG};
    font-weight: 600;
}}
QTabBar::tab:hover {{
    color: {TEXT};
}}
QTableWidget {{
    background-color: {SURFACE};
    alternate-background-color: {SURFACE_ALT};
    gridline-color: {BORDER};
    border: 1px solid {BORDER};
    color: {TEXT};
    font-size: 10pt;
}}
QTableWidget::item:selected {{
    background-color: {ACCENT_MUTED};
    color: {TEXT};
}}
QHeaderView::section {{
    background-color: {SURFACE_ALT};
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid {BORDER};
    padding: 6px 8px;
    font-size: 9.5pt;
    font-weight: 600;
}}
QSlider::groove:horizontal {{
    border: 1px solid {BORDER};
    height: 6px;
    background: {SURFACE};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {ACCENT};
    border: none;
    width: 16px;
    height: 16px;
    margin: -6px 0;
    border-radius: 8px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT_MUTED};
    border-radius: 3px;
}}
QCheckBox {{
    color: {TEXT};
    font-size: 10.5pt;
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 2px solid {MUTED};
    background: {SURFACE};
}}
QCheckBox::indicator:checked {{
    background: {ACCENT};
    border-color: {ACCENT_HOVER};
}}
QCheckBox:disabled {{
    color: #66707a;
}}
QCheckBox::indicator:disabled {{
    background: {SURFACE};
    border-color: {BORDER};
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #3a4350;
    border-radius: 4px;
    min-height: 32px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QMenu {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QMenu::item {{
    padding: 7px 22px;
}}
QMenu::item:selected {{
    background-color: {ACCENT_MUTED};
    color: {TEXT};
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 4px 8px;
}}
QMessageBox {{
    background-color: {SURFACE};
}}
QMessageBox QLabel {{
    color: {TEXT};
}}
QProgressBar {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 4px;
    text-align: center;
    color: {TEXT};
    height: 18px;
}}
QProgressBar::chunk {{
    background: {ACCENT};
    border-radius: 3px;
}}
QFrame#Card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
}}
QFrame#SidebarFrame {{
    background-color: {SURFACE};
    border-right: 1px solid {BORDER};
}}
QTextEdit {{
    background: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    font-size: 10.5pt;
}}

QTableWidget#SlotTable {{
    background-color: {SURFACE};
    alternate-background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    gridline-color: transparent;
    font-size: 10.5pt;
}}
QTableWidget#SlotTable::item {{
    padding: 4px 8px;
    border: none;
}}
QTableWidget#SlotTable::item:selected {{
    background-color: #243044;
    color: {TEXT};
}}
QHeaderView#SlotHeader::section {{
    background-color: {SURFACE};
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 8px 10px;
    font-size: 9.5pt;
    font-weight: 600;
}}
QFrame#InspectorCard {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
}}
QLabel#Chip {{
    background-color: #2a3340;
    color: {TEXT};
    border-radius: 11px;
    padding: 2px 10px;
    font-size: 9pt;
}}
QLabel#Chip[kind="ok"] {{
    color: {SUCCESS};
    background-color: #1c2a22;
}}
QLabel#Chip[kind="warn"] {{
    color: {WARNING};
    background-color: #2f2716;
}}
QLabel#Chip[kind="sleep"] {{
    color: {ACCENT};
    background-color: #1a2733;
}}
QLabel#ManageBadge, QLabel#StatusBadge {{
    border-radius: 11px;
    padding: 2px 10px;
    font-size: 9pt;
    font-weight: 600;
    qproperty-alignment: AlignCenter;
}}
QLabel#ManageBadge[kind="managed"] {{
    color: {ACCENT};
    background-color: #1a2733;
}}
QLabel#ManageBadge[kind="unmanaged"] {{
    color: {WARNING};
    background-color: #2f2716;
}}
QLabel#ManageBadge[kind="internal"], QLabel#ManageBadge[kind="none"], QLabel#ManageBadge[kind="history"] {{
    color: {MUTED};
    background: transparent;
}}
QLabel#StatusBadge[kind="健康"] {{ color: {SUCCESS}; background: transparent; font-weight: 600; }}
QLabel#StatusBadge[kind="休眠"] {{ color: {ACCENT}; background: transparent; font-weight: 600; }}
QLabel#StatusBadge[kind="槽位未识别"], QLabel#StatusBadge[kind="警告"], QLabel#StatusBadge[kind="异常"] {{
    color: {WARNING}; background: transparent; font-weight: 600;
}}
QLabel#StatusBadge[kind="未检测"], QLabel#StatusBadge[kind="不管理"], QLabel#StatusBadge[kind="检测中"] {{
    color: {MUTED}; background: transparent;
}}
QPushButton#RowAction {{
    padding: 3px 12px;
    min-width: 64px;
    font-size: 9.5pt;
}}
QLabel#ToolbarHint {{
    color: {MUTED};
    font-size: 9.5pt;
    padding: 0 10px;
}}
QLabel#UnmanagedHint {{
    color: {WARNING};
    font-size: 10pt;
    font-weight: 600;
    padding: 0 8px;
}}
QPushButton#SettingsButton {{
    min-width: 64px;
    padding: 6px 14px;
}}
QTableWidget#SmartTable {{
    background-color: transparent;
    alternate-background-color: #1a1f27;
    border: 1px solid {BORDER};
    border-radius: 6px;
    gridline-color: transparent;
    font-size: 9.5pt;
}}
"""


def apply_theme(target):
    target.setStyleSheet(stylesheet())
    app = QApplication.instance()
    if app is not None:
        app.setStyle("Fusion")
        app.setFont(app_font())
        # Fusion + palette keeps native widgets consistent with the sheet.
        pal = app.palette()
        from PySide6.QtGui import QColor, QPalette
        pal.setColor(QPalette.Window, QColor(BG))
        pal.setColor(QPalette.WindowText, QColor(TEXT))
        pal.setColor(QPalette.Base, QColor(SURFACE))
        pal.setColor(QPalette.AlternateBase, QColor(SURFACE_ALT))
        pal.setColor(QPalette.Text, QColor(TEXT))
        pal.setColor(QPalette.Button, QColor(SURFACE_ALT))
        pal.setColor(QPalette.ButtonText, QColor(TEXT))
        pal.setColor(QPalette.Highlight, QColor(ACCENT))
        pal.setColor(QPalette.HighlightedText, QColor("#0e141b"))
        pal.setColor(QPalette.ToolTipBase, QColor(SURFACE_ALT))
        pal.setColor(QPalette.ToolTipText, QColor(TEXT))
        app.setPalette(pal)
