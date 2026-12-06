#!/usr/bin/env python3
"""LogoAnywhere — 桌面标志管理器（系统托盘应用）。

隐蔽地常驻 Plasma 任务栏托盘，提供:
  更换 Logo 图片（全自动去底+智能矢量化）/ 调整位置 / 锁定与解锁 /
  透明度 / 恢复默认 / 开机自启 / 修复桌面部件。

所有实际操作由 engine.py（ops 层 venv python）以受控子进程完成:
内存上限 + 超时双保险；锁定态下的写操作自动「临时解锁→操作→回锁」。
"""
import json
import signal
import sys
from pathlib import Path

from PyQt6.QtCore import QLockFile, QProcess, QTimer
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
)

HERE = Path(__file__).resolve().parent
ENGINE = HERE / "engine.py"
VENV_PY = Path.home() / "ops/scripts/desktop-logo/.venv/bin/python"
TRAY_ICON = HERE / "assets" / "mz-studio-mark-transparent.png"
AUTOSTART = Path.home() / ".config" / "autostart" / "logoanywhere.desktop"
GUARD_KB = 1_500_000
ENGINE_TIMEOUT_MS = 240_000

AUTOSTART_CONTENT = f"""[Desktop Entry]
Type=Application
Name=LogoAnywhere 桌面标志
Exec=/usr/bin/python3 {HERE / "logoanywhere.py"}
Icon=logoanywhere
X-KDE-autostart-after=panel
"""


def log(msg):
    print(msg, file=sys.stderr, flush=True)


class EngineCall:
    """带超时与内存上限的引擎子进程调用（QProcess 异步，不卡界面）。"""

    def __init__(self, args, on_done, on_error):
        self.on_done = on_done
        self.on_error = on_error
        self.proc = QProcess()
        self.proc.finished.connect(self._finished)
        cmdline = (
            f'ulimit -v {GUARD_KB}; exec "{VENV_PY}" "{ENGINE}" ' + " ".join(args)
        )
        self.proc.start("/bin/bash", ["-c", cmdline])
        QTimer.singleShot(ENGINE_TIMEOUT_MS, self._timeout)

    def _finished(self, code, _status):
        stdout = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        stderr = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")
        if stderr.strip():
            log("[engine stderr] " + stderr.strip()[-500:])
        try:
            result = json.loads(stdout.strip().splitlines()[-1])
        except Exception:
            result = {"ok": False, "error": f"引擎输出异常(code={code}): {stdout[-200:]}"}
        if result.get("ok"):
            self.on_done(result)
        else:
            self.on_error(result.get("error", "未知错误"))

    def _timeout(self):
        if self.proc.state() != self.proc.ProcessState.NotRunning:
            self.proc.kill()
            self.on_error("引擎超时，已终止（桌面标志保持原样）")


