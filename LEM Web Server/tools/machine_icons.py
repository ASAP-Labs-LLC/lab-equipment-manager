"""The machine drawings in static/img/machines (LEM v5; Ryan, 2026-12-10:
"do it head on, simple white icons that give the vibe of the machine").

Edit a drawing here and run `python tools/machine_icons.py`; never edit the
SVG files by hand (tests/test_machine_icons.py holds them to this output).

Each machine is drawn straight from the front on one 100 x 100 grid, every
machine standing on the same floor line (y = 90). White shapes; the details
(screens, seams, slots, keys) are CUT OUT through an SVG mask, so the card
shows through them in either theme. A few machines carry a hint of what they
measure, drawn white inside their screen: a spectrum (ERASPEC), two spectra
(MIR+NIR), a gauge (ERAVAP, vapour pressure), a flame (flash point), a
snowflake (cloud and pour point), a pressure drop (PetroOxy), a drop (SVM).
"""
import math
import os
import sys

#: where LEM serves them; `python tools/machine_icons.py` rewrites every file
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "img", "machines")
W, K = "#ffffff", "#000000"


def rect(c, x, y, w, h, rx=0):
    return '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x, y, w, h, rx, c)


def circ(c, cx, cy, r):
    return '<circle cx="%g" cy="%g" r="%g" fill="%s"/>' % (cx, cy, r, c)


def path(c, d):
    return '<path d="%s" fill="%s"/>' % (d, c)


def stroke(c, d, w=2.2):
    return ('<path d="%s" fill="none" stroke="%s" stroke-width="%g" stroke-linecap="round" '
            'stroke-linejoin="round"/>' % (d, c, w))


def frame(c, x, y, w, h, rx=0, sw=2):
    return ('<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="none" stroke="%s" stroke-width="%g"/>'
            % (x, y, w, h, rx, c, sw))


def flame(c, cx, top, h):
    """A flame `h` tall whose tip is at (cx, top), with its heart cut out."""
    s = h / 30.0
    def p(x, y):
        return "%g %g" % (cx + x * s, top + y * s)
    outer = ("M" + p(0, 0) + " C" + p(6, 8) + " " + p(11, 13) + " " + p(11, 20)
             + " A%g %g 0 0 1 " % (11 * s, 11 * s) + p(-11, 20)
             + " C" + p(-11, 14) + " " + p(-6, 11) + " " + p(-4, 5)
             + " C" + p(-2, 9) + " " + p(-1, 11) + " " + p(1, 12)
             + " C" + p(2, 8) + " " + p(2, 4) + " " + p(0, 0) + " Z")
    heart = ("M" + p(0, 15) + " C" + p(3, 19) + " " + p(5, 21) + " " + p(5, 24)
             + " A%g %g 0 0 1 " % (5 * s, 5 * s) + p(-5, 24)
             + " C" + p(-5, 21) + " " + p(-3, 19) + " " + p(0, 15) + " Z")
    return path(c, outer) + path(K if c == W else W, heart)


def snowflake(c, cx, cy, r, sw=2):
    out = []
    for a in (90, 30, -30):
        t = math.radians(a)
        dx, dy = r * math.cos(t), r * math.sin(t)
        out.append(stroke(c, "M%g %g L%g %g" % (cx - dx, cy - dy, cx + dx, cy + dy), sw))
        for sgn in (1, -1):   # a small V near each tip
            ex, ey = cx + sgn * dx * 0.62, cy + sgn * dy * 0.62
            for b in (a + 40, a - 40):
                u = math.radians(b)
                out.append(stroke(c, "M%g %g L%g %g" % (ex, ey, ex + sgn * 0.35 * r * math.cos(u),
                                                         ey + sgn * 0.35 * r * math.sin(u)), sw * 0.85))
    return "".join(out)


def eralytics(screen):
    """ERASPEC / ERAVAP: the tall body with its screen, the small block at
    its foot on the left, and the sample bottle on the right with its tube."""
    return [
        rect(W, 20, 10, 55, 80, 5),
        rect(W, 7, 64, 11, 26, 2),
        rect(K, 26, 16, 43, 46, 2.5),
        *screen,
        rect(K, 45.5, 71, 4, 11, 2),
        circ(K, 70.5, 40, 2.2),
        stroke(W, "M75 40 C 84 40, 87.5 50, 87 62", 1.8),
        rect(W, 81, 71, 12, 19, 2.5),
        rect(W, 84, 65.5, 6, 6.5, 1),
        rect(W, 83, 62, 8, 4.5, 1.2),
        rect(K, 83, 79, 8, 1.6, 0.8),
    ]


