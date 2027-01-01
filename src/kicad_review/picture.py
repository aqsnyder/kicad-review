"""KiCad's own drawings made small: an SVG file of a sheet or of a board layer as a picture for the page.

KiCad writes every stroke of every letter as an element of its own. A picture holds the same shapes in the same places
as a few long paths: shapes that are painted alike share a path, a run, unless something of another colour lies between
them. What is painted does not change. Only the invisible copies of the texts are left out.

A picture is a dict, in millimetres:

    box      [x, y, width, height] of the page
    paper    the colour of the page behind a sheet, "" on a board layer
    color    the colour of a board layer, "" on a sheet and on a layer with nothing on it
    styles   [[fill, its opacity, line, its opacity, line width in micrometres, dash], ...]. A colour is "none",
             "#RRGGBB" or "layer": the picture's own `color`. The dash is "" or SVG's lengths. All lines have round ends
             and round corners. A seventh entry, if there is one, holds one or both of these words: "evenodd" is the
             fill rule of outlines that could cross themselves (all others are right with "nonzero", SVG's default),
             "pour" marks the copper that was poured into the zones of the board
    runs     [[number of the style, SVG path data], ...] in the order they are painted
    images   [[x, y, width, height, data URL], ...], painted first and stretched to their box
    texts    [], as KiCad writes text as strokes (only the simplified drawing of simple.py has texts)

KiCad 9, 10 and 11 use few kinds of elements, and all of them are known here. Anything else ends in a ReviewError, so
that a newer KiCad cannot lose a part of a drawing without a word.
"""
import functools
import math
import re
from collections import Counter
from xml.etree import ElementTree as ET

from . import curves
from .errors import ReviewError

SQUARE = 2000           # micrometres: the side of the squares of the page that answer "could these two touch?"
MANY = 100_000          # squares: a shape on so many of them, a box of 0.4 m2, counts as one that touches everything
STRIDE = 200            # after so many relative steps comes an absolute one: browsers add them up in single precision
FLAT = 0.001            # millimetres: how far the short lines that stand for an arc or a curve may be off it

SVG = "{http://www.w3.org/2000/svg}"
LINK = "{http://www.w3.org/1999/xlink}href"
SHAPES = {SVG + "path": {"style", "d"}, SVG + "circle": {"cx", "cy", "r"}, SVG + "line": {"x1", "y1", "x2", "y2"},
          SVG + "rect": {"x", "y", "width", "height", "rx"},
          SVG + "image": {"x", "y", "width", "height", "preserveAspectRatio", LINK}}
GROUP = {"style", "transform", "class", "id"}
STYLE = {"fill": "#000000", "fill-opacity": 1, "fill-rule": "nonzero", "stroke": "none", "stroke-opacity": 1,
         "stroke-width": 1, "stroke-dasharray": "none", "stroke-linecap": "butt", "stroke-linejoin": "miter"}


def um(value):
    """Millimetres, as a number or as text, in whole micrometres."""
    return round(float(value) * 1000)


@functools.lru_cache(maxsize=None)
def mm(number):
    """Whole micrometres as the shortest text in millimetres: 1500 -> "1.5", -20 -> "-.02"."""
    whole, rest = divmod(abs(number), 1000)
    text = (str(whole) if whole or not rest else "") + (f".{rest:03}".rstrip("0") if rest else "")
    return "-" + text if number < 0 else text


# ---------------------------------------------------------------- shapes into runs
class Style:
    """How shapes are painted, `words` is what a picture says about it. rule: the words of the seventh entry; they are
    said only of shapes that must stay apart, as they are filled and could cross themselves or each other out."""

    def __init__(self, fill="none", fill_opacity=1, line="none", line_opacity=1, width=0, dash="", rule="",
                 apart=False):
        said = (fill, fill_opacity, line, line_opacity, width, dash)
        self.words = (*said, rule) if apart and rule else said
        self.filled = fill != "none"
        self.dash = dash
        self.color = fill if self.filled else line
        self.reach = width // 2 + 1
        paints = {(color, opacity) for color, opacity in (said[:2], said[2:4]) if color != "none"}
        self.paint = paints.pop() if len(paints) == 1 else None         # None: two paints at once
        self.apart = apart or not self.paint or self.paint[1] < 1       # what shines through adds up where it overlaps
        self.key = self.words, self.apart
        self.crossing = self if apart else Style(*said, rule, True)


