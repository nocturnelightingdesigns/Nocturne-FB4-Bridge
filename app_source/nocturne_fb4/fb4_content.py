"""
Drawn stand-ins for the Pangolin FB4 Beam Content Pack 1.0 (Full pack layout).

The real cue files are encrypted, so every cue here is drawn in code to follow the
pack's published layout:

  Pages 1-4  (240 cues each): 20 base shapes x 12 colour blocks of 20 cues.
     Page 1 Simples (smooth), 2 Textured, 3 Lined Points, 4 Points.
     Block order: White, Red, Orange, Yellow, Teal, Cyan, Light Blue, Dark Blue,
                  Purple, Magenta, Pink, Negative Space White.
  Pages 5-10 (100 cues each): Sheets, Waves, Cones, Spokes, Points, Mixed.
     Approximations: 10 colour rows x 10 complexity steps.

Load your ILDA export in the app (Content...) to show the real cues instead.

A cue is returned as a list of "strokes". Each stroke is a list of (x, y) in -1..1
plus a colour, a closed flag and a texture. render_points() turns strokes into the
laser point stream (x, y, r, g, b) with blanked jumps between strokes.
"""
import math

WHITE = (1.0, 1.0, 1.0)
BLOCK_COLOURS = [
    ("White", WHITE),
    ("Red", (1.0, 0.0, 0.0)),
    ("Orange", (1.0, 0.45, 0.0)),
    ("Yellow", (1.0, 0.9, 0.0)),
    ("Teal", (0.0, 0.8, 0.55)),
    ("Cyan", (0.0, 1.0, 1.0)),
    ("Light Blue", (0.3, 0.6, 1.0)),
    ("Dark Blue", (0.0, 0.0, 1.0)),
    ("Purple", (0.55, 0.0, 1.0)),
    ("Magenta", (1.0, 0.0, 1.0)),
    ("Pink", (1.0, 0.3, 0.6)),
    ("Negative Space White", WHITE),
]
ROW_COLOURS = [
    (1.0, 0.0, 0.0), (1.0, 0.25, 0.0), (1.0, 0.5, 0.0), (1.0, 0.85, 0.0),
    (0.2, 1.0, 0.0), (0.0, 1.0, 1.0), (0.1, 0.3, 1.0), (0.8, 0.0, 1.0), (1.0, 0.0, 1.0), WHITE,
]
SIMPLE_NAMES = [
    "Circle", "Line", "Triangle", "Square", "Sine 1", "Sine 4", "Square wave",
    "Zigzag", "Dots row", "Dots cross", "Bars", "Open square", "Plus", "X",
    "Star", "Crosshair", "Round X", "Sharp X", "Flower", "Spirograph",
]
PAGE_NAMES = {1: "Simples", 2: "Simples Textured", 3: "Simples Lined Points", 4: "Simples Points",
              5: "Sheets", 6: "Waves", 7: "Cones", 8: "Spokes", 9: "Points", 10: "Mixed"}
TEXTURE_FOR_PAGE = {1: "smooth", 2: "textured", 3: "lined", 4: "points"}


class Stroke:
    __slots__ = ("pts", "colour", "closed", "texture", "accent")

    def __init__(self, pts, colour=WHITE, closed=False, texture="smooth", accent=None):
        self.pts, self.colour, self.closed, self.texture, self.accent = pts, colour, closed, texture, accent


# ------------------------------------------------------------------ geometry helpers
def circle(cx, cy, rx, ry=None, n=64, start=0.0, sweep=2 * math.pi):
    ry = rx if ry is None else ry
    return [(cx + rx * math.cos(start + sweep * i / n), cy + ry * math.sin(start + sweep * i / n))
            for i in range(n + 1)]


def polar(fn, n=240):
    out = []
    for i in range(n + 1):
        a = 2 * math.pi * i / n
        r = fn(a)
        out.append((r * math.cos(a), r * math.sin(a)))
    return out


def rot(pts, ang, cx=0.0, cy=0.0):
    c, s = math.cos(ang), math.sin(ang)
    return [(cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c) for x, y in pts]


