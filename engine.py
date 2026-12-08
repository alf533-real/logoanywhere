#!/usr/bin/env python3
"""LogoAnywhere 引擎层。

由 GUI（PyQt6，系统 python）以项目 venv python 调用（需要 PIL/numpy；
矢量化插件另需 potracer）。stdout 只输出单行 JSON 结果；所有过程日志走 stderr。

关键机制:
- 所有 plasmashell 写操作（换图/透明度）在 Kiosk 锁定态下自动
  「临时解锁 → 写入 → 回锁」（锁定态实测 evaluateScript 写配置被拒）。
- 换图智能处理：去底（unmix）→ 扁平双色检测 → 自动矢量化 SVG（可选插件），
  未装插件或失败时回退高清透明 PNG。
- 子进程一律带内存上限与超时（历史内存事故防复发）。

矢量化插件（可选，不随仓库分发——其依赖 potracer 为 GPL，与本仓库
PolyForm NC 协议不兼容，故作为独立组件由使用者自行安装）:
  ~/.local/share/logoanywhere/plugins/vectorize-logo.py

用法: .venv/bin/python engine.py <命令> [参数]
命令: process-image SRC ｜ apply-image SRC ｜ set-opacity V ｜ start-adjust ｜
      lock ｜ unlock ｜ status ｜ install-widget [--image SRC] [--screen N] ｜
      center-logo h|v|both
"""
import argparse
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
HERE = Path(__file__).resolve().parent
ENGINE_DIR = HERE / "engine"            # 自带流水线脚本（去底等，纯 Pillow）
PLASMOID_SRC = HERE / "plasmoid" / "org.mzlabs.desktoplogo"
PLUGIN_DIR = HOME / ".local" / "share" / "logoanywhere" / "plugins"
VECTORIZE_PLUGIN = PLUGIN_DIR / "vectorize-logo.py"
PKG_DST = HOME / ".local" / "share" / "plasma" / "plasmoids" / "org.mzlabs.desktoplogo"
CACHE_DIR = HOME / ".local" / "share" / "logoanywhere" / "cache"
PLASMA_SVC = "plasma-plasmashell.service"
WIDGET_TYPE = "org.mzlabs.desktoplogo"
GUARD_KB = 1_500_000
RESTART_SETTLE = 3.0


def _find_tool(*names):
    """按候选名在 PATH 中查找外部工具（不同发行版二进制命名不同：
    qdbus6 / qdbus-qt6 / qdbus 等）。"""
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


QDBUS = _find_tool("qdbus6", "qdbus-qt6", "qdbus")
SYSTEMCTL = _find_tool("systemctl")
KBUILD_SYCOCA = _find_tool("kbuildsycoca6", "kbuildsycoca")
PGREP = _find_tool("pgrep")
KSCREEN_DOCTOR = _find_tool("kscreen-doctor")

sys.stderr.write("[engine] python=" + sys.executable + "\n")


class EngineError(Exception):
    pass


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def out(**d):
    print(json.dumps(d, ensure_ascii=False), flush=True)


def run(args, timeout=90, guarded=False):
    """运行命令并捕获输出；guarded=True 时套 ulimit 内存上限。"""
    if guarded:
        args = ["bash", "-c", f'ulimit -v {GUARD_KB}; exec "$0" "$@"', *args]
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise EngineError(f"命令超时({timeout}s): {args[0]}")
    return p


def qdbus_args(script):
    return [QDBUS, "org.kde.plasmashell", "/PlasmaShell", "evaluateScript", script]


def eval_script(js, timeout=90):
    p = run(qdbus_args(js), timeout=timeout)
    if p.returncode != 0:
        raise EngineError("脚本执行失败: " + (p.stderr.strip() or p.stdout.strip()))
    return p.stdout.strip()


def immutable_state():
    p = run([QDBUS, "org.kde.plasmashell", "/PlasmaShell",
             "org.kde.PlasmaShell.immutable"], timeout=20)
    return p.stdout.strip() == "true"


