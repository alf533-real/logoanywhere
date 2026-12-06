# LogoAnywhere

<p align="center">
  <img src="assets/mz-studio-mark-transparent.png" width="180" alt="LogoAnywhere 默认标志">
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: PolyForm NC-1.0.0" src="https://img.shields.io/badge/License-PolyForm_NC--1.0.0-8a4bbb"></a>
  <img alt="Platform: KDE Plasma 6" src="https://img.shields.io/badge/%E5%B9%B3%E5%8F%B0-KDE_Plasma_6-1d99f3">
  <a href="https://mzlabs.tech"><img alt="出品: MZ Labs" src="https://img.shields.io/badge/%E5%87%BA%E5%93%81-MZ_Labs-2a7fff"></a>
</p>

**MZ Labs 出品** · 官网 [mzlabs.tech](https://mzlabs.tech)

**KDE Plasma 桌面标志管理器** —— 把任意图片变成桌面上的透明装饰标志：
随意摆放、任意缩放（自动矢量化，放大永不模糊）、一键锁定防误碰。
所有入口隐蔽地藏在任务栏托盘角标里，纯装饰、不干扰任何操作。

> 🌐 面向 KDE Plasma 6（Linux / Wayland）。macOS / Windows 版本在规划中。

---

## 功能

| 托盘菜单 | 作用 |
| --- | --- |
| 更换 Logo 图片… | 选一张图 → 自动去纯色底 → 扁平图形自动矢量化 → 实时换上桌面 |
| 调整位置/大小（解锁后自己拖动） | 解锁桌面并进入编辑模式，用鼠标拖动标志 |
| 锁定桌面标志 | 焊死：编辑模式入口消失，误拖误删不可能发生 |
| 位置（无需解锁） | 水平居中 / 垂直居中 / 屏幕正中，一键精确对齐 |
| 透明度 | 100% / 85% / 70% 实时调节 |
| 恢复默认标志 | 换回自带默认标志 |
| 开机自启 | 开机自动常驻托盘 |
| 修复/安装桌面部件 | 换机或误删后一键重建标志部件 |

## 系统要求

**核心前提：本产品是 KDE Plasma 部件管理器，需要 KDE Plasma 6 桌面环境。**

| 发行版 | Plasma 版本 | 适配状态 |
|---|---|---|
| KDE neon | 6（最新） | ✅ 完全适配 |
| Fedora 40+ / Kinoite | 6 | ✅ 适配（Kinoite 需叠层安装 PyQt6） |
| Arch / Manjaro / EndeavourOS | 6（滚动） | ✅ 完全适配 |
| openSUSE Tumbleweed | 6 | ✅ 完全适配 |
| Debian 13 (trixie) | 6.3 | ✅ 完全适配 |
| Kubuntu 24.10+ / 25.x | 6 | ✅ 完全适配 |
| Nobara / Bazzite | 6 | ✅ 适配 |
| Kubuntu 24.04 LTS / Debian 12 | Plasma 5 | ❌ 不支持（部件需要 Plasma 6 API） |
| GNOME / XFCE 等非 KDE 桌面 | — | ❌ 不适用（产品基于 Plasma 部件系统） |
| Void / Artix（非 systemd） | 6 可装 | ⚠️ 需自行适配重启逻辑 |

其他维度：

- **架构**：x86_64 / ARM64（依赖均有预编译包）；更小众架构需自行编译
- **显示协议**：Wayland ✅ / X11 ✅
- **Python**：3.10+（实测 3.14）
- **系统组件**：systemd（用户级服务重启）、`qdbus6` / `qdbus-qt6` / `qdbus` 任一

跨发行版细节已内置处理：外部工具按 PATH 多候选自动查找（不同发行版
二进制命名差异）；缺 PyQt6 或 venv 组件时，`install.sh` 会按你的发行版
给出对应的安装命令。

## 安装

```bash
git clone https://github.com/alf533-real/logoanywhere.git
cd logoanywhere
./install.sh             # 自动创建 .venv、装依赖、装图标和应用菜单
python3 logoanywhere.py  # 启动（或从应用菜单点 LogoAnywhere）
```

系统依赖：KDE Plasma 6 桌面、`python3-pyqt6`、`qdbus6`（Plasma 自带）。

## 使用方式

1. 启动后任务栏托盘出现紫色标志角标（Plasma 默认把新图标收在托盘隐藏区，
   点小箭头可见；想常驻显示可在「配置系统托盘 → 条目」中改为总是显示）。
2. 「更换 Logo 图片」：白色/纯色底自动去除（色彩分离算法，边缘无白晕）；
   扁平双色图形自动矢量化为 SVG，**放大任意倍边缘锋利**。
3. 「锁定桌面标志」使用 KDE 官方 Kiosk 机制（`unlockedDesktop=false`），
   锁定后编辑模式入口消失，防误碰；锁定态下的换图/居中/透明度操作由
   应用自动「临时解锁 → 操作 → 回锁」，桌面会闪黑两次属正常现象。

## 可选：矢量化插件

出于许可证兼容性，矢量化（位图 → SVG）**不随本仓库分发**：其依赖
`potracer`/potrace 为 GPL 协议，与本仓库的 PolyForm Noncommercial 不兼容。

- 不装插件：一切功能可用，大图输出高清透明 PNG（已足够日常使用）。
- 想要自动矢量化：自行安装 GPL 组件并放置插件（自担许可证义务）：

```bash
./install.sh --vectorize                 # 安装 potracer 到 venv
mkdir -p ~/.local/share/logoanywhere/plugins
# 将一份基于 potracer 的 vectorize-logo.py 放入上述插件目录
```

插件缺失时应用自动回退 PNG 并给出提示，不影响其他功能。

## 架构

```
logoanywhere.py  托盘 GUI（系统 python + PyQt6，QProcess 异步调引擎）
engine.py        引擎 CLI（项目 .venv 运行）：智能换图 / Kiosk 锁定管理 /
                 几何居中（停 shell 直改 appletsrc，无需解锁）/ 部件控制
engine/          去底流水线（make-transparent.py，色彩分离算法）
plasmoid/        自定义 Plasma 部件包（org.mzlabs.desktoplogo，纯图片显示）
assets/          默认标志与图标源
```

设计要点（踩坑换来的）：

- **锁定态写保护**：Kiosk 锁定下 Plasma 拒绝一切部件读写；引擎自动走
  「临时解锁 → 写入 → 回锁」，绝不绕过或破坏锁定。
- **居中不走 scripting**：停 shell 期间直改 `appletsrc` 的 `ItemGeometries`
  （分辨率行与 Horizontal 行同步），因此无需解除锁定。
- **子进程双保险**：引擎调用一律带 `ulimit -v 1.5GB` + 超时；plasmashell
  重启带 8 秒间隔与 systemd `start-limit` 自愈。
- **QML 缓存**：部件包同步后清理 `~/.cache/plasmashell/qmlcache` 再重启，
  避免加载旧编译件。

## 许可证

[PolyForm Noncommercial 1.0.0](LICENSE) —— 源码公开，**允许个人与非商业
使用、修改、分享，禁止商业用途**（需要商业授权请联系作者）。

注意：可矢量化插件涉及的 potrace/potracer 为 GPL 组件，由使用者自行
安装并承担相应义务；本仓库主体不包含 GPL 代码。

## 出品方

**LogoAnywhere** 由 [MZ Labs](https://mzlabs.tech) 开发出品 —— 一间做产品
与工具的小工作室。更多作品与动态请见官网；商业授权与合作请通过官网联系。

## 致谢

- [KDE Plasma](https://kde.org) 与 Qt/PyQt6
- [PolyForm](https://polyformproject.org) 许可证体系

---

English (brief): **LogoAnywhere** is a KDE Plasma 6 tray app that puts a
transparent logo watermark on your desktop — any image, auto background
removal, optional auto-vectorization, one-click anti-tamper lock.
Source-available under the PolyForm Noncommercial License 1.0.0
(non-commercial use only; commercial licensing on request).
See the sections above for install and architecture details.
