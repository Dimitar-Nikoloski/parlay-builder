"""Draws the SWISH list app icons (ball dropping into a rim + net) as PNGs, no image library needed.
Usage: python scripts/make_icons.py site/icons"""
import sys, os, math, zlib, struct

OUT = sys.argv[1] if len(sys.argv) > 1 else 'site/icons'
os.makedirs(OUT, exist_ok=True)
BG = (21, 23, 26); ORANGE = (228, 89, 15); SEAM = (90, 32, 6); NET = (236, 235, 230)

def seg_dist(px, py, ax, ay, bx, by):
    vx, vy, wx, wy = bx - ax, by - ay, px - ax, py - ay
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / (vx * vx + vy * vy)))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))

def draw(size, pad):
    """pad: fraction of the canvas kept empty on each side (maskable icons need ~0.1+)."""
    s = 1 - 2 * pad
    T = lambda x, y: (pad + x * s, pad + y * s)          # artwork coords (0..1) -> canvas
    bcx, bcy = T(0.5, 0.33); br = 0.19 * s                # ball
    rcx, rcy = T(0.5, 0.63); rrx, rry = 0.27 * s, 0.06 * s  # rim
    net = []
    tops = [0.25, 0.37, 0.5, 0.63, 0.75]; bots = [0.36, 0.43, 0.5, 0.57, 0.64]
    for a, b in zip(tops, bots): net.append((*T(a, 0.66), *T(b, 0.88)))
    for (a, b) in [(0.25, 0.43), (0.37, 0.57), (0.5, 0.64), (0.5, 0.36), (0.63, 0.43), (0.75, 0.57)]:
        net.append((*T(a, 0.66), *T(b, 0.88)))
    net.append((*T(0.33, 0.77), *T(0.67, 0.77)))
    lw = 0.011 * s
    SS = 3
    rows = []
    for j in range(size):
        row = bytearray([0])
        for i in range(size):
            acc = [0, 0, 0]
            for sj in range(SS):
                for si in range(SS):
                    x = (i + (si + .5) / SS) / size; y = (j + (sj + .5) / SS) / size
                    c = BG
                    # net (behind the rim)
                    if y > rcy and any(seg_dist(x, y, *n) < lw for n in net): c = NET
                    # rim stroke
                    dx, dy = x - rcx, y - rcy
                    e = math.hypot(dx / rrx, dy / rry)
                    g = math.hypot(dx / rrx ** 2, dy / rry ** 2) / max(e, 1e-9)   # gradient length -> true distance
                    if abs(e - 1) / max(g, 1e-9) < 0.016 * s: c = ORANGE
                    # ball (in front, above the rim)
                    d = math.hypot(x - bcx, y - bcy)
                    if d < br:
                        c = ORANGE
                        seam = abs(x - bcx) < lw or abs(y - bcy) < lw
                        for cx in (bcx - br * 1.25, bcx + br * 1.25):
                            if abs(math.hypot(x - cx, y - bcy) - br * 1.0) < lw: seam = True
                        if seam: c = SEAM
                    acc[0] += c[0]; acc[1] += c[1]; acc[2] += c[2]
            n = SS * SS
            row += bytes((acc[0] // n, acc[1] // n, acc[2] // n))
        rows.append(bytes(row))
    raw = b''.join(rows)
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')

for name, size, pad in [('icon-192.png', 192, 0.08), ('icon-512.png', 512, 0.08), ('maskable-512.png', 512, 0.18), ('apple-touch-icon.png', 180, 0.12)]:
    open(os.path.join(OUT, name), 'wb').write(draw(size, pad))
    print('wrote', name)
