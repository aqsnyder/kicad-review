"""Drawings made here, for when there is no KiCad: a sheet or a layer of the board, from the objects of model.py.

Everything is in its place and in the colours of KiCad's default theme, but plainer than in KiCad's own drawings: the
texts are in a font of the browser, no line is dashed and nothing has a colour of its own, the solder mask opens just
where a pad has copper, and the title block of a sheet is a single line. picture.py says what a picture is.
"""
import functools
import math

from . import curves
from .picture import Painter, Style, um

THIN = 0.1              # millimetres: the thinnest line of a board
HATCH = 2               # millimetres from one hatching line to the next, along x
EDGE = 10               # millimetres from the edge of a sheet to its frame
CLEAR = {"Mask": 0.4, "Paste": 0.9}     # KiCad lets the copper shine through these layers

INNER = ("7FC87F CE7D2C 4FCBCB DB628B A7A5C6 28CCD9 E8B2A7 F2EDA1 8DCB81 ED7C33 5BC3EB F76F8E"
         + 3 * " A7A5C6 28CCD9 E8B2A7 F2EDA1 ED7C33 5BC3EB F76F8E").split()
USER = "D8C852", "C2C2C2", "5994DC", "B4DBD2"
LAYERS = {"F.Cu": "#C83434", "B.Cu": "#4D7FC4", **{f"In{n}.Cu": f"#{c}" for n, c in enumerate(INNER, 1)},
          "F.Mask": "#D864FF", "B.Mask": "#02FFEE", "F.Paste": "#B4A09A", "B.Paste": "#00C2C2", "F.SilkS": "#F2EDA1",
          "B.SilkS": "#E8B2A7", "F.Adhes": "#840084", "B.Adhes": "#000084", "F.CrtYd": "#FF26E2", "B.CrtYd": "#26E9FF",
          "F.Fab": "#AFAFAF", "B.Fab": "#585D84", "Edge.Cuts": "#D0D2CD", "Margin": "#FF26E2", "Dwgs.User": "#C2C2C2",
          "Cmts.User": "#5994DC", "Eco1.User": "#B4DBD2", "Eco2.User": "#D8C852",
          **{f"User.{n}": f"#{USER[n % 4]}" for n in range(1, 46)}, "User.9": "#E8B2A7"}

PAPER, FRAME, WIRE, BUS = "#F5F4EF", "#840000", "#009600", "#000084"
SHEET = {"symbol": "#840000", "pin": "#006464", "ref": "#006464", "value": "#006464", "field": "#840084",
         "junction": WIRE, "noconnect": BUS, "dnp": "#DC090D", "class": "#484848", "sheet": "#840000",
         "title": "#006464", "note": "#0000C2", "rule area": "#FF0000"}
LABEL = {"local": "#0F0F0F", "global": "#840000", "sheet": "#725600", "pin": "#006464"}

_style = functools.lru_cache(maxsize=1000)(Style)       # there are many shapes, but few styles


# ---------------------------------------------------------------- the board
def layer(board, name):
    """The picture of a layer of the board."""
    painter, texts = Painter(), []
    opacity = CLEAR.get(name.partition(".")[2], 1)
    if name in board.copper:
        _copper(painter, board, name)
    for shape in _openings(board, name):
        _shape(painter, shape, opacity)
    for zone in board.zones:
        if name in zone.layers and not zone.filled and not zone.rule:
            _hatch(painter, zone.outline)
    for owner in (board, *board.footprints):
        for d in owner.drawings:
            if d.layer == name:
                _drawing(painter, d, "layer", d.width or (0 if d.filled else THIN), opacity)
        texts += [_text(t, "layer") for t in owner.texts if t.layer == name]
    points = [p for some in (*board.outlines, *(f.body for f in board.footprints)) for p in some] or [(0, 0)]
    (x0, y0), (x1, y1) = (map(f, zip(*points)) for f in (min, max))
    return {**painter.picture([round(v, 3) for v in (x0, y0, x1 - x0, y1 - y0)], texts=texts),
            "color": LAYERS.get(name, "#C2C2C2")}


