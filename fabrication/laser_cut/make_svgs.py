"""Generate laser-cut SVGs (units: mm). Red hairline = cut, blue = score/engrave."""
import math
CUT = 'fill="none" stroke="#FF0000" stroke-width="0.1"'
SCORE = 'fill="none" stroke="#0000FF" stroke-width="0.1"'
NOTE = 'font-family="Arial" font-size="3" fill="#000000"'

def svg(w, h, body, title):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">\n'
            f'<title>{title}</title>\n{body}\n</svg>\n')

def heart(cx, cy, width, n=360):
    s = width / 32.0
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * s, cy - y * s))
    return "M" + " L".join(f"{x:.2f},{y:.2f}" for x, y in pts) + " Z"

def rrect(x, y, w, h, r):
    return (f"M{x+r},{y} H{x+w-r} A{r},{r} 0 0 1 {x+w},{y+r} V{y+h-r} A{r},{r} 0 0 1 {x+w-r},{y+h} "
            f"H{x+r} A{r},{r} 0 0 1 {x},{y+h-r} V{y+r} A{r},{r} 0 0 1 {x+r},{y} Z")

def circle(cx, cy, d, style=CUT):
    return f'<circle cx="{cx}" cy="{cy}" r="{d/2:.2f}" {style}/>'

# 1) CPR heart, 3 mm red acrylic, 80 mm wide
W, H = 100, 95
body = (f'<path d="{heart(50, 47, 80)}" {CUT}/>')
open("cpr_heart_acrylic.svg", "w").write(svg(W, H, body, "CPR heart (acrylic)"))

# 2) Felt backing heart, 115 mm wide (laser-cut felt or print as a hand-cutting template)
W, H = 135, 125
body = (f'<path d="{heart(67.5, 61, 115)}" {CUT}/>')
open("cpr_heart_felt_backing.svg", "w").write(svg(W, H, body, "CPR heart felt backing"))

# 3) IV bag: front panel, spacer frame, back panel (3 mm clear acrylic), side by side
pw, ph, r = 90, 140, 12
gap = 10
W, H = 3 * pw + 4 * gap, ph + 40
parts = []
labels = ["Front panel (encoder side)", "Spacer frame", "Back panel"]
for i in range(3):
    x0, y0 = gap + i * (pw + gap), 25
    parts.append(f'<path d="{rrect(x0, y0, pw, ph, r)}" {CUT}/>')
    # hanger slot at the top
    parts.append(f'<path d="{rrect(x0 + pw/2 - 12, y0 + 6, 24, 6, 3)}" {CUT}/>')
    # four corner bolts (M3 clearance) that clamp the three layers
    for dx, dy in [(8, 22), (pw - 8, 22), (8, ph - 8), (pw - 8, ph - 8)]:
        parts.append(circle(x0 + dx, y0 + dy, 3.2))
    if i == 0:
        # encoder shaft hole and breakout mounting holes, lower centre
        ex, ey = x0 + pw/2, y0 + ph - 32
        parts.append(circle(ex, ey, 7.5))
        for dx, dy in [(-10, -10), (10, -10), (-10, 10), (10, 10)]:
            parts.append(circle(ex + dx, ey + dy, 2.7))
        # fill-level graduations (score) and "IV" label
        for k in range(6):
            yy = y0 + 28 + k * 12
            parts.append(f'<line x1="{x0+12}" y1="{yy}" x2="{x0 + (30 if k % 2 == 0 else 22)}" y2="{yy}" {SCORE}/>')
        ix, iy = x0 + pw - 30, y0 + 30
        parts.append(f'<path d="M{ix},{iy} V{iy+12} M{ix+5},{iy} L{ix+10},{iy+12} L{ix+15},{iy}" {SCORE}/>')
    if i == 1:
        # pocket for the blue "fluid" insert
        parts.append(f'<path d="{rrect(x0 + 15, y0 + 18, pw - 30, ph - 36, 8)}" {CUT}/>')
open("iv_bag_panels.svg", "w").write(svg(W, H, "\n".join(parts), "IV bag panels"))
print("ok")