def wave(fn, x0=-0.9, x1=0.9, n=160):
    return [(x0 + (x1 - x0) * i / n, fn(x0 + (x1 - x0) * i / n)) for i in range(n + 1)]


def plus_outline(arm, ext):
    a, e = arm / 2, ext
    return [(-a, e), (a, e), (a, a), (e, a), (e, -a), (a, -a), (a, -e), (-a, -e),
            (-a, -a), (-e, -a), (-e, a), (-a, a), (-a, e)]


# ------------------------------------------------------------------ the 20 base shapes
def simple_shape(i):
    """Return list of (pts, closed) for base shape i (0..19)."""
    if i == 0:
        return [(circle(0, 0, 0.9, n=96), True)]
    if i == 1:
        return [([(-0.9, 0.0), (0.9, 0.0)], False)]
    if i == 2:
        return [([(0, 0.8), (0.85, -0.6), (-0.85, -0.6), (0, 0.8)], True)]
    if i == 3:
        return [([(-0.7, 0.7), (0.7, 0.7), (0.7, -0.7), (-0.7, -0.7), (-0.7, 0.7)], True)]
    if i == 4:
        return [(wave(lambda x: 0.75 * math.sin(math.pi * x / 0.9)), False)]
    if i == 5:
        return [(wave(lambda x: 0.85 * math.sin(4 * math.pi * x / 0.9), n=240), False)]
    if i == 6:
        pts, w = [], 1.8 / 8
        for k in range(8):
            x0 = -0.9 + k * w
            y = 0.8 if k % 2 == 0 else -0.8
            pts += [(x0, -y), (x0, y), (x0 + w, y)]
        pts.append((0.9, -0.8 if pts[-1][1] > 0 else 0.8))
        return [(pts, False)]
    if i == 7:
        return [([(-0.9 + 1.8 * k / 9, 0.8 if k % 2 else -0.8) for k in range(10)], False)]
    if i == 8:
        return [(circle(x, 0, 0.11, n=24), True) for x in (-0.72, -0.36, 0.0, 0.36, 0.72)]
    if i == 9:
        return [(circle(x, y, 0.13, n=24), True) for x, y in ((0, 0.75), (0.75, 0), (0, -0.75), (-0.75, 0))]
    if i == 10:
        return [([(x, 0.45), (x, -0.45)], False) for x in (-0.75, -0.45, -0.15, 0.15, 0.45, 0.75)]
    if i == 11:
        return [([(-0.55, 0.75), (0.55, 0.75)], False), ([(0.75, 0.55), (0.75, -0.55)], False),
                ([(0.55, -0.75), (-0.55, -0.75)], False), ([(-0.75, -0.55), (-0.75, 0.55)], False)]
    if i == 12:
        return [(plus_outline(0.55, 0.85), True)]
    if i == 13:
        return [([(-0.75, -0.75), (0.75, 0.75)], False), ([(-0.75, 0.75), (0.75, -0.75)], False)]
    if i == 14:
        pts = []
        for k in range(11):
            r = 0.9 if k % 2 == 0 else 0.37
            a = math.pi / 2 + k * math.pi / 5
            pts.append((r * math.cos(a), r * math.sin(a)))
        return [(pts, True)]
    if i == 15:
        return [([(-0.9, 0), (-0.17, 0)], False), ([(0.17, 0), (0.9, 0)], False),
                ([(0, 0.9), (0, 0.14)], False), ([(0, -0.14), (0, -0.9)], False),
                (circle(0, 0, 0.17, 0.13, n=32), True)]
    if i == 16:
        return [(polar(lambda a: 0.6 + 0.28 * math.cos(4 * (a - math.pi / 4))), True)]
    if i == 17:
        return [(rot(plus_outline(0.5, 0.9), math.pi / 4), True)]
    if i == 18:
        return [(polar(lambda a: 0.88 * math.cos(4 * a), n=400), True)]
    if i == 19:
        return [(rot(circle(0, 0, 0.88, 0.38, n=72), k * math.pi / 5), True) for k in range(5)]
    return []


