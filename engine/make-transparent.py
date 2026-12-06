#!/usr/bin/env python3
"""把纯色底（白底等）的 logo 图处理成透明底 PNG。

用法:
  python3 make-transparent.py 输入图 输出图 [--tolerance 30] [--soft 25] [--mode global|flood]

- global（默认）: 全图范围内，颜色越接近背景色越透明，带渐变羽化，
  能较好处理抗锯齿边缘和 logo 内部的封闭底色区域。
- flood: 仅从图像四角向外"洪水填充"移除与背景连通的区域，
  保留 logo 内部同色区域（当 logo 本身含有与底色相同的元素时用这个）。
- unmix: 色彩分离（类 GIMP 颜色转 Alpha）。已知底色时反推每个像素
  含"多少比例的图形色"，按比例赋透明度，边缘无白色残留，放大后边缘干净。
  深色图形 + 浅色底的效果最好。

参数:
  --tolerance  判断为"纯背景色"的容差（各通道最大差值，0-255，默认 30）
  --soft       在容差之上的羽化过渡宽度（默认 25，越大边缘越柔）
  --t-low/--t-high  unmix 模式的透明/不透明判定阈值（默认 0.08/0.72）
"""
import argparse
from collections import Counter

from PIL import Image, ImageChops, ImageDraw


def detect_bg(img):
    """检测底色：优先在非透明区域的边缘带采样（跳过图片自身的透明边角），
    取出现最多的颜色；无透明边角的图退化为传统四角采样。"""
    w, h = img.size
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    bbox = img.split()[3].getbbox() if has_alpha else (0, 0, w, h)
    if not has_alpha or not bbox:
        pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
        counter = Counter(img.getpixel(p)[:3] for p in pts)
        return counter.most_common(1)[0][0]

    x0, y0, x1, y1 = bbox
    inset = max(2, int(min(x1 - x0, y1 - y0) * 0.02))
    step = max(1, min(x1 - x0, y1 - y0) // 40)
    pts = []
    for x in range(x0, x1, step):
        pts += [(x, y0 + inset), (x, y1 - inset)]
    for y in range(y0, y1, step):
        pts += [(x0 + inset, y), (x1 - inset, y)]
    counter = Counter()
    for p in pts:
        px = img.getpixel(p)
        if px[3] > 128:
            counter[px[:3]] += 1
    if not counter:
        counter = Counter(img.getpixel(p)[:3] for p in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)])
    return counter.most_common(1)[0][0]


def alpha_ramp(v, t0, t1):
    """0-255 的色差映射为 0-255 的透明度：<=t0 全透明，>=t1 不透明，中间线性过渡。"""
    if v <= t0:
        return 0
    if v >= t1:
        return 255
    return int(255 * (v - t0) / (t1 - t0))


def remove_global(img, bg, t0, t1):
    bands = img.split()
    diffs = [
        ImageChops.difference(bands[i], Image.new("L", img.size, bg[i]))
        for i in range(3)
    ]
    dmax = ImageChops.lighter(ImageChops.lighter(diffs[0], diffs[1]), diffs[2])
    lut = [alpha_ramp(v, t0, t1) for v in range(256)]
    alpha = dmax.point(lut)
    img.putalpha(ImageChops.multiply(bands[3], alpha))
    return img


def remove_flood(img, bg, tol):
    """只移除与边角连通的同色区域（PIL floodfill 的阈值为各通道差值之和）。"""
    w, h = img.size
    thresh = tol * 3
    for p in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        px = img.getpixel(p)[:3]
        if sum(abs(px[i] - bg[i]) for i in range(3)) <= thresh:
            ImageDraw.floodfill(img, p, (0, 0, 0, 0), thresh=thresh)
    return img


def remove_unmix(img, bg, t_low, t_high):
    """色彩分离：对每通道计算 |像素-底色|/归一化跨度，取最大值作为图形占比，
    经 t_low~t_high 曲线映射为透明度。抗锯齿边缘按真实混合比例变透明，
    不残留底色（白边）。"""
    bands = img.split()
    alpha = None
    for i in range(3):
        b = bg[i]
        m = max(b, 255 - b)
        lut = []
        for v in range(256):
            a = abs(v - b) / m
            if a <= t_low:
                lut.append(0)
            elif a >= t_high:
                lut.append(255)
            else:
                lut.append(int(255 * (a - t_low) / (t_high - t_low)))
        band_alpha = bands[i].point(lut)
        alpha = band_alpha if alpha is None else ImageChops.lighter(alpha, band_alpha)
    img.putalpha(ImageChops.multiply(alpha, bands[3]))
    return img


def main():
    ap = argparse.ArgumentParser(description="纯色底 logo 转透明底 PNG")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--tolerance", type=int, default=30, help="背景判定容差 (0-255)")
    ap.add_argument("--soft", type=int, default=25, help="边缘羽化过渡宽度")
    ap.add_argument("--mode", choices=["global", "flood", "unmix"], default="global")
    ap.add_argument("--t-low", type=float, default=0.08, help="unmix: 判定全透明的占比阈值")
    ap.add_argument("--t-high", type=float, default=0.72, help="unmix: 判定不透明的占比阈值")
    args = ap.parse_args()

    img = Image.open(args.input).convert("RGBA")
    bg = detect_bg(img)
    print(f"检测到背景色 RGB: {bg}")

    if args.mode == "flood":
        img = remove_flood(img, bg, args.tolerance)
    elif args.mode == "unmix":
        img = remove_unmix(img, bg, args.t_low, args.t_high)
    else:
        img = remove_global(img, bg, args.tolerance, args.tolerance + args.soft)

    img.save(args.output)
    print(f"已保存: {args.output}")


if __name__ == "__main__":
    main()