class TrayApp:
    def __init__(self, app):
        self.app = app
        self.busy = False
        self.tray = QSystemTrayIcon(QIcon(str(TRAY_ICON)))
        self.tray.setToolTip("LogoAnywhere 桌面标志")
        self.menu = QMenu()
        self._build_menu()
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._on_activated)
        self.tray.show()

    # ---------- 菜单 ----------

    def _build_menu(self):
        m = self.menu
        m.clear()
        self.act_replace = QAction("更换 Logo 图片…", m)
        self.act_replace.triggered.connect(self.replace_image)
        m.addAction(self.act_replace)
        self.submenus = []

        self.act_adjust = QAction("调整位置/大小（解锁后自己拖动）", m)
        self.act_adjust.triggered.connect(self.start_adjust)
        m.addAction(self.act_adjust)

        self.act_lock = QAction("锁定桌面标志", m)
        self.act_lock.triggered.connect(self.lock)
        m.addAction(self.act_lock)

        pos_menu = m.addMenu("位置（无需解锁）")
        for label, mode in (("水平居中", "h"), ("垂直居中", "v"), ("屏幕正中", "both")):
            act = QAction(label, pos_menu)
            act.triggered.connect(lambda _=False, md=mode: self.center(md))
            pos_menu.addAction(act)
        self.submenus = [pos_menu]

        opacity_menu = m.addMenu("透明度")
        for label, val in (("100%", 1.0), ("85%", 0.85), ("70%", 0.7)):
            act = QAction(label, opacity_menu)
            act.triggered.connect(lambda _=False, v=val: self.set_opacity(v))
            opacity_menu.addAction(act)
        self.submenus.append(opacity_menu)

        self.act_reset = QAction("恢复默认标志（MZ 星轨）", m)
        self.act_reset.triggered.connect(self.reset_image)
        m.addAction(self.act_reset)

        self.act_autostart = QAction("开机自启", m)
        self.act_autostart.setCheckable(True)
        self.act_autostart.setChecked(AUTOSTART.exists())
        self.act_autostart.toggled.connect(self.toggle_autostart)
        m.addAction(self.act_autostart)

        self.act_repair = QAction("修复/安装桌面部件", m)
        self.act_repair.triggered.connect(self.repair_widget)
        m.addAction(self.act_repair)

        m.addSeparator()
        act_quit = QAction("退出", m)
        act_quit.triggered.connect(self.quit)
        m.addAction(act_quit)
        self.actions = [
            self.act_replace, self.act_adjust, self.act_lock,
            self.act_reset, self.act_autostart, self.act_repair,
        ]

    def set_busy(self, busy, hint=""):
        self.busy = busy
        for a in self.actions:
            a.setEnabled(not busy)
        for sm in self.submenus:
            sm.setEnabled(not busy)
        self.tray.setToolTip("LogoAnywhere 桌面标志" + (f"（{hint}）" if hint else ""))

    # ---------- 动作 ----------

    def _run(self, args, done=None, success_msg="完成"):
        if self.busy:
            self.tray.showMessage("LogoAnywhere", "上一个操作还在处理中，请稍候",
                                  QSystemTrayIcon.MessageIcon.Information, 3000)
            return
        self.set_busy(True, "处理中")
        self._pending_done = done
        self._pending_msg = success_msg
        try:
            self.current = EngineCall(args, self._engine_ok, self._engine_err)
        except Exception as e:  # 引擎子进程创建失败也要给出可见反馈
            self.set_busy(False)
            self.tray.showMessage("LogoAnywhere 出错", f"启动操作失败: {e}",
                                  QSystemTrayIcon.MessageIcon.Critical, 8000)

    def _engine_ok(self, result):
        self.set_busy(False)
        note = result.get("note", "")
        extra = f"\n{note}" if note else ""
        self.tray.showMessage("LogoAnywhere", self._pending_msg + extra,
                              QSystemTrayIcon.MessageIcon.Information, 5000)
        if self._pending_done:
            self._pending_done(result)

    def _engine_err(self, error):
        self.set_busy(False)
        self.tray.showMessage("LogoAnywhere 出错", error,
                              QSystemTrayIcon.MessageIcon.Critical, 8000)

    def replace_image(self):
        path, _ = QFileDialog.getOpenFileName(
            None, "选择 Logo 图片（纯色底会自动去除）",
            str(Path.home()), "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.svg);;所有文件 (*)")
        if not path:
            return
        self._run(["apply-image", path], success_msg="标志已更换")

    def start_adjust(self):
        def done(_):
            self.tray.showMessage(
                "LogoAnywhere", "桌面已解锁并进入编辑模式：\n"
                "现在请用鼠标直接拖动桌面上的标志到想要的位置（拖角可调大小），"
                "完成后回托盘点「锁定桌面标志」。注意：本程序不会替你挪动标志。",
                QSystemTrayIcon.MessageIcon.Information, 15000)
        self._run(["start-adjust"], done=done, success_msg="进入调整模式")

    def lock(self):
        self._run(["lock"], success_msg="桌面标志已锁定焊死")

    def set_opacity(self, v):
        self._run(["set-opacity", str(v)], success_msg=f"透明度已调至 {int(v * 100)}%")

    def reset_image(self):
        self._run(["reset-image"], success_msg="已恢复默认标志")

    def center(self, mode):
        labels = {"h": "已水平居中", "v": "已垂直居中", "both": "已放置到屏幕正中"}
        self._run(["center-logo", mode], success_msg=labels.get(mode, "已居中"))

    def repair_widget(self):
        self._run(["install-widget"], success_msg="桌面部件已修复")

    def toggle_autostart(self, checked):
        try:
            if checked:
                AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
                AUTOSTART.write_text(AUTOSTART_CONTENT, encoding="utf-8")
            else:
                AUTOSTART.unlink(missing_ok=True)
        except OSError as e:
            self.act_autostart.setChecked(not checked)
            self.tray.showMessage("LogoAnywhere 出错", f"自启动设置失败: {e}",
                                  QSystemTrayIcon.MessageIcon.Critical, 6000)

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.tray.contextMenu().popup(self.tray.geometry().center())

    def quit(self):
        self.tray.hide()
        self.app.quit()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("LogoAnywhere")
    app.setWindowIcon(QIcon(str(TRAY_ICON)))
    lock = QLockFile(str(Path.home() / ".cache" / "logoanywhere.lock"))
    if not lock.tryLock():
        sys.exit(0)  # 已有实例在运行，静默退出
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "LogoAnywhere", "系统托盘不可用（需要 KDE Plasma 桌面）。")
        sys.exit(1)
    app.setQuitOnLastWindowClosed(False)
    TrayApp(app)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