SPEC = {
    # the GC: the oven door on the left, the control column on the right
    # (a display over a keypad), the inlet cover on top
    "agilent-6890": [
        rect(W, 12, 21, 46, 8, 2),
        rect(W, 8, 31, 84, 59, 3),
        frame(K, 13, 36, 45, 49, 1.5, 2),
        rect(K, 26, 41, 19, 3, 1.5),
        rect(K, 64, 37, 23, 10, 1.5),
        *[rect(K, 65 + c * 7.5, 53 + r * 7.5, 4.5, 4, 1) for r in range(4) for c in range(3)],
    ],
    # the coulometer: the low console (display, printer, keys) and the
    # titration cell on its stand, its level cut across the glass
    "aquamax": [
        rect(W, 5, 64, 65, 26, 4),
        rect(W, 72, 74, 23, 16, 3),
        rect(K, 11, 70, 28, 9, 1.5),
        rect(K, 46, 70, 18, 3, 1.5),
        *[rect(K, 11 + i * 7.5, 83, 4.5, 3, 1) for i in range(4)],
        rect(W, 74, 42, 19, 30, 7),
        rect(W, 79.5, 30, 8, 13, 1.5),
        rect(W, 77.5, 25, 12, 6, 1.5),
        rect(W, 90, 18, 3, 30, 1.5),
        rect(K, 76, 57, 15, 2, 1),
    ],
    "eraspec": eralytics([
        stroke(W, "M29 52 L33 50 L37 38 L41 53 L45 45 L49 28 L53 51 L57 46 L61 40 L66 50", 2.2),
    ]),
    "eraspec-mir-nir": eralytics([
        stroke(W, "M29 33 L34 31 L38 22 L42 34 L46 28 L50 21 L54 33 L59 29 L66 32", 2),
        stroke(W, "M29 55 L34 54 L38 46 L42 56 L47 49 L51 41 L55 55 L60 51 L66 55", 2),
    ]),
    "eravap": eralytics([
        stroke(W, "M33 50 A 14.5 14.5 0 0 1 62 50", 2.6),
        stroke(W, "M47.5 50 L56 38", 2.6),
        circ(W, 47.5, 50, 2.8),
    ]),
    # the flash point tester: tall and narrow, a portrait screen, the lid on top
    "grabner": [
        rect(W, 36, 9, 28, 6, 2),
        rect(W, 25, 16, 50, 74, 5),
        rect(K, 31, 23, 38, 46, 2.5),
        flame(W, 50, 31, 28),
        rect(K, 38, 77, 24, 3, 1.5),
    ],
    # the cabinet: a seam under its header, the start key, the louvres
    "multitek": [
        rect(W, 8, 10, 84, 80, 4),
        rect(K, 8, 24, 84, 2),
        circ(K, 84, 17, 4),
        circ(W, 84, 17, 2.3),
        *[rect(K, 14, 33 + i * 7.5, 24, 3.5, 1.75) for i in range(7)],
    ],
    # the small-scale flash: the head (screen), the open chamber with its
    # probe over the cup, the base
    "optiflash": [
        rect(W, 22, 8, 58, 26, 4),
        rect(K, 29, 13, 36, 16, 2),
        rect(W, 22, 33, 12, 50),
        rect(W, 22, 78, 62, 12, 3),
        rect(W, 34, 74, 50, 4.5, 1),
        rect(W, 52, 65, 16, 9, 2),
        rect(W, 58, 34, 4, 22, 1),
        rect(W, 55.5, 55, 9, 4, 1.5),
    ],
    # cloud and pour point: the hood on the left, the screen under it, vents
    "optimpp": [
        rect(W, 10, 28, 50, 14, 3),
        rect(W, 6, 44, 88, 46, 4),
        rect(K, 26, 33, 18, 3, 1.5),
        rect(K, 12, 51, 38, 30, 2.5),
        snowflake(W, 31, 66, 10.5, 2.2),
        *[rect(K, 63 + i * 7, 53, 3, 24, 1.5) for i in range(4)],
    ],
    # oxidation stability: the domed clamshell lid with its handle, the screen
    "petrooxy": [
        path(W, "M12 48 L12 38 C 12 24 28 16 50 16 C 72 16 88 24 88 38 L88 48 Z"),
        rect(W, 14, 50, 72, 40, 5),
        rect(K, 34, 37, 32, 4, 2),
        rect(K, 27, 57, 46, 25, 2.5),
        stroke(W, "M31 64 L49 64 C 53 64, 55 75, 60 76 L69 77", 2.4),
    ],
    # the viscometer: low and wide, the big screen, the syringe on top
    "svm3001": [
        rect(W, 6, 36, 82, 54, 5),
        rect(K, 12, 42, 64, 38, 2.5),
        path(W, "M44 48 C 50 56 53 60 53 66 A 9 9 0 0 1 35 66 C 35 60 38 56 44 48 Z"),
        rect(W, 79.5, 14, 7, 23, 1.5),
        rect(K, 81.5, 24, 3, 10, 1),
        rect(W, 82, 6, 2, 9),
        rect(W, 78.5, 4.5, 9, 2.8, 1.2),
    ],
    # anything else: a bench instrument
    "generic": [
        rect(W, 12, 34, 76, 56, 5),
        rect(K, 20, 43, 36, 24, 2.5),
        circ(K, 69, 50, 4.2),
        circ(K, 69, 62, 4.2),
        rect(K, 20, 76, 60, 4, 2),
    ],
}


def svg(key, parts):
    mid = "m-" + key
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="128" height="128">'
            '<defs><mask id="%s" maskUnits="userSpaceOnUse" x="0" y="0" width="100" height="100">%s</mask></defs>'
            '<rect width="100" height="100" fill="#ffffff" mask="url(#%s)"/></svg>\n') % (mid, "".join(parts), mid)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for k, parts in SPEC.items():
        open(os.path.join(OUT, k + ".svg"), "w").write(svg(k, parts))
    print("wrote", len(SPEC), "to", OUT)
