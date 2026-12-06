#!/usr/bin/env bash
# LogoAnywhere 一键安装：创建 venv → 依赖 → 图标 → 应用菜单 → 可选开机自启
# 用法: ./install.sh [--autostart] [--vectorize]
#   --vectorize  同时安装矢量化插件依赖 potracer（GPL 组件，自愿安装，
#                还需将 vectorize-logo.py 放入插件目录，见 README）
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
VENV_PY="$HERE/.venv/bin/python"
SIZES="16 24 32 48 64 128 256 512"
WANT_VECTORIZE=0
[ "${1:-}" = "--vectorize" ] && WANT_VECTORIZE=1
[ "${2:-}" = "--vectorize" ] && WANT_VECTORIZE=1

echo "==> 依赖校验（系统级）"
fail=0
command -v python3 >/dev/null || { echo "缺少 python3"; fail=1; }
# qdbus 在不同发行版命名不同: qdbus6(Debian/Ubuntu) / qdbus-qt6(Fedora) / qdbus(Arch)
if ! command -v qdbus6 >/dev/null && ! command -v qdbus-qt6 >/dev/null && ! command -v qdbus >/dev/null; then
    echo "缺少 qdbus 工具（KDE Plasma 自带；Fedora 包名 qt6-qttools）"; fail=1
fi
python3 -c "import PyQt6" 2>/dev/null || {
    echo "缺少 PyQt6 系统包，按发行版安装:"
    if command -v apt >/dev/null; then echo "  sudo apt install python3-pyqt6 python3-venv"
    elif command -v dnf >/dev/null; then echo "  sudo dnf install python3-qt6"
    elif command -v pacman >/dev/null; then echo "  sudo pacman -S python-pyqt6"
    elif command -v zypper >/dev/null; then echo "  sudo zypper install python3-Qt6"
    else echo "  （pip 用户级安装亦可: pip install PyQt6）"; fi
    fail=1
}
# Debian/Ubuntu 将 venv+pip 拆到 python3-venv 包，缺它会导致 .venv 创建失败
python3 -c "import ensurepip" 2>/dev/null || {
    echo "缺少 venv/pip 组件（Ubuntu/Debian: sudo apt install python3-venv python3-pip）"; fail=1
}
[ "$fail" = "1" ] && exit 1
echo "    全部就绪"

echo "==> 创建项目 venv 并安装 Python 依赖"
if [ ! -x "$VENV_PY" ]; then
    python3 -m venv "$HERE/.venv"
fi
"$VENV_PY" -m pip install --quiet --upgrade pip
"$VENV_PY" -m pip install --quiet pillow numpy
if [ "$WANT_VECTORIZE" = "1" ]; then
    "$VENV_PY" -m pip install --quiet potracer
    echo "    已安装 potracer（GPL 可选组件）"
fi

echo "==> 安装托盘/应用图标（hicolor 全尺寸）"
ICON_SRC="$HERE/assets/mz-studio-mark-transparent.png"
for s in $SIZES; do
    d="$HOME/.local/share/icons/hicolor/${s}x${s}/apps"
    mkdir -p "$d"
    "$VENV_PY" -c "from PIL import Image; Image.open('$ICON_SRC').resize(($s,$s), Image.LANCZOS).save('$d/logoanywhere.png')"
done
svg_dir="$HOME/.local/share/icons/hicolor/scalable/apps"
mkdir -p "$svg_dir"
cp "$HERE/assets/mz-studio-mark.svg" "$svg_dir/logoanywhere.svg" 2>/dev/null || true

echo "==> 安装应用菜单入口"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/logoanywhere.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LogoAnywhere 桌面标志
Comment=Desktop logo manager: transparent wallpaper decoration with lock
Exec=/usr/bin/python3 $HERE/logoanywhere.py
Icon=logoanywhere
Terminal=false
Categories=Utility;
StartupWMClass=LogoAnywhere
X-KDE-StartupNotify=false
EOF

if [ "${1:-}" = "--autostart" ] || [ "${2:-}" = "--autostart" ]; then
    echo "==> 启用开机自启"
    mkdir -p "$HOME/.config/autostart"
    cat > "$HOME/.config/autostart/logoanywhere.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LogoAnywhere 桌面标志
Exec=/usr/bin/python3 $HERE/logoanywhere.py
Icon=logoanywhere
Terminal=false
X-KDE-autostart-after=panel
EOF
fi

echo "==> 刷新桌面数据库"
KBUILD="$(command -v kbuildsycoca6 || command -v kbuildsycoca)"; [ -n "$KBUILD" ] && "$KBUILD" --noincremental >/dev/null 2>&1 || true

echo "==> 引擎自检"
"$VENV_PY" "$HERE/engine.py" status && echo "安装完成。可从应用菜单启动 LogoAnywhere，或: python3 $HERE/logoanywhere.py"
