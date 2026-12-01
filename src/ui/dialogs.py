"""Dialogs and helper threads extracted from the main window."""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit,
    QFileDialog, QMessageBox, QApplication, QWidget, QCheckBox, QInputDialog,
)
from PySide6.QtCore import Qt, Signal, QThread
import logging
import os
import threading
import zipfile
import shutil
import requests

from src.utils.paths import get_resource_path
from src.utils.log_reporter import LogReporter, load_report_server_config


class UpdateCheckThread(QThread):
    """后台线程检查 Gitee 更新"""
    finished_signal = Signal(dict) # Returns a dict with update info

    def __init__(self, current_version):
        super().__init__()
        self.current_version = current_version.lower().lstrip('v')
        self.repo_url = "https://gitee.com/api/v5/repos/stormforge/JiFengZhiHDDManager/releases/latest"

    def run(self):
        try:
            response = requests.get(self.repo_url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                latest_tag = data.get("tag_name", "v0.0.0").lower().lstrip('v')
                
                # Simple version comparison
                is_newer = self.compare_versions(latest_tag, self.current_version) > 0
                
                self.finished_signal.emit({
                    "success": True,
                    "is_newer": is_newer,
                    "latest_version": data.get("tag_name"),
                    "changelog": data.get("body", "无更新日志"),
                    "download_url": data.get("html_url")
                })
            else:
                self.finished_signal.emit({"success": False, "error": f"API Error: {response.status_code}"})
        except Exception as e:
            logging.error(f"检查更新失败: {e}")
            self.finished_signal.emit({"success": False, "error": str(e)})

    def compare_versions(self, v1, v2):
        """Compare two version strings like 1.3.33 and 1.3.32"""
        try:
            parts1 = [int(p) for p in v1.split('.')]
            parts2 = [int(p) for p in v2.split('.')]
            
            # Pad with zeros
            max_len = max(len(parts1), len(parts2))
            parts1.extend([0] * (max_len - len(parts1)))
            parts2.extend([0] * (max_len - len(parts2)))
            
            for i in range(max_len):
                if parts1[i] > parts2[i]:
                    return 1
                if parts1[i] < parts2[i]:
                    return -1
            return 0
        except Exception:
            return 0

class ListHandler(logging.Handler):
    def __init__(self, log_list=None):
        super().__init__()
        self.records = log_list if log_list is not None else []

    def emit(self, record):
        try:
            msg = self.format(record)
            self.records.append(msg)
        except Exception:
            pass

class LogDialog(QDialog):
    def __init__(self, logs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设备扫描与恢复日志")
        self.resize(700, 500)
        layout = QVBoxLayout(self)
        
        info_label = QLabel("如果设备未能成功恢复，请查看以下日志寻找原因：")
        layout.addWidget(info_label)
        
        self.text_edit = QTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlainText("\n".join(logs))
        self.text_edit.setStyleSheet("font-family: Consolas, monospace; font-size: 10pt;")
        layout.addWidget(self.text_edit)
        
        btn_layout = QHBoxLayout()
        copy_btn = QPushButton("复制日志")
        copy_btn.clicked.connect(self.copy_logs)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(copy_btn)
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)
        
    def copy_logs(self):
        clipboard = QApplication.clipboard()
        clipboard.setText(self.text_edit.toPlainText())
        QMessageBox.information(self, "提示", "日志已复制到剪贴板")

class SlotHistoryDialog(QDialog):
    """历史槽位：白名单补种/更早日期的槽位记录，可逐个恢复或清除。"""

    def __init__(self, rows, on_restore, on_remove, parent=None):
        super().__init__(parent)
        self.setWindowTitle("历史槽位")
        self.resize(680, 460)
        self.setStyleSheet("background-color:#1e1e1e; color:#ffffff;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        hint = QLabel(
            "以下槽位当前未被识别（多为白名单历史记录）。\n"
            "「恢复槽位」= 让 Windows 重新枚举该盘位的设备节点（不是恢复盘内数据）；"
            "「清除记录」= 把它从历史中移除。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#aaaaaa; font-size:12px; padding-bottom:8px;")
        layout.addWidget(hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(8)
        for row in rows:
            line = QHBoxLayout()
            enclosure = (row.get("slot_enclosure") or "硬盘柜").replace("DISK&", "")
            label = QLabel("{} · {} · 上次 {}".format(
                enclosure, row.get("serial") or "?", row.get("model") or "未知"))
            label.setToolTip(row.get("slot_id") or "")
            label.setStyleSheet("color:#dddddd; font-size:13px;")
            restore_btn = QPushButton("恢复槽位")
            restore_btn.setFixedSize(96, 30)
            restore_btn.setStyleSheet(
                "QPushButton { background:#ffb300; color:#1a1a1a; border:none;"
                " border-radius:4px; font-weight:bold; font-size:12px; }")
            remove_btn = QPushButton("清除记录")
            remove_btn.setFixedSize(84, 30)
            remove_btn.setStyleSheet(
                "QPushButton { background:#333333; color:#dddddd; border:1px solid #555;"
                " border-radius:4px; font-size:12px; }")
            restore_btn.clicked.connect(lambda *_, r=row: on_restore(r))
            remove_btn.clicked.connect(lambda *_, r=row, b=remove_btn:
                                       (on_remove(r), b.setEnabled(False)))
            line.addWidget(label, 1)
            line.addWidget(restore_btn, 0)
            line.addWidget(remove_btn, 0)
            content_layout.addLayout(line)
        content_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        close_btn = QPushButton("关闭")
        close_btn.setFixedHeight(34)
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)


class ReportDialog(QDialog):
    _upload_finished = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("错误报告与分析")
        self.resize(700, 600)
        self.setStyleSheet("""
            QDialog { background-color: #1a1a1a; color: #ffffff; }
            QLabel { color: #ffffff; font-size: 14px; }
            QPushButton { background-color: #333333; color: white; border: 1px solid #555; padding: 6px 12px; border-radius: 4px; }
            QPushButton:hover { background-color: #444444; }
            QTextEdit { background-color: #262626; color: #dddddd; border: 1px solid #3d3d3d; font-family: Consolas; font-size: 12px; }
            QCheckBox { color: #aaaaaa; }
        """)
        
        self.reporter = LogReporter()
        self.config_manager = parent.config_manager if parent else ConfigManager()
        self.report_config = self.config_manager.get_report_config()
        self.app_version = getattr(parent, "version", None) or "1.3.74"
        self._server_cfg = load_report_server_config()
        self._upload_finished.connect(self._on_upload_finished)
        
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)
        
        # 1. Header
        header = QLabel("自动日志分析结果")
        header.setStyleSheet("font-weight: bold; color: #76b900; font-size: 16px;")
        layout.addWidget(header)
        
        # 2. Analysis Text
        self.analysis_text = QTextEdit()
        self.analysis_text.setReadOnly(True)
        layout.addWidget(self.analysis_text)
        
        # Load analysis immediately
        self.load_analysis()
        
        # 3. Settings
        # 自动上传未启用：一键上传已覆盖人工反馈场景，避免误传
        # （报告服务器地址/密钥由程序目录 report_server.json 提供，如需自动上传可在此开启）

        # 4. Actions
        btn_layout = QHBoxLayout()
        
        self.export_btn = QPushButton("仅导出到本地...")
        self.export_btn.clicked.connect(self.do_export)
        
        self.send_btn = QPushButton("一键上传服务器 (推荐)")
        self.send_btn.setStyleSheet("background-color: #76b900; color: black; font-weight: bold; border: none;")
        self.send_btn.clicked.connect(self.do_upload_report)
        
        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.accept)
        
        btn_layout.addWidget(self.export_btn)
        btn_layout.addStretch()
        btn_layout.addWidget(self.send_btn)
        btn_layout.addWidget(self.close_btn)
        layout.addLayout(btn_layout)
        
    def load_analysis(self):
        issues = self.reporter.analyze_logs()
        if not issues:
            self.analysis_text.setPlainText("未发现明显的错误日志。")
        else:
            self.analysis_text.setPlainText("\n\n".join(issues))
            
    def do_export(self):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"JiFengZhi_Logs_{timestamp}.zip"
        
        file_path, _ = QFileDialog.getSaveFileName(
            self, "导出错误日志", 
            os.path.join(os.path.expanduser("~"), "Desktop", default_name),
            "Zip Files (*.zip)"
        )
        
        if file_path:
            zip_path = self.reporter.pack_logs()
            if zip_path:
                shutil.copy2(zip_path, file_path)
                QMessageBox.information(self, "导出成功", f"日志已保存至:\n{file_path}")
                try:
                    subprocess.Popen(f'explorer /select,"{file_path}"')
                except:
                    pass
            else:
                QMessageBox.critical(self, "导出失败", "无法创建日志包")
        
    def do_upload_report(self):
        """一键上传：打包日志 → POST 到云主机固定目录。"""
        if not self._server_cfg:
            QMessageBox.warning(
                self, "未配置报告服务器",
                "程序目录下缺少 report_server.json（云端地址与密钥）。\n"
                "请改用「仅导出到本地」保存日志包。",
            )
            return
        dialog = QInputDialog(self)
        dialog.setWindowTitle("上传日志报告")
        dialog.setLabelText("请简单描述遇到的问题（可留空）：")
        dialog.setOption(QInputDialog.UsePlainTextEditForTextInput, True)
        dialog.setOkButtonText("上传")
        dialog.setCancelButtonText("取消")
        dialog.setStyleSheet("""
            QInputDialog { background-color: #1a1a1a; color: #ffffff; }
            QLabel { color: #ffffff; }
            QPlainTextEdit, QTextEdit, QLineEdit {
                background-color: #262626; color: #ffffff;
                border: 1px solid #555555; border-radius: 4px;
                padding: 8px; font-size: 14px;
                selection-background-color: #9147ff;
                selection-color: #ffffff;
            }
        """)
        dialog.resize(520, 280)
        if dialog.exec() != QDialog.Accepted:
            return
        desc = dialog.textValue().strip()[:500]

        self.send_btn.setEnabled(False)
        self.send_btn.setText("正在上传...")
        self.status_hint = desc
        QApplication.processEvents()

        threading.Thread(
            target=self._upload_worker,
            args=(desc, self.app_version),
            daemon=True,
        ).start()

    def _upload_worker(self, description, version):
        try:
            ok, msg = self.reporter.send_report(
                description=description, version=version
            )
            result = {"ok": ok, "msg": msg}
        except Exception as e:
            logging.error(f"上传日志异常: {e}")
            result = {"ok": False, "msg": str(e)}
        self._upload_finished.emit(result)

    def _on_upload_finished(self, result):
        self.send_btn.setEnabled(True)
        self.send_btn.setText("一键上传服务器 (推荐)")

        if result.get("ok"):
            QMessageBox.information(
                self, "上传成功",
                "日志已上传成功，可用于排查问题。\n请将问题发生的时间和操作步骤告知技术支持。"
            )
            self.accept()
        else:
            box = QMessageBox(self)
            box.setWindowTitle("上传失败")
            box.setText(
                f"上传失败：{result.get('msg')}\n\n"
                "可以改用「仅导出到本地」保存日志包，稍后重试上传。"
            )
            save_btn = box.addButton("导出到本地", QMessageBox.ActionRole)
            box.addButton("关闭", QMessageBox.AcceptRole)
            box.exec()
            if box.clickedButton() == save_btn:
                self.do_export()
            
    def accept(self):
        # Save checkbox state if it existed
        # self.config_manager.set_report_config(self.auto_report_cb.isChecked())
        super().accept()
