# -*- coding: utf-8 -*-
"""生成应用启动图标：深绿底 + 薄荷频谱柱 + 青色高光（对应默认主题 mint_soda）。"""
import zlib, struct, math, os

SIZE = 192

def clamp(v, lo, hi):
    return max(lo, min(hi, v))

def lerp(a, b, t):
    return a + (b - a) * t

def main():
    bars = 9
    margin = 28
    usable = SIZE - margin * 2
    bar_w = usable / bars
    heights = [0.28, 0.42, 0.55, 0.72, 0.95, 0.78, 0.58, 0.40, 0.30]
    colors = [(158, 240, 26), (53, 208, 165), (10, 161, 161)]

    rows = []
    for y in range(SIZE):
        row = bytearray()
        for x in range(SIZE):
            # 背景：径向深绿
            dx, dy = x - SIZE / 2, y - SIZE / 2
            r = math.hypot(dx, dy) / (SIZE * 0.7)
            bg_r = lerp(15, 8, r)
            bg_g = lerp(42, 24, r)
            bg_b = lerp(34, 20, r)
            cr, cg, cb = bg_r, bg_g, bg_b

            # 圆角裁切
            corner = 36
            rx = min(x, SIZE - 1 - x)
            ry = min(y, SIZE - 1 - y)
            if rx < corner and ry < corner:
                d = math.hypot(corner - rx, corner - ry)
                if d > corner:
                    alpha = 0
                    row += bytes((int(cr), int(cg), int(cb), alpha))
                    continue

            # 频谱柱
            baseline = SIZE - margin
            for i, h in enumerate(heights):
                x0 = margin + i * bar_w + 4
                x1 = x0 + bar_w - 8
                top = baseline - h * usable
                if x0 <= x < x1 and top <= y < baseline:
                    t = i / (bars - 1)
                    if t < 0.5:
                        tt = t * 2
                        gr = lerp(colors[0][0], colors[1][0], tt)
                        gg = lerp(colors[0][1], colors[1][1], tt)
                        gb = lerp(colors[0][2], colors[1][2], tt)
                    else:
                        tt = (t - 0.5) * 2
                        gr = lerp(colors[1][0], colors[2][0], tt)
                        gg = lerp(colors[1][1], colors[2][1], tt)
                        gb = lerp(colors[1][2], colors[2][2], tt)
                    # 顶部高光
                    local = 1.0 - (y - top) / max(1.0, baseline - top)
                    cr = lerp(gr, 180, local * 0.35)
                    cg = lerp(gg, 255, local * 0.25)
                    cb = lerp(gb, 230, local * 0.2)
                # 柱顶圆角光点
                cxm = (x0 + x1) / 2
                if abs(x - cxm) < (x1 - x0) / 2 + 2 and abs(y - top) < 3:
                    cr = lerp(cr, 75, 0.5)
                    cg = lerp(cg, 219, 0.5)
                    cb = lerp(cb, 250, 0.5)

            row += bytes((int(clamp(cr, 0, 255)), int(clamp(cg, 0, 255)),
                          int(clamp(cb, 0, 255)), 255))
        rows.append(bytes(row))

    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)

    raw = b"".join(b"\x00" + r for r in rows)
    out = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                        "res", "mipmap-nodpi", "ic_launcher.png")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(out)
    print("icon:", os.path.normpath(dest), len(out), "bytes")

if __name__ == "__main__":
    main()