class Painter:
    """Takes shapes in the order they are painted, in whole micrometres, and puts them into as few runs as it can."""

    def __init__(self):
        self.runs = []
        self._of = {}           # key of a style -> the numbers of its runs
        self._first = 0         # the number of the last run that touches everything: those before it are done
        self._last = {}         # square of the page -> (last run there, its paint, last run there with another paint)

    def lines(self, style, xs, ys, closed=False):
        """A line from place to place, or an outline."""
        if style.filled:
            way = 0 if style.dash else _way(xs, ys)
            if not way:
                style = style.crossing
            elif way < 0:                       # outlines that all run the same way add up where they overlap
                xs, ys = xs[::-1], ys[::-1]
        self._run(style, min(xs), min(ys), max(xs), max(ys)).lines(xs, ys, closed)

    def circle(self, style, x, y, r):
        self._run(style, x - r, y - r, x + r, y + r).circle(x, y, r)

    def _run(self, style, x0, y0, x1, y1):
        """The run for a shape within this box: one that its style has already, if nothing of another colour was painted
        in its place since, else a new one."""
        reach = style.reach
        columns = range((x0 - reach) // SQUARE, (x1 + reach) // SQUARE + 1)
        rows = range((y0 - reach) // SQUARE, (y1 + reach) // SQUARE + 1)
        if len(columns) * len(rows) > MANY:
            self._first = len(self.runs)
            self.runs.append(_Run(style))
            return self.runs[-1]
        squares = [column * 65536 + row for column in columns for row in rows]
        paint = style.paint or object()         # with two colours the order counts, also among shapes of one style
        last, first = self._last, self._first
        for square in squares:
            before = last.get(square)
            if before:
                run = before[2] if before[1] == paint else before[0]
                if run > first:
                    first = run
        mine = self._of.setdefault(style.key, [])
        if style.apart:
            number = next((n for n in mine if n >= first and self.runs[n].squares.isdisjoint(squares)), None)
        else:
            number = mine[-1] if mine and mine[-1] >= first else None
        if number is None:
            number = len(self.runs)
            self.runs.append(_Run(style))
            mine.append(number)
        run = self.runs[number]
        if style.apart:
            run.squares.update(squares)
        for square in squares:
            before = last.get(square)
            if not before or before[1] != paint:
                last[square] = number, paint, before[0] if before else 0
            elif number > before[0]:
                last[square] = number, paint, before[2]
        return run

    def picture(self, box, paper="", layer=False, images=(), texts=()):
        """The dict for the page. layer: it is a board layer, whose colour the page may change."""
        used = Counter()
        for run in self.runs:
            used[run.style.color] += len(run.data)
        color = used.most_common(1)[0][0] if layer and used else ""
        styles = {}
        runs = [[styles.setdefault(run.style.words, len(styles)), run.text()] for run in self.runs]
        return {"box": box, "paper": paper, "color": color,
                "styles": [["layer" if color and word == color else word for word in words] for words in styles],
                "runs": runs, "images": list(images), "texts": list(texts)}


class _Run:
    """Shapes of one style as one SVG path."""

    def __init__(self, style):
        self.style = style
        self.squares = set()            # of the page, where it paints; only for a style whose shapes stay apart
        self.data = []
        self.x = self.y = 0             # where the pen is
        self.open = False               # is that the end of a line that may go on?
        self.steps = STRIDE             # since the last absolute place

    def text(self):
        """The path data, with what may be left out left out: "m1.5 .25 .5 -.5" is "m1.5.25.5-.5"."""
        return re.sub(r"(\.\d+) (?=\.)", r"\1", "".join(self.data).replace(" -", "-"))

    def move(self, x, y):
        if self.steps < STRIDE:
            self.data.append(f"m{mm(x - self.x)} {mm(y - self.y)}")
            self.steps += 1
        else:
            self.data.append(f"M{mm(x)} {mm(y)}")
            self.steps = 0
        self.x, self.y = x, y

    def lines(self, xs, ys, closed):
        x, y, data = xs[0], ys[0], self.data
        pairs = False                   # would two more numbers be read as a line?
        if not (self.open and x == self.x and y == self.y):
            self.move(x, y)
            pairs = self.steps > 0
        steps, begun = self.steps, len(data)
        for nx, ny in zip(xs[1:], ys[1:]):
            dx, dy = nx - x, ny - y
            if not dx and not dy:
                continue
            x, y = nx, ny
            if steps >= STRIDE:
                data.append(f"L{mm(x)} {mm(y)}")
                steps, pairs = 0, False
                continue
            steps += 1
            if dx and dy:
                data.append(f" {mm(dx)} {mm(dy)}" if pairs else f"l{mm(dx)} {mm(dy)}")
                pairs = True
            else:
                data.append("h" + mm(dx) if dx else "v" + mm(dy))
                pairs = False
        if len(data) == begun:
            data.append("h.001")        # a dot: not everything draws a line without a length
            x += 1
        if closed:
            data.append("z")
            x, y = xs[0], ys[0]
        self.x, self.y, self.steps = x, y, steps
        self.open = not (closed or self.style.filled or self.style.dash)

    def circle(self, x, y, r):
        """Clockwise from its right end, where SVG begins the dashes of a circle."""
        self.move(x + r, y)
        r, across = mm(r), mm(2 * r)
        self.data.append(f"a{r} {r} 0 1 1-{across} 0a{r} {r} 0 1 1 {across} 0z")
        self.steps += 2
        self.open = False


def _way(xs, ys):
    """Which way an outline runs: 1 clockwise on the screen, -1 the other way round, 0 if it is not plainly convex."""
    px, py = xs[-1], ys[-1]
    ax, ay = next(((px - x, py - y) for x, y in zip(xs[::-1], ys[::-1]) if x != px or y != py), (0, 0))
    right = ax > 0
    way = turns = 0
    for x, y in zip(xs, ys):
        bx, by = x - px, y - py
        if not bx and not by:
            continue
        corner = ax * by - ay * bx
        if corner:
            if way and (corner > 0) != (way > 0):
                return 0
            way = corner
        if bx and (bx > 0) != right:
            right = not right
            turns += 1
        ax, ay, px, py = bx, by, x, y
    return (way > 0) - (way < 0) if turns <= 2 else 0


# ---------------------------------------------------------------- reading KiCad's file
def from_svg(text, pours=()):
    """The picture in an SVG file of KiCad. pours: for a copper layer the outlines, [(x, y), ...] each, of the copper
    that was poured into zones there (from Zone.fills), so that a page can show it paler than tracks and pads."""
    root = _parse(text)
    box = root.get("viewBox", "")
    page = [um(v) for v in _numbers(box)]
    if len(page) != 4 or [root.get("width"), root.get("height")] != [v + "mm" for v in box.split()[2:]]:
        raise _unknown("a page that is not in millimetres")
    poured = {}             # number of corners -> where such outlines start; one more or less, as places are rounded
    for outline in filter(None, pours):
        for n in (-1, 0, 1):
            poured.setdefault(len(outline) + n, []).append((um(outline[0][0]), um(outline[0][1])))
    painter, images, paper = Painter(), [], ""
    for shape, words in _shapes(root):
        kind, a = shape.tag[len(SVG):], shape.attrib
        try:
            if kind == "image":
                images.append(_image(a))
                continue
            style = _style(words)
            if not style:
                continue
            if kind == "path":
                xs, ys, closed = _corners(a["d"])
                if closed and any(abs(x - xs[0]) < 2 and abs(y - ys[0]) < 2 for x, y in poured.get(len(xs), ())):
                    style = _style(words, "pour")
                painter.lines(style, xs, ys, closed)
            elif kind == "circle":
                painter.circle(style, um(a["cx"]), um(a["cy"]), um(a["r"]))
            elif kind == "line":
                painter.lines(style, [um(a["x1"]), um(a["x2"])], [um(a["y1"]), um(a["y2"])])
            else:
                x, y, w, h = um(a["x"]), um(a["y"]), um(a["width"]), um(a["height"])
                if float(a.get("rx", 0)):
                    raise _unknown("a rectangle with round corners")
                if not painter.runs and [x, y, w, h] == page:
                    paper = style.color
                else:
                    painter.lines(style, [x, x + w, x + w, x], [y, y, y + h, y + h], True)
        except (LookupError, TypeError, ValueError, ArithmeticError):
            raise _unknown(f"a {kind} that cannot be read: {' '.join(str(a).split())[:80]}") from None
    return painter.picture([v / 1000 for v in page], paper, not paper, images)


def _unknown(what):
    return ReviewError(f"KiCad's drawing holds {what}, which this version of kicad-review cannot draw")


def _numbers(text):
    try:
        numbers = [float(v) for v in text.replace(",", " ").split()]
        if all(map(math.isfinite, numbers)):
            return numbers
    except ValueError:
        pass
    raise _unknown(f"numbers that cannot be read: {text[:80]}")


def _parse(text):
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ReviewError(f"KiCad's drawing is damaged: {e}") from None
    if root.tag != SVG + "svg":
        raise ReviewError("KiCad's drawing is not an SVG file")
    return root


def _shapes(node, words="", turn=""):
    """(element, the words of its style) of all that is painted, in order. The words of the groups that hold it come
    first, as the last one counts."""
    for child in node:
        tag, a = child.tag, child.attrib
        own = words + ";" + a["style"] if "style" in a else words
        if tag in SHAPES:
            if not a.keys() <= SHAPES[tag]:
                raise _unknown(f"a {tag[len(SVG):]} with {min(a.keys() - SHAPES[tag])}")
            if turn and any(abs(v - w) > 1e-9 for v, w in zip(_matrix(turn), (1, 0, 0, 1, 0, 0))):
                raise _unknown("a shape that is turned or moved")
            turn = ""                           # looked at once for each group
            yield child, own
        elif tag == SVG + "g":
            if not a.keys() <= GROUP:
                raise _unknown(f"a group with {min(a.keys() - GROUP)}")
            yield from _shapes(child, own, turn + a.get("transform", ""))
        elif tag == SVG + "text":
            if a.get("opacity") != "0":
                raise _unknown("text that is not drawn as lines")
        elif tag not in (SVG + "title", SVG + "desc"):
            raise _unknown(f"an element {tag.removeprefix(SVG)}")


@functools.lru_cache(maxsize=1000)
def _style(words, mark=""):
    """The style that CSS words describe, None if nothing that has it can be seen. mark: a word more for the page."""
    said = dict(STYLE)
    for part in words.split(";"):
        name, _, value = part.partition(":")
        if name.strip():
            if name.strip() not in STYLE:
                raise _unknown(f"the style {name.strip()}")
            said[name.strip()] = value.strip()
    width = um(said["stroke-width"])
    fill = _paint(said["fill"], said["fill-opacity"])
    line = _paint(said["stroke"], said["stroke-opacity"] if width else 0)
    dash = ""
    if line[0] != "none":
        if (said["stroke-linecap"], said["stroke-linejoin"]) != ("round", "round"):
            raise _unknown("lines without round ends")
        if said["stroke-dasharray"] != "none":
            dash = ",".join(mm(um(v)) for v in said["stroke-dasharray"].replace(",", " ").split())
    elif fill[0] == "none":
        return None
    else:
        width = 0
    rule = "evenodd" if said["fill-rule"] == "evenodd" else ""
    style = Style(*fill, *line, width, dash, f"{rule} {mark}".strip())
    return style.crossing if mark else style


def _paint(color, opacity):
    opacity = min(1, round(float(opacity), 3))
    if color == "none" or not opacity:
        return "none", 1
    if not re.fullmatch("#[0-9A-Fa-f]{6}", color):
        raise _unknown(f"the colour {color}")
    return color.upper(), opacity


def _image(a):
    data = "".join(a[LINK].split())
    if not data.startswith("data:image/") or a["preserveAspectRatio"] != "none":
        raise _unknown("an image of an unknown kind")
    return [*(um(a[name]) / 1000 for name in ("x", "y", "width", "height")), data]


# ---------------------------------------------------------------- paths
def _corners(data):
    """(x, ...), (y, ...) of the corners of a path, and whether it is closed. Arcs and curves become short lines."""
    data = data.strip()
    closed = data.endswith("Z")
    if not data.startswith("M") or data.count("M") > 1 or data.count("Z") > closed:
        raise _unknown("a path of several pieces")
    if "A" in data or "C" in data:
        places = _bent(data)
    else:
        places = data.replace("M", " ").replace("L", " ").replace("Z", " ").replace(",", " ").split()
    places = [round(float(v) * 1000) for v in places]
    xs, ys = places[::2], places[1::2]
    if len(xs) != len(ys):
        raise ValueError
    while closed and len(xs) > 1 and xs[-1] == xs[0] and ys[-1] == ys[0]:
        del xs[-1], ys[-1]                      # the start once more, which "closed" says already
    return xs, ys, closed


def _bent(data):
    """[x, y, x, y, ...] along a path with arcs or curves, in millimetres."""
    out = []
    for command, numbers in re.findall("([A-Z])([^A-Z]*)", data):
        some = _numbers(numbers)
        if command == "A":
            out += _arc(*out[-1], *some)
            continue
        if command not in "MLZC":
            raise ValueError
        places = [*zip(some[::2], some[1::2], strict=True)]
        if command == "C":
            for n in range(0, len(places), 3):
                out += curves.bezier([out[-1], *places[n:n + 3]], FLAT)[1:]
        else:
            out += places
    return [v for place in out for v in place]


def _arc(x0, y0, r, r2, _, large, sweep, x1, y1):
    """The way from x0, y0 to x1, y1 on a circle, as SVG describes it, without its start."""
    chord = math.hypot(x1 - x0, y1 - y0)
    if r != r2:
        raise _unknown("a part of an ellipse")
    if not chord:
        return []                               # SVG draws nothing then
    r = max(r, chord / 2)
    off = math.sqrt(max(0, r * r - chord * chord / 4)) / chord * (1 if large != sweep else -1)
    x, y = (x0 + x1) / 2 + off * (y0 - y1), (y0 + y1) / 2 + off * (x1 - x0)
    start = math.atan2(y0 - y, x0 - x)
    turn = (math.atan2(y1 - y, x1 - x) - start) % math.tau
    return [*curves.circle((x, y), r, start=start, sweep=turn if sweep else turn - math.tau, fine=FLAT)[1:-1], (x1, y1)]


def _matrix(text):
    """The transforms of SVG one after the other as (a, b, c, d, e, f): x becomes a x + c y + e, and y b x + d y + f."""
    a, b, c, d, e, f = 1, 0, 0, 1, 0, 0
    for name, numbers in re.findall(r"(\w+)\s*\(([^)]*)\)", text):
        v = _numbers(numbers)
        if name == "translate" and len(v) == 2:
            e, f = a * v[0] + c * v[1] + e, b * v[0] + d * v[1] + f
        elif name == "scale" and len(v) == 2:
            a, b, c, d = a * v[0], b * v[0], c * v[1], d * v[1]
        elif name == "rotate" and len(v) == 3:
            p, q, (_, x, y) = math.cos(math.radians(v[0])), math.sin(math.radians(v[0])), v
            e, f = a * x + c * y + e, b * x + d * y + f
            a, b, c, d = a * p + c * q, b * p + d * q, c * p - a * q, d * p - b * q
            e, f = e - a * x - c * y, f - b * x - d * y
        else:
            raise _unknown(f"the transform {name}")
    return a, b, c, d, e, f
