#!/usr/bin/env bash
# LogoAnywhere 一键安装：依赖校验 → 图标 → 应用菜单 → 可选开机自启
# 用法: ./install.sh [--autostart]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ENGINE_OPS="$HOME/ops/scripts/desktop-logo"
VENV_PY="$ENGINE_OPS/.venv/bin/python"
SIZES="16 24 32 48 64 128 256 512"

echo "==> 依赖校验"
fail=0
command -v python3 >/dev/null || { echo "缺少 python3"; fail=1; }
command -v qdbus6 >/dev/null || { echo "缺少 qdbus6"; fail=1; }
python3 -c "import PyQt6" 2>/dev/null || { echo "缺少系统包 python3-pyqt6（sudo apt install python3-pyqt6）"; fail=1; }
[ -x "$VENV_PY" ] || { echo "缺少图像引擎 venv: $VENV_PY"; fail=1; }
[ -f "$ENGINE_OPS/make-transparent.py" ] || { echo "缺少流水线脚本 $ENGINE_OPS"; fail=1; }
[ "$fail" = "1" ] && exit 1
"$VENV_PY" -c "import PIL, numpy" 2>/dev/null || { echo "venv 缺少 Pillow/numpy: $VENV_PY -m pip install pillow numpy potracer"; fail=1; }
[ "$fail" = "1" ] && exit 1
echo "    全部就绪"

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
cat > "$HOME/.local/share/applications/logoanywhere.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LogoAnywhere 桌面标志
Comment=桌面标志管理器：换图 / 调位置 / 锁定
Exec=/usr/bin/python3 $HERE/logoanywhere.py
Icon=logoanywhere
Terminal=false
Categories=Utility;
StartupWMClass=LogoAnywhere
X-KDE-StartupNotify=false
EOF

if [ "${1:-}" = "--autostart" ]; then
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
/usr/bin/kbuildsycoca6 --noincremental >/dev/null 2>&1 || true

echo "==> 引擎自检"
"$VENV_PY" "$HERE/engine.py" status && echo "安装完成。可从应用菜单启动 LogoAnywhere，或: python3 $HERE/logoanywhere.py"