def _copper(painter, board, name):
    """All copper of a layer. What is poured comes first, as a page shows it paler than the rest."""
    copper = board.copper
    for points in (p for z in board.zones for layer, p in z.fills if layer == name):
        _lines(painter, _style("layer", rule="evenodd pour", apart=True), points, True)
    for t in board.tracks:
        if t.layer == name:
            _lines(painter, _pen("layer", t.width), curves.arc(*t.points) if len(t.points) == 3 else t.points)
    for v in board.vias:
        if name in copper[copper.index(v.top):copper.index(v.bottom) + 1]:
            _shape(painter, ("circle", v.x, v.y, v.size / 2))
    for d in board.drawn:
        for shape in d.shapes if d.layer == name else ():
            _shape(painter, shape)
    for p in (p for f in board.footprints for p in f.pads if name in p.layers):
        for shape in p.copper:
            _shape(painter, shape)


def _openings(board, name):
    """The shapes of what a mask or a paste layer opens."""
    for p in (p for f in board.footprints for p in f.pads if name in p.openings):
        yield from p.copper
        if p.hole and not p.copper:
            yield curves.slot(*p.hole)
    side, end = {"F.Mask": ("front", "F.Cu"), "B.Mask": ("back", "B.Cu")}.get(name, ("", ""))
    for v in board.vias if side else ():
        if end in (v.top, v.bottom) and side not in v.tented:
            yield "circle", v.x, v.y, v.size / 2


def _hatch(painter, outline):
    """A zone that KiCad has not filled: its outline with slanting lines across."""
    pen = _pen("layer", THIN)
    _lines(painter, pen, outline, True)
    crossings = {}                                      # number of a slanting line, x + y = number * HATCH -> [x, ...]
    for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1]):
        a, b = ax + ay, bx + by
        for n in range(math.ceil(min(a, b) / HATCH), math.ceil(max(a, b) / HATCH)):
            crossings.setdefault(n, []).append(ax + (bx - ax) * (n * HATCH - a) / (b - a))
    for n, xs in crossings.items():
        xs.sort()
        for x0, x1 in zip(xs[::2], xs[1::2]):
            _lines(painter, pen, [(x0, n * HATCH - x0), (x1, n * HATCH - x1)])


# ---------------------------------------------------------------- the schematic
def sheet(schematic, number):
    """The picture of a sheet, by its number in Schematic.sheets."""
    s, painter = schematic.sheets[number], Painter()
    kinds = {n.uuid: n.kind for n in (*s.labels, *(p for b in s.boxes for p in b.pins))}

    def ink(item):
        if item.layer == "label":
            return LABEL[kinds.get(item.uuid, "local")]
        return SHEET.get(item.layer, SHEET["note"])

    right, bottom = s.width - EDGE, s.height - EDGE
    _lines(painter, _pen(FRAME, 0.15), [(EDGE, EDGE), (right, EDGE), (right, bottom), (EDGE, bottom)], True)
    for w in s.wires:
        _lines(painter, _pen(BUS, 0.3) if w.bus else _pen(WIRE, 0.15), [(w.x1, w.y1), (w.x2, w.y2)])
    for d in s.drawings:
        _drawing(painter, d, ink(d), d.width or 0.15)
    said = s.title or s.name, f"sheet {s.path}", s.page and f"page {s.page}", s.rev and f"rev {s.rev}", s.date
    title = [right - 2, bottom - 2, 2, 0, "right", "bottom", False, False, False, FRAME, " · ".join(filter(None, said))]
    return painter.picture([0, 0, s.width, s.height], PAPER, images=[list(x) for x in s.images],
                           texts=[title, *(_text(t, ink(t)) for t in s.texts)])


# ---------------------------------------------------------------- both
def _pen(ink, width, opacity=1):
    return _style("none", 1, ink, opacity, um(width))


def _lines(painter, style, points, closed=False):
    if points:
        painter.lines(style, [um(x) for x, _ in points], [um(y) for _, y in points], closed)


def _shape(painter, shape, opacity=1):
    """A shape of model.py, in the colour of the layer."""
    kind, *v = shape
    if kind == "circle":
        painter.circle(_style("layer", opacity), *map(um, v))
    elif kind == "oval":
        _lines(painter, _pen("layer", v[4], opacity), [v[:2], v[2:4]])
    else:
        _lines(painter, _style("layer", opacity, rule="evenodd"), v[0], True)


def _drawing(painter, d, ink, width, opacity=1):
    if d.filled:
        line = (ink, opacity) if width else ("none", 1)
        _lines(painter, _style(ink, opacity, *line, um(width), rule="evenodd"), d.points, True)
    else:
        _lines(painter, _pen(ink, width, opacity), d.points, d.closed)


def _text(t, ink):
    return [round(t.x, 3), round(t.y, 3), round(t.size, 3), round(t.angle, 3), t.align, t.level, t.bold, t.italic,
            t.mirror, ink, t.text.removesuffix("\n")]