def wait_shell(timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        p = run([QDBUS, "org.kde.plasmashell", "/PlasmaShell",
                 "org.kde.PlasmaShell.immutable"], timeout=15)
        if p.returncode == 0:
            time.sleep(RESTART_SETTLE)
            return
        time.sleep(0.5)
    raise EngineError("plasmashell 60 秒内未恢复响应")


_last_restart_ts = 0.0


def restart_shell():
    """重启 plasmashell。含 systemd 启动频率限制自愈：
    连续快速重启会触发 start-limit-hit（服务被拒启、桌面黑屏），
    因此两次重启至少间隔 8 秒，超时则 reset-failed 后重新拉起。"""
    global _last_restart_ts
    gap = time.time() - _last_restart_ts
    if gap < 8:
        time.sleep(8 - gap)
    log("[engine] 重启 plasmashell…")
    run([SYSTEMCTL, "--user", "restart", PLASMA_SVC], timeout=60)
    try:
        wait_shell(timeout=15)
    except EngineError:
        log("[engine] 疑似触发 systemd 启动频率限制，reset-failed 后重新拉起…")
        run([SYSTEMCTL, "--user", "reset-failed", PLASMA_SVC], timeout=20)
        run([SYSTEMCTL, "--user", "start", PLASMA_SVC], timeout=60)
        wait_shell(timeout=60)
    _last_restart_ts = time.time()


def kdeglobals_set_kiosk(enable):
    """写/删 kdeglobals 的 Kiosk 锁定键（与 ops 层 lock/unlock 脚本同一逻辑）。"""
    p = Path.home() / ".config" / "kdeglobals"
    SEC = "[KDE Action Restrictions][$i]"
    KEY = "plasma/plasmashell/unlockedDesktop=false"
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    lines = text.splitlines()
    out_lines, i, changed = [], 0, False
    while i < len(lines):
        if lines[i].strip() == SEC:
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("["):
                j += 1
            body = lines[i + 1:j]
            if enable:
                for k, l in enumerate(body):
                    if l.startswith("plasma/plasmashell/unlockedDesktop="):
                        body[k] = KEY
                if not any(l.startswith("plasma/plasmashell/unlockedDesktop=") for l in body):
                    body.append(KEY)
                out_lines.append(SEC)
                out_lines.extend(body)
            # disable: 整段丢弃
            changed = True
            i = j
            continue
        out_lines.append(lines[i])
        i += 1
    if enable and not changed:
        if out_lines and out_lines[-1].strip():
            out_lines.append("")
        out_lines.extend([SEC, KEY])
    while out_lines and not out_lines[-1].strip():
        out_lines.pop()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8")


def kiosk_set(enable):
    """设置 Kiosk 锁定并重启 shell 验证。返回实际状态。"""
    kdeglobals_set_kiosk(enable)
    restart_shell()
    locked = immutable_state()
    if locked != enable:
        raise EngineError(f"锁定状态未按预期生效(期望 {enable} 实际 {locked})")
    return locked


# ---------- 部件配置 ----------

def load_module(path, module_id):
    spec = importlib.util.spec_from_file_location(module_id, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_WIDGET_ENUM_JS = (
    "var ds = desktops(); var found = [];"
    "for (var i = 0; i < ds.length; i++) {"
    "  var ws = ds[i].widgets();"
    "  for (var j = 0; j < ws.length; j++) {"
    f"    if (ws[j].type === '{WIDGET_TYPE}') {{"
    "      found.push({scr: i, w: ws[j]});"
    "    }"
    "  }"
    "}"
)


def widget_count():
    js = _WIDGET_ENUM_JS + " print('count=' + found.length);"
    s = eval_script(js)
    for tok in s.split():
        if tok.startswith("count="):
            return int(tok[6:])
    raise EngineError("无法解析部件计数输出: " + s)


def widget_info_from_file():
    """锁定态下的降级读取：直接从 appletsrc 统计标志部件与图片路径。"""
    cfg = Path.home() / ".config" / "plasma-org.kde.plasma.desktop-appletsrc"
    if not cfg.exists():
        return 0, ""
    count = 0
    image = ""
    cur_header = ""
    logo_prefix = None
    for line in cfg.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            cur_header = s[1:-1]
            continue
        if s == "plugin=" + WIDGET_TYPE:
            count += 1
            logo_prefix = cur_header  # 如 Containments][2][Applets][79
        elif (s.startswith("image=") and logo_prefix and cur_header
              and cur_header.startswith(logo_prefix) and s.count("=") == 1):
            image = s.split("=", 1)[1]
    return count, image


def widget_config_write(key, value, numeric=False):
    """向所有标志部件写配置。调用方须保证当前处于解锁态。"""
    val_js = str(value) if numeric else '"' + str(value) + '"'
    js = _WIDGET_ENUM_JS + (
        "var n = 0;"
        "for (var k = 0; k < found.length; k++) {"
        "  found[k].w.currentConfigGroup = ['General'];"
        f"  found[k].w.writeConfig('{key}', {val_js});"
        "  n++;"
        "}"
        "print('written=' + n);"
    )
    s = eval_script(js)
    for tok in s.split():
        if tok.startswith("written="):
            n = int(tok[8:])
            if n == 0:
                raise EngineError("桌面上没有找到标志部件（可尝试托盘菜单「修复桌面部件」）")
            return n
    raise EngineError("无法解析写入结果: " + s)


def widget_config_read(key):
    js = _WIDGET_ENUM_JS + (
        "if (found.length === 0) { print('NONE'); }"
        "else {"
        "  found[0].w.currentConfigGroup = ['General'];"
        "  print(found[0].w.readConfig('" + key + "'));"
        "}"
    )
    return eval_script(js)


def if_locked_temp_unlock():
    """锁定态则临时解锁（重启一次）。返回是否发生过解锁。"""
    if immutable_state():
        log("[engine] 当前锁定，临时解锁…")
        kiosk_set(False)
        return True
    return False


# ---------- 图像智能处理 ----------

def _load_pil():
    try:
        from PIL import Image  # noqa: F401
        return True
    except ImportError:
        return False


def sha12(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def border_bg_uniform(img):
    """边框带主色占比：>=0.6 视为纯色底可去底。"""
    w, h = img.size
    if img.mode != "RGBA":
        return True, (255, 255, 255)
    a = img.split()[3]
    bbox = a.getbbox()
    if not bbox:
        return False, None
    x0, y0, x1, y1 = bbox
    inset = max(2, int(min(x1 - x0, y1 - y0) * 0.02))
    step = max(1, min(x1 - x0, y1 - y0) // 40)
    pts = []
    for x in range(x0, x1, step):
        pts += [(x, y0 + inset), (x, y1 - inset)]
    for y in range(y0, y1, step):
        pts += [(x0 + inset, y), (x1 - inset, y)]
    px = img.load()
    samples = [px[p][:3] for p in pts if px[p][3] > 128]
    if len(samples) < 10:
        return True, (255, 255, 255)
    counts = {}
    for c in samples:
        counts[c] = counts.get(c, 0) + 1
    dom = max(counts, key=counts.get)
    share = counts[dom] / len(samples)
    return share >= 0.6, dom


def process_image(src_str):
    """智能处理：去底 → 扁平检测 → 矢量化；返回最终图片路径与说明。"""
    if not _load_pil():
        raise EngineError("当前 venv 缺少 Pillow（运行 install.sh 自动创建 .venv）")
    from PIL import Image

    src = Path(src_str).resolve()
    if not src.exists():
        raise EngineError("找不到图片: " + str(src))
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = sha12(src)
    svg_out = CACHE_DIR / f"logo-{key}.svg"
    png_out = CACHE_DIR / f"logo-{key}.png"
    if svg_out.exists() or png_out.exists():
        applied = svg_out if svg_out.exists() else png_out
        log("[engine] 命中缓存: " + applied.name)
        return str(applied), ("svg" if applied.suffix == ".svg" else "png"), "与之前处理过的图片相同，直接使用缓存"

    img = Image.open(src).convert("RGBA")
    alphas = img.split()[3].getextrema()
    note_parts = []
    if alphas[0] < 10:
        base = img
        base_note = "图片已是透明底，直接使用"
    else:
        uniform, bg = border_bg_uniform(img)
        if not uniform:
            base = img
            base_note = "背景较复杂（非纯色底），已按原图放置、未去底"
        else:
            mt = load_module(ENGINE_DIR / "make-transparent.py", "la_mt")
            t0, t1 = 40, 40 + 80
            base = mt.remove_unmix(img.copy(), bg, t0, t1)
            base_note = f"已去除纯色底 RGB{bg}"
    png_out.write_bytes(_png_bytes(base))
    applied_path, kind = png_out, "png"

    try:
        if _flat_enough(base):
            if not VECTORIZE_PLUGIN.exists():
                return str(png_out), "png", "；".join(
                    [base_note] + note_parts +
                    ["未安装矢量化插件，已用高清透明 PNG（插件安装见 README）"])
            vz = load_module(VECTORIZE_PLUGIN, "la_vz")
            dark, light = vz.classify_colors(base)
            flip = vz.detect_y_flip()
            mdark, mlight = vz.build_masks(base, dark, light)
            sdark, wd, hd = vz.smooth_mask(mdark)
            slight, _, _ = vz.smooth_mask(mlight)
            p_dark = vz.polys_from_path(vz.trace_mask(sdark), hd, flip, vz.SMOOTH)
            p_light = vz.polys_from_path(vz.trace_mask(slight), hd, flip, vz.SMOOTH)
            if len(p_dark) + len(p_light) < 3:
                raise EngineError("描摹曲线过少")
            svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {base.size[0]} {base.size[1]}" '
                f'width="{base.size[0]}" height="{base.size[1]}">\n'
                f'  <path fill="{vz.hexcolor(dark)}" fill-rule="evenodd" d="{vz.path_d_from_polys(p_dark)}"/>\n'
                f'  <path fill="{vz.hexcolor(light)}" fill-rule="evenodd" d="{vz.path_d_from_polys(p_light)}"/>\n'
                f'</svg>\n'
            )
            svg_out.write_text(svg, encoding="utf-8")
            applied_path, kind = svg_out, "svg"
            note_parts.append("已矢量化（放大永不模糊）")
        else:
            note_parts.append("图形色彩较丰富，保留高清位图")
    except Exception as e:  # 矢量化失败不阻塞换图
        note_parts.append(f"矢量化失败已回退位图({e})")
    note = "；".join([base_note] + note_parts)
    return str(applied_path), kind, note


def _png_bytes(img):
    import io
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _flat_enough(img):
    """实心像素 2-均值覆盖 >= 0.85 视为扁平双色，值得矢量化。"""
    import numpy as np
    w, h = img.size
    if w * h > 6000 * 6000:
        return False
    a = np.array(img)
    solid = a[a[:, :, 3] >= 250]
    if solid.shape[0] < 400:
        return False
    idx = np.linspace(0, solid.shape[0] - 1, min(6000, solid.shape[0])).astype(int)
    s = solid[idx, :3].astype(float)
    s_sorted = s[np.argsort(s.sum(axis=1))]
    c1, c2 = s_sorted[0], s_sorted[-1]
    for _ in range(8):
        d1 = ((s - c1) ** 2).sum(axis=1)
        d2 = ((s - c2) ** 2).sum(axis=1)
        g1 = s[d1 <= d2]
        g2 = s[d1 > d2]
        if len(g1):
            c1 = g1.mean(axis=0)
        if len(g2):
            c2 = g2.mean(axis=0)
    near = np.minimum(((s - c1) ** 2).sum(axis=1), ((s - c2) ** 2).sum(axis=1)) <= 40 ** 2
    return near.mean() >= 0.85


def shell_down():
    """停止 plasmashell（桌面与面板消失，已开窗口不受影响）。"""
    run([SYSTEMCTL, "--user", "stop", PLASMA_SVC], timeout=60)
    deadline = time.time() + 15
    while time.time() < deadline:
        if run([PGREP, "-x", "plasmashell"], timeout=10).returncode != 0:
            return
        time.sleep(0.3)
    raise EngineError("plasmashell 15 秒内未能停止")


def shell_up():
    """启动 plasmashell（含 systemd 启动限制自愈与重启间隔）。"""
    global _last_restart_ts
    gap = time.time() - _last_restart_ts
    if gap < 8:
        time.sleep(8 - gap)
    run([SYSTEMCTL, "--user", "start", PLASMA_SVC], timeout=60)
    try:
        wait_shell(timeout=15)
    except EngineError:
        log("[engine] 疑似触发 systemd 启动频率限制，reset-failed 后重新拉起…")
        run([SYSTEMCTL, "--user", "reset-failed", PLASMA_SVC], timeout=20)
        run([SYSTEMCTL, "--user", "start", PLASMA_SVC], timeout=60)
        wait_shell(timeout=60)
    _last_restart_ts = time.time()


def _online_screens():
    """在线输出屏（connected+enabled），按 priority 升序排列，近似对应
    Plasma 屏幕编号 0..n-1（priority 1 的主屏 = Plasma 屏 0，与本文件
    install-widget 对 desktops() 的 0..n-1 假设一致）。

    返回 [{name, scale, logical:(w,h)}]，逻辑分辨率 = 物理分辨率 / 缩放
    （ItemGeometries-宽x高 键与坐标即该单位）。取整用 round——实测
    Plasma 只读 round 键行（scale 1.1 时回写吸附坐标的是 2618x1636 行，
    ceil 的 2619x1637 行被无视），KScreen 文本输出的 ceil 值不作数。
    kscreen-doctor 缺失或解析失败返回 None，调用方跳过屏幕感知、保持旧行为。
    """
    if not KSCREEN_DOCTOR:
        return None
    p = run([KSCREEN_DOCTOR, "--outputs", "--json"], timeout=30)
    if p.returncode != 0:
        return None
    try:
        # JSON 文档后面还跟着一段人类可读输出，只解码第一个 JSON 值
        d, _ = json.JSONDecoder().raw_decode(p.stdout)
        outs = [o for o in d["outputs"] if o.get("connected") and o.get("enabled")]
        outs.sort(key=lambda o: o.get("priority", 99))
        screens = []
        for o in outs:
            m = next((x for x in o.get("modes", [])
                      if x["id"] == o.get("currentModeId")), None)
            if not m:
                return None
            w, h = m["size"]["width"], m["size"]["height"]
            if o.get("rotation") in (90, 270):
                w, h = h, w
            scale = o.get("scale") or 1
            screens.append({"name": o.get("name", ""), "scale": scale,
                            "logical": (round(w / scale), round(h / scale))})
        return screens or None
    except Exception as e:
        log(f"[engine] 在线屏幕检测失败，跳过屏幕感知: {e}")
        return None


def _relocate_applets(lines, src_cont, dst_cont, applet_ids, logical):
    """把 src_cont 容器下的指定 applet 整体迁到 dst_cont，并按当前逻辑
    分辨率在 dst 的几何行插入居中段。返回 (w, h) 部件尺寸。

    场景：外接屏拔出后，部件所在桌面容器绑定的屏幕已不存在，Plasma
    不再渲染该容器，部件从此“隐身”——唯一出路是把部件段整体搬到
    仍在渲染的容器里。
    """
    applet_ids = set(applet_ids)
    prefix = f"[{src_cont}][Applets]"

    # a) 部件配置段头改名（[Configuration] 等子段整体随迁）
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]") and s.startswith(prefix + "["):
            lines[i] = line.replace(prefix + "[", f"[{dst_cont}][Applets][", 1)

    # b) 从 src 几何行摘除旧段，顺带记下部件尺寸
    size = None
    cur_header = ""
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            cur_header = s[1:-1]
            continue
        if cur_header != src_cont or not (s.startswith("ItemGeometries") and "=" in s):
            continue
        key, _, body = s.partition("=")
        keep = []
        for t in (t for t in body.split(";") if t):
            name, _, coord = t.partition(":")
            if name.replace("Applet-", "") in applet_ids:
                c = coord.split(",")
                if size is None and len(c) >= 4:
                    size = (float(c[2]), float(c[3]))
            else:
                keep.append(t)
        lines[i] = key + "=" + (";".join(keep) + ";" if keep else "")

    # c) 只往 dst 的当前分辨率键行（round）与 Horizontal 行插入居中段；
    #    多写其他候选键行会留下尺寸过时的幽灵段，毒化后续居中计算
    #    （2026-12-08 右下角事故）。缺行则在容器头后创建。
    w, h = size or (384.0, 384.0)
    lw, lh = logical
    segs = "".join(
        f"Applet-{aid}:{(lw - w) / 2:.2f},{(lh - h) / 2:.2f},{w:.0f},{h:.0f},0;"
        for aid in sorted(applet_ids))
    want = {f"ItemGeometries-{lw}x{lh}", "ItemGeometriesHorizontal"}
    in_dst = False
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_dst = s[1:-1] == dst_cont
            continue
        if not in_dst or "=" not in s:
            continue
        key = s.split("=", 1)[0].strip()
        if key in want:
            body = s.split("=", 1)[1]
            has_ours = any(
                t.partition(":")[0].replace("Applet-", "") in applet_ids
                for t in body.split(";") if t)
            if not has_ours:
                lines[i] = s + segs
            want.discard(key)
    if want:
        try:
            idx = lines.index(f"[{dst_cont}]") + 1
        except ValueError:
            idx = len(lines)
        lines[idx:idx] = [k + "=" + segs for k in sorted(want)]
    return w, h


def op_center_logo(mode):
    """把标志部件在所在屏幕上居中。mode: h=水平 / v=垂直 / both=正中。

    直接改 appletsrc 的 ItemGeometries（shell 停止期间写入，启动时生效），
    不走部件 scripting，因此**无需解除 Kiosk 锁定、无需编辑模式**，
    只需一次 shell 停启（桌面黑数秒）。

    屏幕感知：部件所在桌面容器若绑定的是已断开的屏幕（外接屏拔出后
    Plasma 不再渲染该容器），先整体迁回主屏容器再居中——否则坐标
    写进黑洞，操作“成功”桌面上却看不到标志。
    """
    if mode not in ("h", "v", "both"):
        raise EngineError("mode 必须是 h/v/both")
    cfg = Path.home() / ".config" / "plasma-org.kde.plasma.desktop-appletsrc"
    if not cfg.exists():
        raise EngineError("未找到桌面配置文件")
    lines = cfg.read_text(encoding="utf-8").splitlines()

    # 1. 收集标志部件: {容器头: [applet编号]}
    cur_header = ""
    logo_applets = {}  # "Containments][2][Applets" -> {"79"}
    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            cur_header = s[1:-1]
            continue
        if s == "plugin=" + WIDGET_TYPE and cur_header:
            base = cur_header.rsplit("][Applets][", 1)
            if len(base) == 2 and base[0].startswith("Containments]"):
                cont = base[0]
                aid = base[1]
                logo_applets.setdefault(cont, set()).add(aid)
    if not logo_applets:
        raise EngineError("没有找到标志部件")

    # 1.5 屏幕感知：绑定已断开屏幕的容器 → 整体迁回主屏容器
    relocated = False
    screens = _online_screens()
    if screens:
        cont_meta = {}  # "Containments][2" -> {"formfactor": "0", "lastScreen": "1"}
        cur_header = ""
        for line in lines:
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                cur_header = s[1:-1]
                continue
            if cur_header.startswith("Containments]") and cur_header.count("][") == 1:
                k, _, v = s.partition("=")
                if k in ("formfactor", "lastScreen"):
                    cont_meta.setdefault(cur_header, {})[k] = v.strip()

        def _on_screen(cont):
            m = cont_meta.get(cont, {})
            try:
                ls = int(m.get("lastScreen", "-1"))
            except ValueError:
                ls = -1
            return m.get("formfactor") == "0" and 0 <= ls < len(screens)

        dead = [c for c in logo_applets if not _on_screen(c)]
        if dead:
            dst = next((hdr for hdr, m in sorted(cont_meta.items())
                        if m.get("formfactor") == "0"
                        and m.get("lastScreen", "").strip() == "0"
                        and hdr not in dead), None)
            if dst is None:
                raise EngineError(
                    "标志部件所在屏幕已断开，且未找到主屏桌面容器"
                    "（可尝试托盘菜单「修复桌面部件」）")
            for src in dead:
                size = _relocate_applets(
                    lines, src, dst, logo_applets[src], screens[0]["logical"])
                logo_applets[dst] = logo_applets.pop(src) | logo_applets.get(dst, set())
                log(f"[engine] 容器 {src} 绑定的屏幕已断开，部件"
                    f"({size[0]:.0f}x{size[1]:.0f})已迁回 {dst}（主屏逻辑分辨率 "
                    f"{screens[0]['logical'][0]}x{screens[0]['logical'][1]}）")
            relocated = True

    # 2. 找到容器内含我们部件的几何行并解析
    results = []  # (行号, 键名, 屏宽, 屏高, [segment索引], segments)
    cur_header = ""
    for idx, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            cur_header = s[1:-1]
            continue
        if not (s.startswith("ItemGeometries") and "=" in s):
            continue
        cont = None
        for cont_hdr in logo_applets:
            if cur_header == cont_hdr or cur_header.startswith(cont_hdr + "]["):
                cont = cont_hdr
                break
        if cont is None:
            continue
        key, _, body = s.partition("=")
        segs = [t for t in body.split(";") if t]
        ours = [i for i, t in enumerate(segs)
                if t.split(":", 1)[0].replace("Applet-", "")
                in logo_applets[cont]]
        if not ours:
            continue
        m = None
        if key.startswith("ItemGeometries-"):
            try:
                mw, mh = key[len("ItemGeometries-"):].split("x")
                m = (int(mw), int(mh))
            except ValueError:
                m = None
        results.append((idx, key, m, ours, segs, cont))

    if not results:
        raise EngineError("未找到标志部件的几何记录")

    # 3. 确定基准行并计算居中坐标。Plasma 只读与自算逻辑分辨率（round
    #    取整）一致的键行；其余分辨率键行是各分辨率独立的布局记忆，
    #    绝不能参与计算——否则旧尺寸会把坐标算歪（部件实际 1472x1024、
    #    基准按 384x384 算时左上角落在屏幕中心，视觉上整个偏右下，
    #    2026-12-08 事故）。部件尺寸一律取基准行自己的值。
    cur_key = lw = lh = None
    if screens:
        lw, lh = screens[0]["logical"]
        cur_key = f"ItemGeometries-{lw}x{lh}"
    new_coords = {}  # (cont, applet_id) -> (nx, ny)
    base_keys = set()
    for cont in logo_applets:
        rows_c = [r for r in results if r[5] == cont and r[3]]
        keyed_c = [r for r in rows_c if r[2] is not None]
        horiz_c = [r for r in rows_c if r[2] is None]
        base = None
        if cur_key:
            base = next((r for r in keyed_c if r[1] == cur_key), None)
        if base is None and keyed_c:
            base = keyed_c[0]
        if base is None:
            base = horiz_c[0] if horiz_c else None
        if base is None:
            raise EngineError("未找到标志部件的几何记录")
        base_keys.add(base[1])
        if screens:
            sw, sh = lw, lh
        elif base[2] is not None:
            sw, sh = base[2]
        else:
            raise EngineError("无法从配置确定屏幕分辨率（缺 ItemGeometries-宽x高 键）")
        for i in base[3]:
            parts = base[4][i].split(":")
            coords = parts[1].split(",")
            if len(coords) < 4:
                continue
            x, y, w, h = (float(v) for v in coords[:4])
            aid = parts[0].replace("Applet-", "")
            if mode in ("both", "h"):
                x = (sw - w) / 2
            if mode in ("both", "v"):
                y = (sh - h) / 2
            new_coords[(cont, aid)] = (x, y)
            log(f"[engine] 居中: 屏幕 {sw}x{sh} -> x={x:.0f} y={y:.0f} (w={w:.0f} h={h:.0f})")
    if not new_coords:
        raise EngineError("未能计算居中坐标")

    # 4. 坐标只写基准分辨率键行与 Horizontal 行（两行的 w/h 各自保留，
    #    其余分辨率键行不动）
    targets = {"ItemGeometriesHorizontal"} | base_keys
    changed = 0
    for idx, key, m, ours, segs, cont in results:
        if key not in targets:
            continue
        new_segs = list(segs)
        touched = False
        for i, t in enumerate(segs):
            parts = t.split(":")
            aid = parts[0].replace("Applet-", "")
            if (cont, aid) in new_coords:
                nx, ny = new_coords[(cont, aid)]
                coords = parts[1].split(",")
                if len(coords) >= 4:
                    coords[0], coords[1] = f"{nx:.2f}", f"{ny:.2f}"
                    new_segs[i] = parts[0] + ":" + ",".join(coords)
                    touched = True
        if touched:
            lines[idx] = key + "=" + ";".join(new_segs) + (";" if segs else "")
            changed += 1

    # 5. 停 shell → 落盘 → 起 shell（Kiosk 状态全程不动）
    locked_before = immutable_state()
    shell_down()
    try:
        cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    finally:
        shell_up()
    res = {"mode": mode, "changed": changed, "locked": immutable_state(),
           "locked_before": locked_before}
    if relocated:
        res["note"] = "标志原在已断开的屏幕桌面上，已移回主屏并居中"
    return res


# ---------- 高层操作 ----------

def op_apply_image(src, opacity=None):
    applied, kind, note = process_image(src)
    unlocked = if_locked_temp_unlock()
    try:
        widget_config_write("image", applied)
        if opacity is not None:
            widget_config_write("opacity", opacity, numeric=True)
    finally:
        if unlocked:
            kiosk_set(True)
    return {"applied": applied, "kind": kind, "note": note}


def op_set_opacity(v):
    unlocked = if_locked_temp_unlock()
    try:
        widget_config_write("opacity", v, numeric=True)
    finally:
        if unlocked:
            kiosk_set(True)
    return {"opacity": v}


def op_reset_image():
    """恢复部件包自带的默认矢量标志（清空 image 配置）。"""
    unlocked = if_locked_temp_unlock()
    try:
        widget_config_write("image", "")
    finally:
        if unlocked:
            kiosk_set(True)
    return {"reset": True}


def set_edit_mode(on):
    """DBus 属性直写编辑模式开关（on=True 进编辑模式）。"""
    p = run([QDBUS, "org.kde.plasmashell", "/PlasmaShell",
             "org.kde.PlasmaShell.editMode", "true" if on else "false"], timeout=30)
    if p.returncode != 0:
        raise EngineError("切换编辑模式失败: " + (p.stderr.strip() or p.stdout.strip()))


def op_start_adjust():
    was_locked = immutable_state()
    if was_locked:
        kiosk_set(False)
    set_edit_mode(True)
    return {"was_locked": was_locked}


def op_lock():
    try:
        set_edit_mode(False)
    except Exception:
        pass
    kiosk_set(True)
    return {"locked": True}


def op_status():
    locked = immutable_state()
    if locked:
        # Kiosk 锁定态下 scripting 读写均被拒，降级读配置文件
        cnt, image = widget_info_from_file()
        return {"locked": True, "widgets": cnt, "image": image, "from_file": True}
    cnt = widget_count()
    image = widget_config_read("image")
    return {"locked": False, "widgets": cnt, "image": image}


def op_install_widget(image=None, screen=0):
    shutil.rmtree(PKG_DST, ignore_errors=True)
    shutil.copytree(PLASMOID_SRC, PKG_DST)
    # 包内容可能变化，清 QML 磁盘缓存避免加载旧编译件（历史踩坑）
    shutil.rmtree(HOME / ".cache" / "plasmashell" / "qmlcache", ignore_errors=True)
    run([KBUILD_SYCOCA, "--noincremental"], timeout=60)
    # 部件创建被 Kiosk 锁定拦截，需临时解锁后操作
    was_locked = immutable_state()
    if was_locked:
        kiosk_set(False)  # 内部含重启与验证
    else:
        restart_shell()
    try:
        if widget_count() == 0:
            img_js = "null"
            if image:
                if any(c in image for c in "\"\\'"):
                    raise EngineError("图片路径含特殊字符")
                img_js = '"' + image + '"'
            js = (
                "var ds = desktops();"
                "if (!ds.length) { throw new Error('no desktop'); }"
                f"var c = ds[Math.min({screen}, ds.length - 1)];"
                "var w = (typeof c.addWidget === 'function') ? c.addWidget('" + WIDGET_TYPE + "')"
                " : c.createWidget('" + WIDGET_TYPE + "');"
                "if (!w) { throw new Error('create failed'); }"
                "w.currentConfigGroup = ['General'];"
                f"w.writeConfig('image', {img_js});"
                "print('created');"
            )
            eval_script(js)
    finally:
        if was_locked:
            kiosk_set(True)
    return {"widgets": widget_count() if not was_locked else widget_info_from_file()[0]}


def main():
    ap = argparse.ArgumentParser(description="LogoAnywhere engine")
    ap.add_argument("command")
    ap.add_argument("args", nargs="*")
    ns = ap.parse_args()
    try:
        if ns.command == "process-image":
            applied, kind, note = process_image(ns.args[0])
            out(ok=True, applied=applied, kind=kind, note=note)
        elif ns.command == "apply-image":
            src = ns.args[0]
            opacity = float(ns.args[1]) if len(ns.args) > 1 else None
            d = op_apply_image(src, opacity)
            out(ok=True, **d)
        elif ns.command == "set-opacity":
            out(ok=True, **op_set_opacity(float(ns.args[0])))
        elif ns.command == "reset-image":
            out(ok=True, **op_reset_image())
        elif ns.command == "center-logo":
            out(ok=True, **op_center_logo(ns.args[0] if ns.args else "both"))
        elif ns.command == "start-adjust":
            out(ok=True, **op_start_adjust())
        elif ns.command == "lock":
            out(ok=True, **op_lock())
        elif ns.command == "unlock":
            kiosk_set(False)
            out(ok=True, locked=False)
        elif ns.command == "status":
            out(ok=True, **op_status())
        elif ns.command == "install-widget":
            image = None
            screen = 0
            extra = list(ns.args)
            if "--image" in extra:
                i = extra.index("--image")
                image = extra[i + 1]
                del extra[i:i + 2]
            if "--screen" in extra:
                i = extra.index("--screen")
                screen = int(extra[i + 1])
                del extra[i:i + 2]
            out(ok=True, **op_install_widget(image, screen))
        else:
            out(ok=False, error="未知命令: " + ns.command)
            sys.exit(1)
    except EngineError as e:
        out(ok=False, error=str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
