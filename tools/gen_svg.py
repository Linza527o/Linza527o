#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 GitHub 个人主页（profile README）用的动画 SVG。

技法（思路来自 kevin258258/kevin258258 的 hollow-stone）：
  1. 一整块 ASCII 字符纹理（<text>，每行一个 <tspan>）铺满画布；
  2. 一个灰度"体积面具"（<mask>）决定哪些字符可见——这里画的是神经网络；
  3. 面具套两层带 SMIL 动画的 feTurbulence 位移贴图，图形边缘实时流动/侵蚀；
  4. 名字单独用一层"全密字符"纹理 + 独立面具，轮廓才实、看得清；
  5. 字符填充用渐变，再乘一层会动的颗粒噪点。
GitHub 用 <img> 引用 SVG 时 SMIL 动画照常播放，不需要任何 JS。

用法：
    python tools/gen_svg.py --user 你的GitHub用户名
    python tools/gen_svg.py --user 你的GitHub用户名 --name Linza --seed 42

产物：
    assets/field-light.svg   浅色主题
    assets/field-dark.svg    深色主题
    README.md                用 <picture> 按系统明暗自动切换
"""
from __future__ import annotations

import argparse
import math
import random
from pathlib import Path

# ---------------------------------------------------------------- 画布与字符网格
W, H = 900, 660
COLS, ROWS = 128, 60          # ASCII 网格：128 列 x 60 行
X0, Y0 = 34, 40               # 第一行基线位置
ROW_H = 10                    # 行距
TEXT_LEN = 832                # 每行被拉伸到的宽度
RAMP = " .,:;-=+*#%@"         # 由疏到密的字符阶梯（网络/场）
DENSE_RAMP = "-=+*#%@"        # 全密字符阶梯（名字用，轮廓才实）

THEMES = {
    "light": {
        "bg": "#ffffff",
        "ink": [("#0a2f6b", ".95"), ("#0969da", ".9"), ("#6639ba", ".9")],
        "grain_intercept": ".55",
    },
    "dark": {
        "bg": "#0d1117",
        "ink": [("#58a6ff", ".95"), ("#bc8cff", ".9"), ("#e6edf3", ".75")],
        "grain_intercept": ".45",
    },
}


# ---------------------------------------------------------------- 噪声（纯标准库）
def _hash(ix: int, iy: int, seed: int) -> float:
    h = (ix * 374761393 + iy * 668265263 + seed * 362437) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h ^= h >> 16
    return (h & 0xFFFFFF) / 0xFFFFFF


def vnoise(x: float, y: float, seed: int) -> float:
    ix, iy = math.floor(x), math.floor(y)
    fx, fy = x - ix, y - iy
    ux, uy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a, b = _hash(ix, iy, seed), _hash(ix + 1, iy, seed)
    c, d = _hash(ix, iy + 1, seed), _hash(ix + 1, iy + 1, seed)
    return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy


def fbm(x: float, y: float, seed: int, octaves: int = 4) -> float:
    total, amp, norm = 0.0, 1.0, 0.0
    for o in range(octaves):
        total += amp * vnoise(x, y, seed + o * 17)
        norm += amp
        x, y, amp = x * 2.03, y * 2.03, amp * 0.5
    return total / norm


def field(x: float, y: float, seed: int) -> float:
    """张量场质感：局部流向决定拉伸方向，叠一层大尺度斑块。"""
    ang = 0.5 + 1.4 * (fbm(x * 0.0018, y * 0.0018, seed + 7, 2) - 0.5)
    ca, sa = math.cos(ang), math.sin(ang)
    u = (x * ca + y * sa) * 0.011
    w = (-x * sa + y * ca) * 0.038
    streak = fbm(u, w, seed + 3, 3)
    blot = fbm(x * 0.0065, y * 0.0065, seed + 11, 4)
    return 0.58 * streak + 0.42 * blot


def ascii_rows(seed: int, ramp: str = RAMP) -> list[str]:
    """按排名（直方图均衡）量化：每个字符在画面里占比相同，不会出现整片空白。"""
    grid = [[field(X0 + c * TEXT_LEN / COLS, Y0 + r * ROW_H, seed) for c in range(COLS)]
            for r in range(ROWS)]
    flat = sorted(v for row in grid for v in row)
    n = len(flat)

    def rank(v: float) -> float:
        lo, hi = 0, n - 1
        while lo < hi:                      # 二分查找 v 在排序表里的位置
            mid = (lo + hi) // 2
            if flat[mid] < v:
                lo = mid + 1
            else:
                hi = mid
        return lo / (n - 1)

    rows = []
    for row in grid:
        chars = []
        for v in row:
            t = rank(v) ** 0.8               # 略偏向密字符，整体更"重"
            chars.append(ramp[min(len(ramp) - 1, int(t * len(ramp)))])
        rows.append("".join(chars))
    return rows


# ---------------------------------------------------------------- 神经网络面具
def network_svg(seed: int) -> str:
    rnd = random.Random(seed)
    layers = [3, 5, 5, 3]
    lx = [196, 364, 536, 704]
    cy, sp = 292, 62

    nodes: list[list[tuple[float, float]]] = []
    for li, n in enumerate(layers):
        nodes.append([
            (lx[li] + rnd.uniform(-8, 8),
             cy + (i - (n - 1) / 2) * sp + rnd.uniform(-8, 8))
            for i in range(n)
        ])

    edges = []
    for a, b in zip(nodes, nodes[1:]):
        for p in a:                                   # 每个节点只连下一层最近的 2 个
            near = sorted(b, key=lambda q: abs(q[1] - p[1]))[:2]
            edges += [(p, q) for q in near]
        for q in b:                                   # 再补几条长程连接
            if rnd.random() < 0.35:
                edges.append((rnd.choice(a), q))
    rnd.shuffle(edges)
    groups: list[list[tuple[tuple[float, float], tuple[float, float]]]] = [[], [], []]
    for i, e in enumerate(edges):
        groups[i % 3].append(e)

    out: list[str] = ['<ellipse cx="450" cy="292" rx="345" ry="208" fill="url(#haze)"/>']

    # 连线：三组虚线，各自朝不同方向、不同速度流动（信号沿网络传播）
    styles = [
        ("#f0f0f0", 7.0, "26 12", 38, 0, 2.4),
        ("#d0d0d0", 6.0, "18 16", 0, 34, 3.6),
        ("#b4b4b4", 8.0, "30 14", 44, 0, 5.2),
    ]
    for group, (gray, width, dash, a, b, dur) in zip(groups, styles):
        d = " ".join(f"M {p[0]:.1f} {p[1]:.1f} L {q[0]:.1f} {q[1]:.1f}" for p, q in group)
        out.append(
            f'<path d="{d}" fill="none" stroke="{gray}" stroke-width="{width}" '
            f'stroke-dasharray="{dash}" stroke-linecap="round">'
            f'<animate attributeName="stroke-dashoffset" from="{a}" to="{b}" '
            f'dur="{dur}s" repeatCount="indefinite"/></path>'
        )

    # 游离粒子：被同一层噪声位移带着晃
    for _ in range(16):
        x, y = rnd.uniform(120, 780), rnd.uniform(110, 470)
        r = rnd.uniform(5.0, 9.0)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" '
                   f'fill="{rnd.choice(["#8a8a8a", "#9c9c9c", "#aeaeae"])}"/>')

    # 节点：外环 + 会呼吸的实心核
    for col in nodes:
        for (x, y) in col:
            dur = rnd.uniform(3.2, 6.4)
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="36" fill="none" '
                       f'stroke="#b4b4b4" stroke-width="3.2"/>')
            out.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="22" fill="url(#node)">'
                f'<animate attributeName="r" values="19;25;19" dur="{dur:.2f}s" '
                f'repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" '
                f'keySplines=".45 0 .55 1;.45 0 .55 1"/></circle>'
            )
    return "\n".join(out)


# ---------------------------------------------------------------- 组装
def build_svg(theme: str, seed: int, name: str) -> str:
    t = THEMES[theme]
    tspans = "".join(
        f'<tspan x="{X0}" y="{Y0 + r * ROW_H}" textLength="{TEXT_LEN}" '
        f'lengthAdjust="spacingAndGlyphs">{row}</tspan>'
        for r, row in enumerate(ascii_rows(seed))
    )
    tspans_dense = "".join(
        f'<tspan x="{X0}" y="{Y0 + r * ROW_H}" textLength="{TEXT_LEN}" '
        f'lengthAdjust="spacingAndGlyphs">{row}</tspan>'
        for r, row in enumerate(ascii_rows(seed, DENSE_RAMP))
    )
    stops = "".join(
        f'<stop offset="{o}" stop-color="{c}" stop-opacity="{a}"/>'
        for o, (c, a) in zip(("0", ".5", "1"), t["ink"])
    )
    net = network_svg(seed)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs>
<filter id="warp" x="0" y="0" width="{W}" height="{H}" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB">
<feTurbulence type="fractalNoise" baseFrequency=".004 .007" numOctaves="2" seed="37" result="continental"><animate attributeName="baseFrequency" values=".004 .007;.007 .004;.003 .009;.004 .007" dur="11.3s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.3333;0.6667;1" keySplines=".45 0 .55 1;.45 0 .55 1;.45 0 .55 1"/></feTurbulence>
<feTurbulence type="fractalNoise" baseFrequency=".013 .012" numOctaves="1" seed="83" result="erosion"><animate attributeName="baseFrequency" values=".013 .012;.006 .016;.011 .007;.013 .012" dur="17.3s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.3333;0.6667;1" keySplines=".45 0 .55 1;.45 0 .55 1;.45 0 .55 1"/></feTurbulence>
<feComposite in="continental" in2="erosion" operator="arithmetic" k1="0" k2=".75" k3=".25" k4="0" result="field"/>
<feDisplacementMap in="SourceGraphic" in2="field" scale="45" xChannelSelector="R" yChannelSelector="G"><animate attributeName="scale" values="45;22;75;45" dur="23.7s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.3333;0.6667;1" keySplines=".45 0 .55 1;.45 0 .55 1;.45 0 .55 1"/></feDisplacementMap>
</filter>
<filter id="shimmer" x="180" y="490" width="540" height="160" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB">
<feTurbulence type="fractalNoise" baseFrequency=".014 .03" numOctaves="2" seed="5" result="heat"><animate attributeName="baseFrequency" values=".014 .03;.022 .018;.014 .03" dur="9.7s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines=".45 0 .55 1;.45 0 .55 1"/></feTurbulence>
<feDisplacementMap in="SourceGraphic" in2="heat" scale="8" xChannelSelector="R" yChannelSelector="G"><animate attributeName="scale" values="8;16;5;8" dur="13.9s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.3333;0.6667;1" keySplines=".45 0 .55 1;.45 0 .55 1;.45 0 .55 1"/></feDisplacementMap>
</filter>
<filter id="grain" x="0" y="0" width="{W}" height="{H}" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB">
<feTurbulence type="fractalNoise" baseFrequency=".025 .04" numOctaves="2" seed="16" result="noise"><animate attributeName="baseFrequency" values=".025 .04;.038 .022;.025 .04" dur="31.2s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines=".45 0 .55 1;.45 0 .55 1"/></feTurbulence>
<feColorMatrix in="noise" type="saturate" values="0"/>
<feComponentTransfer result="grain"><feFuncR type="linear" slope=".8" intercept="{t["grain_intercept"]}"/><feFuncG type="linear" slope=".8" intercept="{t["grain_intercept"]}"/><feFuncB type="linear" slope=".8" intercept="{t["grain_intercept"]}"/><feFuncA type="linear" slope="0" intercept="1"/></feComponentTransfer>
<feComposite in="SourceGraphic" in2="grain" operator="arithmetic" k1="1" k2="0" k3="0" k4="0"/>
</filter>
<linearGradient id="ink" x1="0" y1="0" x2="1" y2="1">{stops}</linearGradient>
<radialGradient id="node"><stop offset="0" stop-color="#ffffff"/><stop offset=".6" stop-color="#e4e4e4"/><stop offset="1" stop-color="#8c8c8c"/></radialGradient>
<radialGradient id="haze"><stop offset="0" stop-color="#2e2e2e"/><stop offset=".62" stop-color="#141414"/><stop offset="1" stop-color="#000000"/></radialGradient>
<text id="ascii" font-family="monospace" font-size="11" font-weight="700" xml:space="preserve">{tspans}</text>
<text id="ascii-dense" font-family="monospace" font-size="11" font-weight="700" xml:space="preserve">{tspans_dense}</text>
<mask id="volume" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}">
<rect width="{W}" height="{H}" fill="#000000"/>
<g filter="url(#warp)">
<g>
<animateTransform attributeName="transform" type="rotate" values="-6 450 292;5 450 292;-3 450 292;-6 450 292" dur="31.7s" repeatCount="indefinite"/>
{net}
</g>
</g>
</mask>
<mask id="wordmark" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}">
<rect width="{W}" height="{H}" fill="#000000"/>
<g filter="url(#shimmer)">
<text x="450" y="612" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace" font-size="128" font-weight="700" text-anchor="middle" fill="#ffffff" stroke="#ffffff" stroke-width="4" stroke-linejoin="round" letter-spacing="12">{name}</text>
</g>
</mask>
</defs>
<rect width="{W}" height="{H}" fill="{t["bg"]}"/>
<use xlink:href="#ascii" fill="url(#ink)" filter="url(#grain)" mask="url(#volume)"/>
<use xlink:href="#ascii-dense" fill="url(#ink)" mask="url(#wordmark)"/>
</svg>
'''


def build_readme(user: str, name: str) -> str:
    base = f"https://raw.githubusercontent.com/{user}/{user}/main/assets"
    return f'''<picture>
  <source media="(prefers-color-scheme: dark)" srcset="{base}/field-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="{base}/field-light.svg">
  <img src="{base}/field-light.svg" width="900" alt="{name} — 由 ASCII 字符构成、随噪声场实时流动的神经网络">
</picture>
'''


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description="生成 GitHub 个人主页动画 SVG")
    ap.add_argument("--user", default="Linza527o", help="你的 GitHub 用户名（写进 README 的图片地址）")
    ap.add_argument("--name", default="Linza", help="图形里显示的名字")
    ap.add_argument("--seed", type=int, default=7, help="随机种子：换一张纹理/网络布局")
    args = ap.parse_args()

    assets = root / "assets"
    assets.mkdir(exist_ok=True)
    for theme in ("light", "dark"):
        p = assets / f"field-{theme}.svg"
        p.write_text(build_svg(theme, args.seed, args.name), encoding="utf-8", newline="\n")
        print(f"wrote {p}  ({p.stat().st_size} bytes)")
    readme = root / "README.md"
    readme.write_text(build_readme(args.user, args.name), encoding="utf-8", newline="\n")
    print(f"wrote {readme}")


if __name__ == "__main__":
    main()