# ------------------------------------------------------------------ pages 5-10 (approximations)
def family_strokes(page, cue, beat):
    """Animated approximations for pages 5-10. beat = musical beats elapsed (cue speed applied)."""
    row, v = (cue - 1) // 10, (cue - 1) % 10
    col = ROW_COLOURS[row % len(ROW_COLOURS)]
    ph = beat * 2 * math.pi / 4.0  # one cycle per bar of 4 beats
    n = v + 2
    out = []
    if page == 5:  # Sheets: lines that sweep
        style = v % 3
        for k in range(n):
            f = (k + 0.5) / n
            if style == 0:
                y = -0.8 + 1.6 * f
                off = 0.25 * math.sin(ph + k)
                out.append(Stroke([(-0.85 + off, y), (0.85 + off, y)], col))
            elif style == 1:
                a = math.pi * f + 0.4 * math.sin(ph)
                out.append(Stroke([(0, -0.85), (0.9 * math.cos(a), -0.85 + 0.9 * math.sin(a))], col))
            else:
                x = -0.8 + 1.6 * f + 0.2 * math.sin(ph)
                out.append(Stroke([(x - 0.3, -0.7), (x + 0.3, 0.7)], col))
    elif page == 6:  # Waves
        amp = 0.3 + 0.05 * v
        freq = 1 + v % 5
        for k in range(1 + v // 4):
            out.append(Stroke(wave(lambda x, k=k: amp * math.sin(freq * math.pi * x + ph + k) + 0.25 * (k - v // 8),
                                   n=200), col))
    elif page == 7:  # Cones: circles
        cnt = 1 + v % 5
        for k in range(cnt):
            if cnt == 1:
                r = 0.3 + 0.06 * v + 0.1 * math.sin(ph)
                out.append(Stroke(circle(0, 0, r, n=72), col, True))
            else:
                a = ph / 2 + 2 * math.pi * k / cnt
                out.append(Stroke(circle(0.55 * math.cos(a), 0.55 * math.sin(a), 0.22, n=40), col, True))
    elif page == 8:  # Spokes: radial lines rotating
        for k in range(n):
            a = ph / 2 + 2 * math.pi * k / n
            out.append(Stroke([(0.15 * math.cos(a), 0.15 * math.sin(a)), (0.9 * math.cos(a), 0.9 * math.sin(a))], col))
    elif page == 9:  # Points: dot patterns
        pts = []
        cnt = 4 + 2 * v
        for k in range(cnt):
            a = ph / 2 + 2 * math.pi * k / cnt
            r = 0.75 if k % 2 == 0 or v < 3 else 0.45
            pts.append((r * math.cos(a), r * math.sin(a)))
        out.append(Stroke(pts, col, texture="points"))
    elif page == 10:  # Mixed
        out.append(Stroke(circle(0, 0, 0.35 + 0.04 * v, n=60), col, True))
        for k in range(2 + v % 6):
            a = -ph / 2 + 2 * math.pi * k / (2 + v % 6)
            out.append(Stroke([(0.5 * math.cos(a), 0.5 * math.sin(a)), (0.9 * math.cos(a), 0.9 * math.sin(a))], col))
    return out


def cue_strokes(page, cue, beat=0.0):
    """Strokes for a page/cue, or [] when the slot is empty / 'no output'."""
    if page <= 0 or cue <= 0:
        return []
    if 1 <= page <= 4:
        if cue > 240:
            return []
        block, shape = (cue - 1) // 20, (cue - 1) % 20
        name, col = BLOCK_COLOURS[block]
        tex = TEXTURE_FOR_PAGE[page]
        if name == "Negative Space White":
            tex = "negative" if tex == "smooth" else tex
        accent = WHITE if block not in (0, 11) else None
        return [Stroke(p, col, closed, tex, accent) for p, closed in simple_shape(shape)]
    if 5 <= page <= 10:
        if cue > 100:
            return []
        return family_strokes(page, cue, beat)
    return []


def cue_name(page, cue):
    if 1 <= page <= 4 and 1 <= cue <= 240:
        return "%s / %s %s" % (PAGE_NAMES[page], BLOCK_COLOURS[(cue - 1) // 20][0], SIMPLE_NAMES[(cue - 1) % 20])
    if 5 <= page <= 10 and 1 <= cue <= 100:
        return "%s / row %d step %d" % (PAGE_NAMES[page], (cue - 1) // 10 + 1, (cue - 1) % 10 + 1)
    return "empty"


# ------------------------------------------------------------------ point rendering
def _resample(pts, closed, spacing):
    if len(pts) < 2:
        return list(pts)
    seq = list(pts)
    if closed and seq[0] != seq[-1]:
        seq.append(seq[0])
    out = [seq[0]]
    for (x0, y0), (x1, y1) in zip(seq, seq[1:]):
        d = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(math.ceil(d / spacing)))
        for s in range(1, steps + 1):
            t = s / steps
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    return out


def render_points(strokes, max_points=1800):
    """Strokes -> list of (x, y, r, g, b) with r,g,b in 0..1; blanked jumps between strokes."""
    out = []
    for st in strokes:
        tex = st.texture
        spacing = {"smooth": 0.03, "negative": 0.03, "textured": 0.09, "lined": 0.16, "points": 0.18}.get(tex, 0.03)
        pts = _resample(st.pts, st.closed, spacing) if tex != "points" or len(st.pts) > 1 else list(st.pts)
        if not pts:
            continue
        x0, y0 = pts[0]
        out += [(x0, y0, 0.0, 0.0, 0.0)] * 3  # blank, let galvos settle
        for i, (x, y) in enumerate(pts):
            c = st.colour
            if st.accent and (i // 6) % 7 == 0:
                c = st.accent
            if tex == "negative" and (i // 5) % 3 == 0:
                out.append((x, y, 0.0, 0.0, 0.0))
                continue
            if tex == "points":
                out.append((x, y, 0.0, 0.0, 0.0))
                out += [(x, y) + c] * 3
                out.append((x, y, 0.0, 0.0, 0.0))
                continue
            dwell = 1
            if tex == "textured" and i % 2 == 0:
                dwell = 2
            elif tex == "lined":
                dwell = 3
            out += [(x, y) + c] * dwell
        xl, yl = pts[-1]
        out += [(xl, yl, 0.0, 0.0, 0.0)] * 2
    if len(out) > max_points:
        step = len(out) / max_points
        out = [out[int(i * step)] for i in range(max_points)]
    return out


# ------------------------------------------------------------------ test frames (setup mode)
def test_frame_strokes(n):
    if n <= 0:
        return []
    k = (n - 1) % 4
    if k == 0:  # border + centre cross
        return [Stroke([(-1, 1), (1, 1), (1, -1), (-1, -1), (-1, 1)], WHITE, True),
                Stroke([(-0.2, 0), (0.2, 0)], (1, 0, 0)), Stroke([(0, -0.2), (0, 0.2)], (0, 1, 0))]
    if k == 1:  # circle + UP arrow, shows orientation
        return [Stroke(circle(0, 0, 0.95, n=96), WHITE, True),
                Stroke([(0, -0.5), (0, 0.6), (-0.2, 0.35)], (0, 1, 0)), Stroke([(0, 0.6), (0.2, 0.35)], (0, 1, 0))]
    if k == 2:  # grid
        s = []
        for g in (-1, -0.5, 0, 0.5, 1):
            s.append(Stroke([(g, -1), (g, 1)], (0, 0.6, 1)))
            s.append(Stroke([(-1, g), (1, g)], (0, 0.6, 1)))
        return s
    return [Stroke([(-1, 1), (1, 1), (1, -1), (-1, -1), (-1, 1)], (1, 1, 0), True),
            Stroke([(-1, 1), (1, -1)], (1, 1, 0)), Stroke([(-1, -1), (1, 1)], (1, 1, 0))]
