# LogoAnywhere — 桌面标志管理器

在 KDE Plasma 桌面上放置一块**任意位置、任意大小、永不模糊**的工作室标志，
并把「换图 / 调位置 / 锁定」藏进任务栏托盘角标里。面向正常用户设计：
所有处理自动完成，不需要懂命令行。

## 功能

| 托盘菜单 | 作用 |
| --- | --- |
| 更换 Logo 图片… | 选一张图 → 自动去纯色底 → 扁平图形自动矢量化（放大永不糊）→ 实时换上桌面 |
| 调整位置/大小（解锁） | 自动解锁并进入编辑模式，拖动标志调好 |
| 锁定桌面标志 | 焊死：编辑模式入口消失，误拖误删不可能发生 |
| 透明度 | 100% / 85% / 70% 实时调节 |
| 恢复默认标志 | 换回自带 MZ 星轨矢量标志 |
| 开机自启 | 开关机自动常驻托盘 |
| 修复/安装桌面部件 | 换机或误删后一键重建标志部件 |

锁定使用 KDE 官方 Kiosk 机制（`unlockedDesktop=false`），换图等写操作
由应用自动「临时解锁 → 操作 → 回锁」，桌面会闪黑两次属正常现象。

## 安装 / 运行

```bash
cd ~/dev/logoanywhere
./install.sh            # 一键安装（图标、应用菜单、依赖校验）
python3 logoanywhere.py # 启动（或从应用菜单点 LogoAnywhere）
./install.sh --autostart  # 顺便启用开机自启（也可在托盘菜单里勾选）
```

依赖：系统包 `python3-pyqt6`（已装）、`qdbus6`；图像引擎沿用
`~/ops/scripts/desktop-logo/.venv`（Pillow / numpy / potracer）。

## 架构

```
logoanywhere.py  托盘 GUI（系统 python + PyQt6，QProcess 异步调引擎）
engine.py        引擎 CLI（ops venv python 运行）：智能换图 / 锁定管理 / 部件控制
                 └─ 子进程复用 ops/scripts/desktop-logo 流水线
                    make-transparent.py（unmix 去底）
                    vectorize-logo.py（potrace 矢量化）
assets/          托盘图标与默认标志
```

数据落点：处理结果缓存于 `~/data/media/branding/logoanywhere/`（按源文件
哈希命名，重复选择同一张图秒生效）。

## 安全机制（历史事故防复发）

- 引擎所有子进程带 `ulimit -v 1.5GB` 内存上限 + 240 秒超时，最坏只废子进程。
- Kiosk 锁定态下 Plasma 拒绝一切部件写入——引擎自动走
  「临时解锁 → 写入 → 回锁」，绝不绕过或破坏锁定。
- 部件包同步后必须清 `~/.cache/plasmashell/qmlcache` 再重启 shell
  （由 `install-widget` 流程处理），否则会加载旧 QML。

## 解锁桌面（手动）

托盘菜单「调整位置/大小」即自动解锁；或终端运行
`~/ops/scripts/desktop-logo/unlock-desktop.sh`。
锁定回 `lock-desktop.sh` 或托盘菜单「锁定桌面标志」。
