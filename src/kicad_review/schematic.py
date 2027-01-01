"""The sheets of a project, read from its .kicad_sch files the way KiCad shows them.

    plan = schematic.read("hw/board.kicad_sch", variables, settings)        # a model.Schematic

`variables` are the project's text variables, `settings` its .kicad_pro as a dict. Every use of a sheet file gives a
sheet of its own: a channel that is used four times gives four, and a part on it has on each of them the reference it
has there. A file is parsed once however often it is used. Nets are not known here: nets.connect() puts them on.

Which reference and unit a symbol has at a place follows the rules of kicad-assembly-kit (its schematic.py), which were
found by trying KiCad 9, 10 and 11:
- A symbol stores them for each place, and a place is the path of ids that leads there: "/<root id>/<sheet id>". Where
  nothing is stored for a place, KiCad takes the project's first, else the first of all (KiCad 9 can take another one).
- KiCad 6 kept them in the root file, and a value and a footprint for each place too. They are read as newer versions
  take them over when they open such a project: see _Reader._renew().
- KiCad 10 and 11 can have several sheets at the top: `top_level_sheets` in the .kicad_pro.
- In KiCad 11 a sheet can end the references of its parts with its "Reference Suffix". The .kicad_pro says whether it
  does. A part with its units on several sheets has the lowest of their suffixes.

A part is not fitted, or not in the parts list, if its symbol says so, a box above its sheet, or a rule area that it
touches. KiCad then looks at one box round all that can be seen of the symbol: its body, its pins and its fields.

A text variable stands for what comes first of: the fields of the symbol, the fields of the sheet's box, the sheet's
name and page and its title block, the fields of the boxes above it, and what the project says. A title block is filled
in from the project alone. A name that nobody knows stays as it is, "${NAME}", and so do the names that ask for a net:
nets.connect() fills those in.

What is on a sheet is in its own millimetres, as KiCad reports it. Names of pins and labels keep KiCad's spelling
("~{RESET}", "A{slash}B"), because nets are named after them; `text.readable` makes them readable, and a `Text` already
is. `power` of a symbol is "local" for the power symbols of KiCad 10 and 11 that name a net of their own sheet only.
The names of a bus alias stand in for it in a bus label: "{I2C}" is "{SDA SCL}". A pin has the number of its pad, also
where a pin map of KiCad 11 makes that another one than on the sheet. A wire is cut at every junction on it, as KiCad
does it, so wires join where their ends meet and nowhere else. A bus entry is a wire too, an Entry.

`drawings` are of the layers symbol, noconnect, junction, label, class, sheet, rule area, note and dnp (the cross over
what is not fitted); `texts` of the layers ref, value, field, pin, symbol, label, class, title (the name and the file of
a sheet's box) and note. All of it was compared with the drawings of KiCad (tests/test_sheets_kicad.py). Colours,
dashes, fills other than solid and the drawing frame are not read.
"""
import base64
import datetime
import gc
import hashlib
import itertools
import math
import os
import re
import struct
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import curves
from . import model as M
from .copied.kicad_physics.sexpr import find, findall, parse
from .errors import ReviewError
from .project import BIGGEST, foreign, read_file, sums
from .text import expand, readable, unescape

MIL = 0.0254
PAPER = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841),
         "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8), "D": (863.6, 558.8), "E": (1117.6, 863.6),
         "GERBER": (812.8, 812.8), "USLetter": (279.4, 215.9), "USLegal": (355.6, 215.9), "USLedger": (431.8, 279.4)}
OWN = ("Reference", "Value", "Footprint", "Datasheet", "Description")       # the fields that have a place in the model
# what a sheet file can hold besides what is read below, and that nobody sees
UNSEEN = {"version", "generator", "generator_version", "uuid", "paper", "title_block", "lib_symbols", "bus_alias",
          "sheet_instances", "symbol_instances", "embedded_fonts", "embedded_files", "group", "net_chain"}
# what reading a damaged node can raise
DAMAGED = (ArithmeticError, AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError)
MOST = 10_000                               # sheets of a design: a few files that use each other could make millions
TEN, ELEVEN = 20250114, 20260306            # files of KiCad 10 and of KiCad 11 have a higher "version" than these
SEVEN = 20230221                            # files of KiCad 7.0 and older have a lower one
LINE, STACK = 1.61, 1.3                     # from one line of a text, or of a stack of pins, to the next, in heights
# how far a letter of KiCad's own font takes a line of text, in 1/21 of its height
WIDTH = {letter: n for n, letters in (
    (8, "`"), (10, "!',.:;Iij"), (11, "l"), (12, "^ft"), (13, "r"), (14, "()[]{}\\"), (15, "~"), (16, ' "*JT_vy°'),
    (17, "Lksxz"), (18, "?AFVYce"), (19, "Eabdghnopqu"), (20, "$|0123456789SXZ"), (21, "#BCDGKPR"), (22, "/HNOQUwµμ"),
    (24, "%MWΩ"), (26, "&+-<=>±"), (27, "@"), (28, "m")) for letter in letters}


def read(root, variables={}, settings={}, major=0):
    """The model.Schematic of a root sheet. major: which KiCad is in use, 10 for 10.0.9, because a newer one reads an older
    file in its own way. 0 without a KiCad: then it is taken to be the one that saved the files."""
    root = Path(root)
    if root.suffix != ".kicad_sch":
        raise ReviewError(f"{root.name} is no .kicad_sch file: open the schematic in KiCad 6 or newer and save it")
    collects = gc.isenabled()
    gc.disable()                            # its rounds through millions of small lists take as long as the reading
    try:
        return _Reader(root, variables, settings, major).schematic()
    except DAMAGED:
        raise ReviewError(f"{root.name} or a sheet below it is damaged: open them in KiCad and save them again")
    finally:
        if collects:
            gc.enable()


def unit_letter(unit, settings):
    """How a project writes the unit of a part behind its reference: the A of U1A."""
    first = _setting(settings, "schematic", "subpart_first_id") or ord("A")
    between = _setting(settings, "schematic", "subpart_id_separator") or 0
    letters = ""
    if chr(first).isdecimal():
        letters = str(unit)
    else:
        unit -= 1
        while unit >= 0:
            letters, unit = chr(first + unit % 26) + letters, unit // 26 - 1
    return (chr(between) if between else "") + letters


def natural(text):
    """A key to sort by that puts R2 before R10."""
    return [(0, int(t), "") if t.isdecimal() else (1, 0, t) for t in re.findall(r"\d+|\D+", text)]


# ---------------------------------------------------------------- nodes of a file
def _yes(node, key):
    """Is it (key yes), (key) or, in older files, the bare word key?"""
    for x in node:
        if type(x) is str and x == key:
            return True
        if type(x) is list and x and x[0] == key:
            return len(x) < 2 or x[1] == "yes"
    return False


def _word(node, n=1):
    """The n-th thing in a node, which must be a word or a text."""
    if type(node[n]) is list:
        raise TypeError(f"{node[0]} holds no text")
    return node[n]


def val(node, key, default=None):
    """The word behind a key: "1.27" of (size 1.27 1.27)."""
    found = find(node, key)
    return _word(found) if found and len(found) > 1 else default


def _number(word):
    value = float(word)
    if not abs(value) < 1e6:                # a kilometre from the sheet, or not a number
        raise ValueError(f"{word} is no length")
    return value


def _num(node, key, default=0):
    return _number(val(node, key, default))


def _at(node, key="at"):
    p = find(node, key)
    return _number(p[1]), _number(p[2])


def _angle(node):
    at = find(node, "at")
    return _number(at[3]) if len(at) > 3 else 0.0


def _points(node):
    return [(_number(p[1]), _number(p[2])) for p in findall(find(node, "pts"), "xy")]


def _line_width(node):
    """0: the width of all lines; below 0: no line."""
    return _num(find(node, "stroke") or [], "width")


def _id(node):
    return val(node, "uuid", "")


def _setting(settings, *keys):
    """A value deep in the .kicad_pro, None if it is not there."""
    for key in keys:
        settings = settings.get(key) if isinstance(settings, dict) else None
    return settings


# ---------------------------------------------------------------- how texts lie
class _Font:
    """How a text is written: (effects (font (size 1.27 1.27) (bold yes)) (justify left bottom) (hide yes))."""

    def __init__(self, node):
        effects = find(node, "effects") or []
        font = find(effects, "font") or []
        size = find(font, "size") or [0, 1.27, 1.27]
        self.size, self.wide = _number(size[1]), _number(size[2])
        self.bold, self.italic = _yes(font, "bold"), _yes(font, "italic")
        self.pen = min(self.size, self.wide) / (5 if self.bold else 8)
        words = find(effects, "justify") or []
        self.align = next((w for w in ("left", "right") if w in words), "center")
        self.level = next((w for w in ("top", "bottom") if w in words), "middle")


def _hidden(node):
    """Is a text hidden? KiCad 9 and older wrote it in the effects."""
    return _yes(node, "hide") or _yes(find(node, "effects") or [], "hide")


def _length(line, font):
    """How long KiCad's own letters make a line of text. The widths of other fonts are not known here."""
    return max(0, sum(WIDTH.get(c, 20) for c in line) / 21 - 0.2) * font.wide


def _write(layer, text, x, y, font, angle=0, align="", level="", uuid=""):
    """[Text], one for each line. Several lines stand above, around or below the place, as the level says."""
    align, level = align or font.align, level or font.level
    lines = readable(text).split("\n")
    if len(lines) > 1 and not lines[-1]:
        lines.pop()
    first = {"top": 0, "middle": (len(lines) - 1) / 2, "bottom": len(lines) - 1}[level]
    out = []
    for i, line in enumerate(lines):
        down = (i - first) * LINE * font.size
        if line.strip():
            out.append(M.Text(layer, line, *((x + down, y) if angle else (x, y + down)), font.size, angle, align, level,
                              font.bold, font.italic, uuid=uuid))
    return out


def _covers(texts, font):
    """(x0, y0, x1, y1) round some texts of one font."""
    xs, ys = [], []
    for t in texts:
        long = _length(t.text, font)
        along = {"left": 0, "center": -long / 2, "right": -long}[t.align]
        up = {"top": 0, "middle": -t.size / 2, "bottom": -t.size}[t.level]
        if t.angle:
            xs += [t.x + up, t.x + up + t.size]
            ys += [t.y - along, t.y - along - long]
        else:
            xs += [t.x + along, t.x + along + long]
            ys += [t.y + up, t.y + up + t.size]
    return min(xs), min(ys), max(xs), max(ys)


def _text_box(texts, font):
    """The box that KiCad has round some texts of one font. It is a little larger than the letters."""
    along, across = 1.5 * font.pen, 0.085 * font.size + 1.755 * font.pen
    return _grown(_covers(texts, font), *((across, along) if texts[0].angle else (along, across)))


def _wrap(text, font, width):
    """The text with line breaks where KiCad puts them to keep it within a width."""
    lines = []
    for line in text.split("\n"):
        here, used, gap = "", 0.0, 0
        for word in re.findall(r" |[^ ]+", line):
            if word == " ":
                gap += 1
                continue
            space = gap * WIDTH[" "] / 21 * font.wide
            long = _length(word, font) + 0.2 * font.wide
            if gap and used + space + long > width:
                lines.append(here)
                here, used = word, long
            else:
                here, used = here + " " * gap + word, used + space + long
            gap = 0
        lines.append(here)
    return "\n".join(lines)


OTHER = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def _upright(turn, angle, align, level):
    """(angle, align, level) on the sheet of a text that has them in the frame of a turned symbol. KiCad writes no text
    upside down or mirrored: it writes it on the other side of its place instead."""
    a, b, c, d = turn
    along, up = ((b, d), (-a, -c)) if angle % 180 else ((a, c), (b, d))         # where its line runs to, and its height
    if along[0]:
        backwards, below, angle = along[0] < 0, up[1] > 0, 0
    else:
        backwards, below, angle = along[1] > 0, up[0] > 0, 90
    return angle, OTHER.get(align, align) if backwards else align, OTHER.get(level, level) if below else level


def _field(node, layer, text, uuid, turn=None, by=(0, 0)):
    """([Text], the box round them) of a field, moved by some way. With a `turn` it is a field of a symbol: its angle
    and its alignment are in the frame of that, and KiCad writes it in the middle of its box."""
    font = _Font(node)
    text = f"{node[1]}: {text}" if _yes(node, "show_name") else text
    angle, align, level = _upright(turn or (1, 0, 0, -1), _angle(node), font.align, font.level)
    x, y = (at + way for at, way in zip(_at(node), by))
    if turn:
        along = {"left": 1.5, "center": 0, "right": -1.5}[align] * font.pen
        down = {"top": 1, "middle": 0, "bottom": -1}[level] * (1.25 * font.pen - 0.0856 * font.size)
        x, y = (x + down, y - along) if angle else (x + along, y + down)
    texts = _write(layer, text, x, y, font, angle, align, level, uuid)
    return texts, _text_box(texts or [M.Text(layer, "", x, y, font.size, angle, align, level)], font)


# ---------------------------------------------------------------- how shapes lie
def _outline(node):
    """(points, closed) of a line, rectangle, circle, arc, curve or ellipse, in the frame of the file."""
    kind = node[0]
    if kind == "rectangle":
        (x0, y0), (x1, y1) = _at(node, "start"), _at(node, "end")
        r = min(_num(node, "radius"), abs(x1 - x0) / 2, abs(y1 - y0) / 2)
        if r <= 0:
            return _corners((x0, y0, x1, y1)), True
        x0, x1, y0, y1 = min(x0, x1) + r, max(x0, x1) - r, min(y0, y1) + r, max(y0, y1) - r
        return [p for x, y, start in ((x1, y1, 0), (x0, y1, 90), (x0, y0, 180), (x1, y0, 270))
                for p in curves.circle((x, y), r, start=math.radians(start), sweep=math.pi / 2)], True
    if kind == "circle":
        return curves.circle(_at(node, "center"), _num(node, "radius")), True
    if kind == "arc":
        return curves.arc(_at(node, "start"), _at(node, "mid"), _at(node, "end")), False
    if kind == "bezier":
        return curves.bezier(_points(node)), False
    if kind in ("ellipse", "ellipse_arc"):                                      # KiCad 11
        start, end = _num(node, "start_angle"), _num(node, "end_angle", 360)
        return curves.circle(_at(node, "center"), _num(node, "major_radius"), _num(node, "minor_radius"),
                     *map(math.radians, (_num(node, "rotation_angle"), start, end - start))), kind == "ellipse"
    return _points(node), False


SHAPES = ("polyline", "rectangle", "circle", "arc", "bezier", "ellipse", "ellipse_arc")


# ---------------------------------------------------------------- the symbols of the library
@dataclass
class Pin(M.Pin):
    """A pin on a sheet, with what nets.connect() has to know about it besides."""
    called: tuple = ()      # (number, name) in the names that KiCad makes for nets: the first number of a stack of
                            # pins, and the name without the function that is chosen for the pin
    jumper: str = ""        # pins of a symbol that have the same one are joined inside the part (KiCad 10 and 11)
    drawn: str = ""         # what its symbol says as its number: "[4,5]" for a stack, "1" for a pin whose pad is "A1"


def _turn(angle, mirror):
    """The matrix that takes a place in a library symbol (y up) to the sheet (y down). KiCad turns it, then mirrors it.
    """
    cos, sin = round(math.cos(math.radians(angle))), round(math.sin(math.radians(angle)))
    x, y = -1 if "y" in mirror else 1, -1 if "x" in mirror else 1
    return x * cos, x * -sin, y * -sin, y * -cos


class _Body:
    """What a library symbol looks like for one unit, body style, turn and choice of pin functions, from its place."""

    def __init__(self, lib, unit, style, turn, chosen, look, empty):
        self.drawings = []              # [(points, closed, filled, width)]
        self.texts = []                 # [model.Text]
        self.pins = []                  # [Pin]
        self.parts = []                 # the boxes round each of them, as KiCad has them for the marks of rule areas
        self.braces = []                # like drawings: they belong to the numbers of pins, not to the body
        self.turn, self.look, self.empty = turn, look, empty
        names, numbers = find(lib, "pin_names") or [], find(lib, "pin_numbers") or []
        self.inside = _num(names, "offset", 0.508)
        self.show_names, self.show_numbers = not _yes(names, "hide"), not _yes(numbers, "hide")
        for part in findall(lib, "symbol"):
            of_unit, of_style = part[1].rsplit("_", 2)[-2:]
            if int(of_unit) in (0, unit) and int(of_style) in (0, style):
                for node in part:
                    if type(node) is list and "private" not in [x for x in node[1:3] if type(x) is str]:
                        self._add(node, chosen)
        joined = [set(group) for group in (find(lib, "jumper_pin_groups") or [])[1:]]
        for p in self.pins:
            p.jumper = next((f"group {n}" for n, group in enumerate(joined) if p.number in group),
                            p.number if _yes(lib, "duplicate_pin_numbers_are_jumpers") else "")
        points = [p for d in self.drawings for p in d[0]] + [(p.x, p.y) for p in self.pins]
        self.box = curves.box(points) if points else (0, 0, 0, 0)
        self.drawings += self.braces

    def _sheet(self, x, y):
        a, b, c, d = self.turn
        return a * x + b * y, c * x + d * y

    def _add(self, node, chosen):
        kind = node[0]
        if kind == "pin":
            self._pin(node, chosen)
        elif kind in SHAPES:
            points, closed = _outline(node)
            self._line([self._sheet(*p) for p in points], closed, node)
        elif kind == "text":
            if not _hidden(node):                                   # its angle is in tenths of a degree
                font, (a, b, c, d) = _Font(node), self.turn
                angle, align, _ = _upright(self.turn, _angle(node) / 10, font.align, "")
                # a turn leaves the text above or below its place, and so do some of the ways to mirror it
                other = a * d > b * c and (angle == 90) == (a < 0)
                texts = _write("symbol", node[1], *self._sheet(*_at(node)), font, angle, align,
                               OTHER.get(font.level, "") if other else font.level)
                self.texts += texts
                self.parts += [_text_box(texts, font)] if texts else []
        elif kind == "text_box":
            (x, y), (w, h) = _at(node), _at(node, "size")
            corners = [self._sheet(*p) for p in _corners((x, y, x + w, y + h))]
            self._line(corners, True, node)
            self.texts += _in_box("symbol", node[1], node, curves.box(corners), _upright(self.turn, _angle(node), "", "")[0])

    def _line(self, points, closed, node):
        width, filled = self.look.stroke(node)
        if width >= 0 or filled:
            self.drawings.append((points, closed, filled, max(width, 0)))
        self.parts.append(_grown(curves.box(points), max(_line_width(node), 0) / 2))

    def _text(self, *what):
        self.texts += _write(*what)

    def _pin(self, node, chosen):
        kind, shape, name, number = node[1], node[2], find(node, "name"), find(node, "number")
        called, digits = ("" if x[1] == self.empty else _word(x).replace(" ", "_") for x in (name, number))
        title = called
        for other in findall(node, "alternate"):
            if other[1] == chosen.get(number[1]):
                title, kind, shape = _word(other), other[2], other[3]
        x, y = self._sheet(*_at(node))
        angle, long, hidden = math.radians(_angle(node)), _num(node, "length"), _yes(node, "hide")
        u, v = round(math.cos(angle)), round(math.sin(angle))                           # towards the body
        dx, dy = self._sheet(u, v)
        stack = _stacked(digits)
        self.pins += [Pin(one, title, kind, x, y, "", hidden, (stack[0], called), drawn=digits) for one in stack]
        if hidden:
            return
        foot = x + dx * long, y + dy * long                                             # where it meets the body
        self.parts.append(_grown(curves.box([(x, y), foot]), 15 * MIL))
        name_font, number_font = _Font(name), _Font(number)
        for points in _pin_lines(shape, kind, (x, y), foot, (-dx, -dy), self.look.pin_symbol):
            self.drawings.append((points, False, False, self.look.line))
        self._pin_texts(title if self.show_names and name_font.size else "", name_font,
                        digits if self.show_numbers and number_font.size else "", number_font,
                        (x, y), foot, (dx, dy), sum(self._sheet(-abs(v), abs(u))) > 0)

    def _pin_texts(self, name, name_font, number, number_font, end, foot, to_body, under):
        """A pin's name stands inside the body and its number over its line. If the names have no distance from the
        body, they are over the line and the numbers under it. `under` is for stacks, see _stack()."""
        gap, (x, y), (dx, dy), angle = self.look.pin_gap, foot, to_body, 0 if to_body[0] else 90
        on_line, middle = bool(name) and not self.inside, ((x + end[0]) / 2, (y + end[1]) / 2)

        def beside(away, along=0):
            return (middle[0] + away, middle[1] + along) if angle else (middle[0] + along, middle[1] + away)

        if name and self.inside:
            self._text("pin", name, x + dx * self.inside, y + dy * self.inside, name_font, angle,
                       "left" if dx > 0 or dy < 0 else "right", "middle")
        elif name:
            self._text("pin", name, *beside(-gap), name_font, angle, "center", "bottom")
        long = _length(number, number_font) + 3 * number_font.pen
        if re.fullmatch(r"\[.*,.*\]", number) and long > math.dist(end, foot):
            self._stack(number[1:-1].split(","), number_font, angle, beside, under or on_line)
        elif number:
            self._text("pin", number, *beside(gap if on_line else -gap), number_font, angle, "center",
                       "top" if on_line else "bottom")

    def _stack(self, numbers, font, angle, beside, under):
        """The numbers of a stack of pins that are longer than the pin: one a line, between braces. They turn with the
        symbol, so they can also be under the line (or to the right of one that stands)."""
        size, line = font.size, STACK * font.size
        start = self.look.pin_gap if under else -self.look.pin_gap - len(numbers) * line
        rows = [start + (i + 0.5) * line for i in range(len(numbers))]
        for one, row in zip(numbers, rows):
            self._text("pin", one, *beside(row), font, angle, "center", "middle")
        wide = max(_length(one, font) for one in numbers) / 2 + 1.5 * font.pen + size / 3
        top, bottom = rows[0] - size * 2 / 3, rows[-1]
        for side in (-1, 1):
            brace = [(wide, top), (wide + size / 6, top), (wide + size / 3, (top + bottom) / 2),
                     (wide + size / 6, bottom), (wide, bottom)]
            self.braces.append(([beside(y, side * x) for x, y in brace], False, False, self.look.line))


def _area(node):
    """The box (x0, y0, x1, y1) of a node with a place and a size."""
    (x, y), (w, h) = _at(node), _at(node, "size")
    return x, y, x + w, y + h


def _moved(box, x, y):
    return box[0] + x, box[1] + y, box[2] + x, box[3] + y


def _grown(box, x, y=None):
    """A box that is larger on all its sides."""
    x0, y0, x1, y1 = box
    y = x if y is None else y
    return x0 - x, y0 - y, x1 + x, y1 + y


def _round(boxes):
    """The box round some boxes."""
    return curves.box([p for box in boxes for p in (box[:2], box[2:])])


def _corners(box):
    x0, y0, x1, y1 = box
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def touches(outline, box):
    """Does a closed outline have anything in common with a box? A box can be as thin as a wire or a place."""
    x0, y0, x1, y1 = (round(v, 4) for v in box)
    outline = [(round(x, 4), round(y, 4)) for x, y in outline]
    if any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in outline):
        return True
    sides, inside = list(zip(outline, outline[1:] + outline[:1])), False
    for (ax, ay), (bx, by) in sides:                            # is the box in the outline?
        if (ay > y0) != (by > y0) and x0 < ax + (bx - ax) * (y0 - ay) / (by - ay):
            inside = not inside
    # a line that crosses a box crosses one of its diagonals
    return inside or any(_meet(a, b, (x0, y0), (x1, y1)) or _meet(a, b, (x0, y1), (x1, y0)) for a, b in sides)


def _meet(a, b, c, d):
    """Do the lines from a to b and from c to d have a place in common?"""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return all(min(a[i], b[i]) <= max(c[i], d[i]) and min(c[i], d[i]) <= max(a[i], b[i]) for i in (0, 1)) \
        and side(a, b, c) * side(a, b, d) <= 0 and side(c, d, a) * side(c, d, b) <= 0


def _stacked(number):
    """The numbers of pins that share one place: "[1,2,5-8]" is 1, 2, 5, 6, 7 and 8 (KiCad 10 and 11)."""
    if not re.fullmatch(r"\[.*\]", number):
        return [number]
    out = []
    for item in number[1:-1].split(","):
        span = re.fullmatch(r"([^-]*?)(\d+)-\1(\d+)", item)
        if span and int(span[2]) <= int(span[3]) < int(span[2]) + 10000:        # a damaged file can say anything
            out += [f"{span[1]}{n}" for n in range(int(span[2]), int(span[3]) + 1)]
        elif "-" in item:
            return [number]
        elif item:
            out.append(item)
    return out or [number]


def _pads(node, lib, footprint):
    """{what the symbol says as the number of a pin: its pad} for a placed symbol. In KiCad 11 a library symbol can have
    maps from its pins to the pads of its footprints, and the symbol on the sheet can choose one and change it."""
    own = find(node, "pin_map_override") or []
    mode = val(own, "mode", "library_default")
    if mode == "identity":
        return {}
    maps = {m[1]: {e[1]: e[2] for e in findall(m, "entry")} for m in findall(find(lib, "pin_maps") or [], "pin_map")}
    of_footprint = next((val(f, "map") for f in findall(find(lib, "associated_footprints") or [], "footprint")
                         if f[1] == footprint), None)
    pads = maps.get(val(own, "map")) if mode == "named_map" else None
    pads = dict(maps.get(of_footprint, {}) if pads is None else pads)
    if mode in ("library_default", "named_map"):
        pads.update({e[1]: e[2] for e in findall(own, "edit")[::-1]})       # of two for one pin the first one counts
    return pads


def _mapped(pins, pads):
    """The pins with the numbers of their pads. A pad "[D1-D3]" is a stack again."""
    out = []
    for p in pins:
        if p.drawn not in pads:
            out.append(p)
        elif p.number == p.called[0]:                                   # the first pin of a stack stands for all of it
            out += [replace(p, number=one) for one in _stacked(pads[p.drawn])]
    return out


def _pin_lines(shape, kind, end, foot, out, size):
    """The lines of a pin: `end` is where a wire joins it, `foot` where it meets the body, `out` the way from there."""
    (x, y), (ox, oy) = foot, out

    def at(along, across=0.0, up=0.0):
        """A place seen from the foot: across the pin, or up (to the left for a pin that stands)."""
        return (x + ox * along + oy * across - (up if oy else 0), y + oy * along + ox * across - (up if ox else 0))

    lines, start = [], foot
    if shape in ("inverted", "inverted_clock"):
        ring = curves.circle(at(size), size)
        lines.append([*ring, ring[0]])
        start = at(2 * size)
    if shape in ("clock", "inverted_clock", "clock_low"):
        lines.append([at(0, size), at(-2 * size), at(0, -size)])
    if shape == "edge_clock_high":
        lines.append([at(0, size), at(2 * size), at(0, -size)])
        start = at(2 * size)
    if shape in ("input_low", "clock_low"):
        lines.append([at(2 * size), at(2 * size, up=2 * size), foot])
    if shape == "output_low":
        lines.append([at(0, up=2 * size), at(2 * size)])
    if shape == "non_logic":
        lines += [[at(-size, -size), at(size, size)], [at(-size, size), at(size, -size)]]
    if kind == "no_connect":
        lines += _cross(*end, 15 * MIL)
    return [*lines, [start, end]] if start != end else lines


def _cross(x, y, r):
    return [[(x - r, y - r), (x + r, y + r)], [(x + r, y - r), (x - r, y + r)]]


def _in_box(layer, text, node, box, angle, uuid=""):
    """The texts of a text box or of a cell of a table: within its margins, with KiCad's line breaks."""
    font, (x0, y0, x1, y1) = _Font(node), box
    margins = find(node, "margins")
    left, top, right, bottom = map(_number, margins[1:5]) if margins else \
        [font.size * 0.75 + max(0, _line_width(node)) / 2] * 4
    text = _wrap(readable(text), font, (y1 - y0 - top - bottom) if angle else (x1 - x0 - left - right))
    if angle:
        x = {"top": x0 + left, "middle": (x0 + x1) / 2, "bottom": x1 - right}[font.level]
        y = {"left": y1 - bottom, "center": (y0 + y1) / 2, "right": y0 + top}[font.align]
    else:
        x = {"left": x0 + left, "center": (x0 + x1) / 2, "right": x1 - right}[font.align]
        y = {"top": y0 + top, "middle": (y0 + y1) / 2, "bottom": y1 - bottom}[font.level]
    return _write(layer, text, x, y, font, angle, uuid=uuid)


class _Look:
    """What the project says about how its sheets are drawn, in millimetres."""

    def __init__(self, settings):
        def number(key, default):
            value = _setting(settings, "schematic", "drawing", key)
            return value if isinstance(value, (int, float)) else default

        self.line = number("default_line_thickness", 6) * MIL
        self.pin_symbol = number("pin_symbol_size", 25) * MIL
        self.text_gap = number("text_offset_ratio", 0.15)           # from a label's wire to its text, in heights
        self.pin_gap = (4 + round(24 * self.text_gap)) * MIL + self.line            # from a pin to its number
        self.label_margin = number("label_size_ratio", 0.375)       # round the text of a global label
        self.junction = self.line * {0: 0, 1: 1.7, 2: 4, 4: 9, 5: 12}.get(number("junction_size_choice", 3), 6)
        # the pages on which a global label is, written beside it
        self.show_pages, self.own_page, self.short_pages, self.before_pages, self.after_pages = (
            _setting(settings, "schematic", "drawing", "intersheets_ref_" + key) or none
            for key, none in (("show", False), ("own_page", False), ("short", False), ("prefix", ""), ("suffix", "")))

    def stroke(self, node):
        """(width of the line, below 0 for none; filled) of a shape. An area with a colour of its own is left open,
        because a model.Drawing has no colours; if it has no line it gets one, so that it can be seen."""
        width, fill = _line_width(node), find(node, "fill") or []
        kind, own = val(fill, "type", "none"), any(_number(c) for c in (find(fill, "color") or [])[1:])
        filled = kind == "outline" or kind == "color" and not own
        return self.line if not width or width < 0 and not filled and kind != "none" else width, filled


# ---------------------------------------------------------------- files and their uses
FLAGS = ("dnp", "nobom", "offboard", "nopos")


class _Nodes(dict):
    """{kind: [node, ...]}, with nothing for a kind that is not there."""

    def __missing__(self, kind):
        return []


class _File:
    """A sheet file, parsed once."""

    def __init__(self, path, data, cuts=False):
        self.path, self.size = path, len(data)
        # the parser leaves the escaped line breaks of a text alone
        text = re.sub(r"\\(.)", lambda m: {"n": "\n", "r": ""}.get(m[1], m[0]), data.decode("utf-8"))
        tree = parse(text)
        if tree[0] != "kicad_sch":
            raise ValueError("it is not a schematic")
        self.items = _Nodes()
        for node in tree[1:]:
            if type(node) is list and node:
                self.items.setdefault(node[0], []).append(node)
        self.id = _id(tree)
        self.format = int(val(tree, "version", 0))
        self.cuts = cuts or self.format > TEN
        self.empty = "~" if self.format < 20250318 else ""          # how a text that is empty was written
        self.libs = {lib[1]: lib for libs in self.items["lib_symbols"] for lib in findall(libs, "symbol")}
        self.areas = [(_points(find(node, "polyline")), flags) for node in self.items["rule_area"]
                      for flags in [_flags(node)] if any(flags.values())]
        self.bodies = {}

    def lib(self, node):
        """The library symbol of a placed one, [] if it is not in the file."""
        return self.libs.get(val(node, "lib_name")) or self.libs.get(val(node, "lib_id")) or []

    def fields(self, node):
        """{name: text} of the fields of a symbol or a sheet's box. KiCad 10 and 11 cut the blanks off the ends of its own
        ones, also in older files. In KiCad 9 they stay, and "GND " is another net than "GND"."""
        none = None if node[0] == "sheet" else self.empty
        return {name: "" if text == none else text.strip() if self.cuts and name in (*OWN, "Sheetname") else text
                for name, text in _fields(node).items()}

    def drawing(self, lib):
        """The library symbol that holds the drawing: another one, if this one only extends it."""
        for _ in range(9):
            parent = val(lib or [], "extends")
            if not parent:
                break
            lib = self.libs.get(parent) or self.libs.get(lib[1].partition(":")[0] + ":" + parent)
        return lib


@dataclass
class _Use:
    """One use of a sheet file, and what the boxes that lead to it say about everything on it."""
    ids: str
    name: str
    path: str
    page: str = ""
    fields: dict = field(default_factory=dict)          # of its box
    above: "_Use" = None                                # the sheet that holds its box
    box: list = None                                    # the node of its box
    suffix: str = ""                                    # of the references on it (KiCad 11)
    file: _File = None                                  # None if it cannot be read
    number: int = -1                                    # of the sheet it gives
    names: "_Names" = None                              # what the text variables stand for on it
    marks: dict = None                                  # what holds for everything on it: {"" or a variant: its FLAGS}

    def line(self):
        """This use, the one above it, and so on to the top."""
        return [self, *(self.above.line() if self.above else [])]


class _Names:
    """What ${NAME} stands for: the first of some dicts that has the name as it is written. Only the fields of a symbol,
    `own`, have their names in capitals here and are found in any spelling. `other` gives the _Names of another symbol
    or of a sheet's box, for ${R5:VALUE}."""

    def __init__(self, *dicts, own={}, other=lambda key: None):
        self.dicts, self.own, self.other = dicts, own, other

    def get(self, name, default=None):
        """A name that is not known stays as it is. The default is not used: expand() gives what it found for the name
        in capitals, where KiCad does not look."""
        for names, key in ((self.own, name.upper()), *((names, name) for names in self.dicts)):
            if key in names:
                return names[key]
        key, _, rest = name.partition(":")
        other = self.other(key) if rest else None
        if not other:
            return f"${{{name}}}"
        # the variables in a text of another symbol are those of that symbol
        return re.sub(r"\$\{([^${}]+)\}", lambda m: f"${{{key}:{m[1]}}}", str(other.get(rest)))


def _flags(node, inverted=False):
    """{flag: value} of the marks a node has: only those that are written, for the node of a variant."""
    keys = (("dnp", "dnp", "yes"), ("nobom", "in_bom", "yes" if inverted else "no"), ("offboard", "on_board", "no"),
            ("nopos", "in_pos_files", "no"))
    return {flag: value == yes for flag, key, yes in keys for value in [val(node, key)] if value is not None}


def _marks(node, stored, file, above, box=None):
    """{"" or a variant: its FLAGS} of a symbol or a sheet's box: its own marks, those of all boxes `above`
    it, and those of the rule areas that `box` touches. A file older than 2026-03-06 holds in_bom of a variant the wrong
    way round, and KiCad does not look at on_board in a variant of a box."""
    own = _flags(node)
    variants = {val(v, "name", ""): _flags(v, file.format < 20260306) for v in findall(stored, "variant")}
    for flags in variants.values() if node[0] == "sheet" else []:
        flags.pop("offboard", None)
    areas = [flags for outline, flags in file.areas if box and touches(outline, box)]
    return {name: tuple({**own, **variants.get(name, {})}.get(flag, False) or above.get(name, above[""])[i]
                        or any(flags.get(flag) for flags in areas)
                        for i, flag in enumerate(FLAGS)) for name in ["", *above, *variants]}


@dataclass
class Schematic(M.Schematic):
    """With what nets.connect() has to know about it besides."""
    format: int = 0         # the newest "version" of its files, or a higher one if a newer KiCad is in use (TEN, ELEVEN)


class _Reader:
    def __init__(self, root, variables, settings, major):
        self.root, self.settings = root, settings
        self.format = ELEVEN + 1 if major > 10 else TEN + 1 if major > 9 else 0
        self.variables = {"VARIANT": "", **variables, "PROJECTNAME": root.stem,
                          "CURRENT_DATE": datetime.date.today().isoformat()}
        self.look = _Look(settings)
        self.files, self.uses, self.notes, self.missing = {}, [], [], []
        self.size = 0                                   # bytes of all sheets together, each as often as it is used
        self.sums = {}                                  # {file: its checksums}, also of one that is no schematic
        self.boxes = {}                                 # {path of ids: the use that a sheet's box makes, read or not}
        self.stored6 = {}                               # what KiCad 6 stored in the root file, by the path of its item
        self.renamed = {}                               # {(ids of a sheet, id of a symbol): reference with its suffix}
        self.others, self.pages = {}, {}                # made when a text first asks for them: see _other, _page_list
        self.bad = Counter()                            # {(file, kind of item): how many could not be read}
        aliases = _setting(settings, "schematic", "bus_aliases")
        self.aliases = dict(aliases) if isinstance(aliases, dict) else {}       # of buses; they hold on all sheets

    # ------------------------------------------------------------ the tree of sheets
    def schematic(self):
        for file, top_id, name, path in self._tops():
            self._walk(file, _Use("/" + top_id if top_id else "", name, path, fields={
                "Sheetfile": self.relative(file)}))
        if not self.uses:
            raise ReviewError(self.notes[0])
        if self.uses[0].file.format < SEVEN:
            self._renew()
        self.format = max(self.format, *(use.file.format for use in self.uses))
        self._number_pages()
        if any(use.suffix for use in self.uses) and self.format > ELEVEN:
            self._suffixes()
        sheets = [self._sheet(use) for use in self.uses]
        self.notes += [f"{file}: {n} {'item' if n == 1 else 'items'} of the kind {kind} could not be read and "
                       f"{'is' if n == 1 else 'are'} not shown" for (file, kind), n in self.bad.items()]
        n = sum("@{" in text for x in sheets for s in x.symbols for text in (s.value, *s.fields.values()))
        if n:                                           # KiCad 11 also has the results in its parts list
            self.notes.append(f"Fields that KiCad calculates, @{{...}}, are shown as they are written ({n})")
        whole, *alike = self._sums()
        files = {self.relative(path): self.sums[path][0] for path, file in self.files.items() if file}
        return Schematic(self.root, sheets, files, whole, alike, self.missing, self._variants(sheets), self.notes,
                         self.format)

    def _number_pages(self):
        """Sort the sheets as KiCad does. KiCad 9 leaves a page number that is there twice. In KiCad 10 and 11 the first
        sheet keeps it, and each other one gets the lowest that is free, as do the sheets without one. Which is the
        first? The one that comes first below its own sheet at the top, and if they are equal, a hash of the ids says it."""
        def order(use):
            return _page_order(use.page)

        places = Counter()
        for use in self.uses:
            top = use.line()[-1].ids
            use.number = places[top]
            places[top] += 1
        self.uses.sort(key=lambda use: (use.number, _hash(use.ids)))
        self.uses.sort(key=order)
        taken, seen = {use.page for use in self.uses}, {""}
        for use in self.uses if self.format > TEN else ():
            if use.page in seen:
                use.page = next(n for n in map(str, itertools.count(1)) if n not in taken)
                taken.add(use.page)
            seen.add(use.page)
        self.uses.sort(key=order)
        for number, use in enumerate(self.uses):
            use.number = number

    def _tops(self):
        """[(file, id, name, path)] of the sheets at the top. The id is empty where it is the file's own: KiCad then
        writes none, or one of zeros."""
        tops = []
        for t in _setting(self.settings, "schematic", "top_level_sheets") or []:
            if isinstance(t, dict) and t.get("filename"):
                uuid, name = t.get("uuid") or "", unescape(expand(t.get("name") or "", self.variables)).strip()
                tops.append((_tidy(self.root.parent / t["filename"]), uuid if uuid.strip("0-") else "", name,
                             f"/{name}/"))
        if len(tops) > 1 and _tidy(self.root) in [t[0] for t in tops]:
            return tops
        return [(_tidy(self.root), "", "", "/")]

    def _open(self, path):
        """The parsed file, or None with a note that says why."""
        if path not in self.files:
            try:
                if foreign(path, self.root.parent):
                    raise OSError(0, "it lies on another computer than the project")
                data = read_file(path)
                self.sums[path] = sums(data)
                self.files[path] = file = _File(path, data, self.format > TEN)
                for alias in file.items["bus_alias"]:
                    self.aliases.setdefault(alias[1], (find(alias, "members") or [])[1:])
            except (OSError, *DAMAGED) as e:
                why = {FileNotFoundError: "it is not there", UnicodeDecodeError: "it is not text"}.get(type(e)) \
                    or getattr(e, "strerror", None) or "it is damaged or no schematic"
                self.files[path] = None
                self.missing.append(self.relative(path))
                self.notes.append(f"the sheet file {self.missing[-1]} cannot be read: {why}")
        return self.files[path]

    def _walk(self, path, use):
        """Add one use of a sheet file, and those that the boxes on it make of other files."""
        use.file = file = self._open(path)
        if file is None:
            return
        use.ids = use.ids or "/" + file.id
        if not use.above:
            old = {p[1].strip("/"): p for kind in ("sheet_instances", "symbol_instances") for i in file.items[kind]
                   for p in findall(i, "path")}
            use.page = _page(old.pop("", []))
            self.stored6.update(old)
        self.uses.append(use)
        self.size += file.size
        if len(self.uses) > MOST or self.size > BIGGEST:
            raise ReviewError(f"the schematic has more than {MOST} sheets, or more than {BIGGEST // 1_000_000} MB of them, "
                              f"and {path.name} is one of those used too often: look in KiCad which sheets open it")
        for box in sorted(file.items["sheet"], key=lambda box: (*_at(box), _id(box))):
            fields, page = file.fields(box), _page(self.stored(use.ids, box, False))
            names = _Names(fields, *(u.fields for u in use.line()), self.variables)
            name, down = unescape(expand(fields.get("Sheetname", ""), names)), _tidy(self.sheet_file(path, fields))
            below = _Use(f"{use.ids}/{_id(box)}", name, f"{use.path}{name}/", page, fields, use, box)
            below.suffix = use.suffix + expand(fields.get("Reference Suffix", ""), names)
            self.boxes.setdefault(below.ids, below)
            if down in [u.file.path for u in use.line()]:
                self.notes.append(f"the sheet {below.path} opens a sheet that it is on: {down.name}")
            else:
                self._walk(down, below)

    def sheet_file(self, above, fields):
        """The file that a box on the sheet file `above` opens. Its name can hold variables, and "\\" if the project
        comes from Windows."""
        return above.parent / expand(fields.get("Sheetfile", ""), self.variables).strip().replace("\\", "/")

    def stored(self, ids, item, elsewhere=True):
        """What the files store for a symbol or a sheet's box at one place: the node that holds its reference or page.
        elsewhere: if there is none, the one for another place, as KiCad does it for references."""
        found = [(path[1], project[1], path) for i in findall(item, "instances") for project in findall(i, "project")
                 for path in findall(project, "path")]
        here = [node for path, _, node in found if path == ids]
        if here:
            return here[-1]
        old = self.stored6.get(_way(ids, item))
        if old or not elsewhere:
            return old or []
        project = [node for _, name, node in found if name == self.root.stem]
        return (project + [node for _, _, node in found] + [[]])[0]

    def _renew(self):
        """Change the symbols of an old project as KiCad 9, 10 and 11 do when they open it. Where KiCad 6 kept a value
        and a footprint for every place, all places get those of the last sheet, in the order of the boxes. Up to
        KiCad 7.0 a power symbol named its net with its hidden pin: now its value does, so it gets the pin's name."""
        for use in self.uses:
            for node in use.file.items["symbol"]:
                old, lib = self.stored6.get(_way(use.ids, node), []), use.file.lib(node)
                new = {"Value": val(old, "value"), "Footprint": val(old, "footprint")}
                pin = next((p for part in findall(lib, "symbol") for p in findall(part, "pin")), [])
                if find(lib, "power") and "power_in" in pin[1:2] and _yes(pin, "hide"):
                    new["Value"] = val(pin, "name")
                for p in findall(node, "property"):
                    p[2] = new.get(p[1]) or p[2]

    def relative(self, path):
        try:
            return Path(os.path.relpath(path, self.root.parent)).as_posix()
        except ValueError:                              # another drive of Windows
            return path.as_posix()

    def _sums(self):
        """One checksum over all sheet files, as kicad-spice makes it, for each kind of line ends. It takes the files in
        the order in which it finds them, which matters if two of them have the same name."""
        seen, todo = [], [Path(top[0]) for top in self._tops()]
        while todo:
            path = todo.pop(0)
            file = self.files.get(_tidy(path))
            if path not in seen and _tidy(path) in self.sums:
                seen.append(path)
                todo += [self.sheet_file(path, _fields(box)) for box in file.items["sheet"]] if file else []
        seen.sort(key=lambda p: p.name)
        rows = zip(*(self.sums[_tidy(path)] for path in seen))
        return [hashlib.sha256("".join(f"{path.name}\0{one}\n" for path, one in zip(seen, row)).encode()).hexdigest()
                for row in rows]

    def marks(self, use):
        """What the boxes that lead to a sheet say about everything on it: {"" or a variant: its FLAGS}."""
        if use.marks is None and not use.above:
            use.marks = {"": (False,) * len(FLAGS)}
        elif use.marks is None:
            file, node, box = use.above.file, use.box, None
            if file.areas and self.format > ELEVEN:             # in KiCad 10 a rule area holds for symbols only
                fields = [_field(p, "", expand(_word(p, 2), self.sheet_names(use)), "")[1]
                          for p in findall(node, "property") if not _hidden(p)]
                box = _round([_grown(_area(node), max(_line_width(node), 0) / 2), *fields])
            use.marks = _marks(node, self.stored(use.above.ids, node, False), file, self.marks(use.above), box)
        return use.marks

    # ------------------------------------------------------------ names and references
    def _title(self, use):
        """{TITLE: ..., COMMENT9: ...}: the texts of a title block. KiCad fills them in from the project alone."""
        block = next(iter(use.file.items["title_block"] if use.file else []), [])
        texts = {"TITLE": val(block, "title", ""), "REVISION": val(block, "rev", ""),
                 "ISSUE_DATE": val(block, "date", ""), "COMPANY": val(block, "company", ""),
                 **{f"COMMENT{n}": "" for n in range(1, 10)},
                 **{f"COMMENT{c[1]}": c[2] for c in findall(block, "comment")}}
        return {name: expand(text, _Names(self.variables)) for name, text in texts.items()}

    def sheet_names(self, use):
        """What the text variables stand for on a sheet: the fields of its box, its place and its title block, then the
        fields of the boxes above it, and at last what the project says."""
        if use.names is None:
            above = self.sheet_names(use.above) if use.above else _Names({})
            names = {name: expand(text, above) for name, text in above.dicts[0].items()}
            names.update({name: f"${{{name}}}" if f"${{{name}}}" in text else text      # in itself it stays as it is
                          for name, text in self._title(use).items()})
            names.update({"#": use.page, "##": str(len(self.uses)), "SHEETPATH": use.path, "FILENAME": self.root.name})
            names.update({name: text for name, text in use.fields.items() if name not in ("Sheetname", "Sheetfile")})
            names.update({"SHEETNAME": use.name or ("" if use.above or self.format <= TEN else "Root"),
                          "SHEETFILE": use.fields.get("Sheetfile", "")})
            use.names = _Names(names, self.variables, other=self._other)
        return use.names

    def reference(self, use, node):
        """(reference, unit) of a symbol on a sheet."""
        stored = self.stored(use.ids, node)
        ref = val(stored, "reference") or _fields(node).get("Reference", "")
        return self.renamed.get((use.ids, _id(node)), ref), int(val(stored, "unit") or val(node, "unit") or 1)

    def _suffixes(self):
        """End the references with the suffixes of their sheets, as KiCad 11 does it, or take them off. One that has no
        number yet, "U?", gets none."""
        on = bool(_setting(self.settings, "schematic", "annotation", "reused_sheet_suffixes"))
        parts = defaultdict(list)
        for use in self.uses:
            for node in use.file.items["symbol"]:
                ref, unit = self.reference(use, node)
                base = ref[:-len(use.suffix)] if use.suffix and ref.endswith(use.suffix) else ref
                parts[base, val(node, "lib_id")].append((use, _id(node), unit))
        for (base, _), some in parts.items():
            one = len({unit for _, _, unit in some}) == len(some)       # one part with its units on several sheets
            for use, uuid, _ in some:
                suffix = min(u.suffix for u, _, _ in some) if one else use.suffix
                self.renamed[use.ids, uuid] = base + suffix if on and base[-1:] != "?" else base

    def _other(self, key):
        """The _Names of a symbol or of a sheet's box that a text asks for: by the reference of the part, or as KiCad
        itself writes it, by its id or its path of ids."""
        if not self.others:
            for use in self.uses:
                for node in use.file.items["symbol"]:
                    for name in (self.reference(use, node)[0], _id(node), f"{use.ids}/{_id(node)}"):
                        self.others.setdefault(name, (use, node))
            for ids, use in self.boxes.items():
                for name in (ids.rpartition("/")[2], ids):
                    self.others.setdefault(name, (use, None))
        use, node = self.others.get(key) or self.others.get(key.rpartition("/")[2]) or (None, None)
        return self.symbol_names(use, node) if node else self.sheet_names(use) if use else None

    def page_list(self, name, here):
        """The pages of the sheets that have a global label of this name, as KiCad writes them beside each of them."""
        if not self.pages:
            for use in self.uses:
                for node in use.file.items["global_label"]:
                    pages = self.pages.setdefault(expand(node[1], self.sheet_names(use)), {})
                    pages[use.number] = use.page
        look = self.look
        pages = [page for number, page in self.pages[name].items() if number != here or look.own_page]
        text = f"{pages[0]}..{pages[-1]}" if look.short_pages and len(pages) > 2 else ",".join(pages)
        return look.before_pages + text + look.after_pages

    def fields(self, use, node, variant=""):
        """{name: text} of the fields of a symbol at one place, as people read them."""
        fields = self._stored_fields(use, node, variant)
        if any("${" in text for text in fields.values()):
            names = self.symbol_names(use, node, variant)
            fields = {name: expand(text, names) for name, text in fields.items()}
        return fields

    def _stored_fields(self, use, node, variant):
        """The same with their variables. A variant changes only fields that the symbol has."""
        fields = use.file.fields(node)
        for v in findall(self.stored(use.ids, node), "variant") if variant else []:
            if val(v, "name") == variant:
                new = {val(f, "name"): val(f, "value", "") for f in findall(v, "field")}
                fields.update({name: text for name, text in new.items() if name in fields})
        return fields

    def symbol_names(self, use, node, variant=""):
        """What the text variables stand for in the fields of a symbol."""
        (ref, unit), lib, sheet = self.reference(use, node), use.file.lib(node), self.sheet_names(use)
        fields, of_lib = self._stored_fields(use, node, variant), _fields(lib)
        marks = _marks(node, self.stored(use.ids, node), use.file, self.marks(use))
        marks = dict(zip(FLAGS, marks.get(variant, marks[""])))
        library, _, name = val(node, "lib_id", "").rpartition(":")
        letter = unit_letter(unit, self.settings)
        footprint = fields.get("Footprint", "").partition(":")
        own = {**{k.upper(): "" for k in OWN}, **{k.upper(): v for k, v in fields.items()},
               "REFERENCE": ref + (letter if _units(lib) > 1 else ""), "SHORT_REFERENCE": ref, "UNIT": letter,
               "FOOTPRINT_LIBRARY": footprint[0], "FOOTPRINT_NAME": footprint[2],
               "SYMBOL_LIBRARY": library, "SYMBOL_NAME": name, "SYMBOL_KEYWORDS": of_lib.get("ki_keywords", ""),
               "SYMBOL_DESCRIPTION": of_lib.get("Description") or of_lib.get("ki_description", ""),
               "DNP": "DNP" if marks["dnp"] else "",
               "EXCLUDE_FROM_BOM": "Excluded from BOM" if marks["nobom"] else "",
               "EXCLUDE_FROM_BOARD": "Excluded from board" if marks["offboard"] else "",
               "EXCLUDE_FROM_SIM": "Excluded from simulation" if _yes(node, "exclude_from_sim") else "",
               **({"VARIANT": variant} if variant else {})}
        return _Names(*sheet.dicts, own=own, other=sheet.other)

    def _variants(self, sheets):
        """{name: description} of the design variants (KiCad 10 and 11)."""
        out = {v["name"]: v.get("description") or "" for v in _setting(self.settings, "schematic", "variants") or []
               if isinstance(v, dict) and v.get("name")}
        for name in (name for sheet in sheets for symbol in sheet.symbols for name in symbol.variants):
            out.setdefault(name, "")
        return out

    # ------------------------------------------------------------ one sheet
    def _sheet(self, use):
        items, names = use.file.items, self.sheet_names(use)
        paper = (items["paper"] or [[0, "A4"]])[0]
        size = tuple(map(_number, paper[2:4])) if paper[1] == "User" else PAPER.get(paper[1], PAPER["A4"])
        width, height = size[::-1] if "portrait" in paper else size
        title, rev, date, company, *comments = (expand(text, names) for text in self._title(use).values())
        while comments and not comments[-1]:
            comments.pop()
        page = use.page or str(use.number + 1)          # without one KiCad 9 prints its place in the list, but ${#} is empty
        sheet = M.Sheet(use.name or self.root.stem, use.path, use.ids, page, self.relative(use.file.path),
                        use.above.number if use.above else -1, title, rev, date, company, comments, width, height)
        one = _Sheet(self, use, sheet, names)
        for kind, nodes in items.items():
            add = one.READ.get(kind)
            for node in nodes if add else []:
                try:
                    add(one, node)
                except DAMAGED:
                    self.bad[self.relative(use.file.path), kind] += 1
            if not add and kind not in UNSEEN:
                self.bad[self.relative(use.file.path), kind] += len(nodes)
        one.cut_wires()
        return sheet


def _tidy(path):
    return Path(os.path.normpath(path))


def _way(ids, item):
    """The path of ids to an item as KiCad 6 wrote it: without the root sheet."""
    return "/".join([*ids.split("/")[2:], _id(item)])


def _fields(node):
    """{name: text} of the fields of a symbol or a sheet's box. KiCad 6 wrote "Sheet name"."""
    fields = {_word(p): _word(p, 2) for p in findall(node, "property")}
    for old, new in (("Sheet name", "Sheetname"), ("Sheet file", "Sheetfile")):
        if old in fields:
            fields.setdefault(new, fields.pop(old))
    return fields


def _units(lib):
    """How many units a library symbol has."""
    return max((int(part[1].rsplit("_", 2)[-2]) for part in findall(lib or [], "symbol")), default=1) or 1


def _page(node):
    """The page number that a node stores, "" if it has none. KiCad takes blanks out, and shows an empty one as "#"."""
    page = val(node, "page")
    return "" if page is None else re.sub(r"\s", "", page) or "#"


def _hash(ids):
    """The number that KiCad makes of a path of ids."""
    def mix(numbers):
        out = 0
        for n in numbers:
            out ^= (n + 0x9E3779B9 + (out << 6) + (out >> 2)) % 2 ** 64
        return out

    hexes = (re.sub("[^0-9a-f]", "", one.lower()).zfill(32)[:32] for one in ids.split("/")[1:])
    return mix(mix(bytes.fromhex(one)) for one in hexes)


def _page_order(page):
    """KiCad sorts whole numbers first, then sheets without a page number, then texts."""
    return (0, int(page), []) if re.fullmatch(r"-?\d+", page) else (2 if page else 1, 0, natural(page))


# ---------------------------------------------------------------- what is on a sheet
class Entry(M.Wire):
    """The short slanted piece that leads from a bus to a wire. Nothing joins with it but at its ends."""


class _Sheet:
    """Fills one model.Sheet from the items of its file."""

    def __init__(self, reader, use, sheet, names):
        self.reader, self.use, self.file, self.sheet, self.names = reader, use, use.file, sheet, names
        self.look = reader.look
        self.junctions = []

    def shown(self, text):
        return expand(text, self.names) if "${" in text else text

    def draw(self, layer, points, uuid="", closed=False, filled=False, width=0.0):
        self.sheet.drawings.append(M.Drawing(layer, points, closed, filled, width or self.look.line, uuid))

    def cross_out(self, box, uuid):
        """The cross that KiCad draws over what is not fitted."""
        a, b, c, d = _corners(box)
        self.draw("dnp", [a, c], uuid, width=3 * self.look.line)
        self.draw("dnp", [b, d], uuid, width=3 * self.look.line)

    # ------------------------------------------------------------ wires
    def wire(self, node):
        (x1, y1), (x2, y2) = _points(node)
        self.sheet.wires.append(M.Wire(x1, y1, x2, y2, bus=node[0] == "bus", uuid=_id(node)))

    def bus_entry(self, node):
        (x, y), (dx, dy) = _at(node), _at(node, "size")
        self.sheet.wires.append(Entry(x, y, round(x + dx, 6), round(y + dy, 6), uuid=_id(node)))

    def junction(self, node):
        x, y = _at(node)
        self.junctions.append((x, y))
        size = _num(node, "diameter") or self.look.junction
        if size > 0:
            self.draw("junction", curves.circle((x, y), size / 2), _id(node), True, True)

    def no_connect(self, node):
        for line in _cross(*_at(node), 24 * MIL):
            self.draw("noconnect", line, _id(node))

    def cut_wires(self):
        """Cut the wires at the junctions on them."""
        wires, places = self.sheet.wires, sorted(set(self.junctions))
        self.sheet.wires = out = []
        for w in wires:
            x0, x1, y0, y1 = *sorted((w.x1, w.x2)), *sorted((w.y1, w.y2))
            on = [p for p in places if x0 <= p[0] <= x1 and y0 <= p[1] <= y1 and p not in ((w.x1, w.y1), (w.x2, w.y2))
                  and abs((w.x2 - w.x1) * (p[1] - w.y1) - (w.y2 - w.y1) * (p[0] - w.x1)) < 1e-4] if places else []
            ends = [(w.x1, w.y1), *(on if (w.x1, w.y1) < (w.x2, w.y2) else on[::-1]), (w.x2, w.y2)]
            out += [replace(w, x1=a[0], y1=a[1], x2=b[0], y2=b[1]) for a, b in zip(ends, ends[1:])] if on else [w]

    # ------------------------------------------------------------ symbols
    def symbol(self, node):
        use, file, reader, uuid, (x, y) = self.use, self.file, self.reader, _id(node), _at(node)
        (ref, unit), stored, lib = reader.reference(use, node), reader.stored(use.ids, node), file.lib(node)
        drawn, power, fields = file.drawing(lib), find(lib, "power"), reader.fields(use, node)
        if power and ref[:1] != "#" and reader.format <= TEN:       # KiCad 9 sees to it that no power symbol is a part
            ref = "#" + ref
        turn, units = _turn(_angle(node), val(node, "mirror", "")), _units(drawn)
        body = self._body(node, drawn, unit, turn)
        box = _moved(body.box, x, y) if body else (x, y, x, y)
        if box[2] - box[0] + box[3] - box[1] < 1.27:            # too small to be seen
            box = _grown(box, 1.27)
        letter = unit_letter(unit, reader.settings) if units > 1 else ""
        texts, boxes = self._fields(node, {**fields, "Reference": ref + letter}, turn)
        boxes += [_moved(part, x, y) for part in body.parts] if body else []
        marks = _marks(node, stored, file, reader.marks(use), _round(boxes) if file.areas and boxes else None)
        dnp, nobom, offboard, nopos = marks[""]
        s = M.Symbol(ref, unit, units, fields.get("Value", ""), val(node, "lib_id", ""), x, y, box,
                     footprint=fields.get("Footprint", ""), datasheet=fields.get("Datasheet", ""),
                     description=fields.get("Description") or _fields(lib).get("ki_description", ""),
                     fields={k: v for k, v in fields.items() if k not in OWN and not k.startswith("ki_")},
                     dnp=dnp, nobom=nobom, offboard=offboard, nopos=nopos, uuid=uuid,
                     power=("local" if "local" in power else True) if power else False,
                     variants=self._variants(node, marks, fields))
        if body:
            pins = _mapped(body.pins, _pads(node, lib, s.footprint))
            s.pins = [replace(p, x=round(x + p.x, 6), y=round(y + p.y, 6)) for p in pins]
            for points, closed, filled, width in body.drawings:
                self.draw("symbol", [(x + px, y + py) for px, py in points], uuid, closed, filled, width)
            self.sheet.texts += [replace(t, x=x + t.x, y=y + t.y, uuid=uuid) for t in body.texts]
        else:
            self.draw("symbol", _corners(box), uuid, True)
            reader.notes.append(f"{use.path}: the drawing of {ref} ({s.lib}) is missing in {file.path.name}, so its "
                                f"pins are not known")
        if dnp:
            self.cross_out(box, uuid)
        self.sheet.texts += texts
        self.sheet.symbols.append(s)

    def _fields(self, node, shown, turn):
        """([Text], [the box round each field]) of the fields of a symbol that are not hidden."""
        texts, boxes = [], []
        for p in findall(node, "property"):
            if not _hidden(p):
                layer = {"Reference": "ref", "Value": "value"}.get(p[1], "field")
                some, box = _field(p, layer, shown[p[1]], _id(node), turn)
                texts += some
                boxes.append(box)
        return texts, boxes

    def _body(self, node, lib, unit, turn):
        if not lib:
            return None
        style = int(val(node, "body_style") or val(node, "convert") or 1)
        chosen = {p[1]: val(p, "alternate") for p in findall(node, "pin") if find(p, "alternate")}
        key = lib[1], unit, style, turn, tuple(chosen.items())
        if key not in self.file.bodies:
            self.file.bodies[key] = _Body(lib, unit, style, turn, chosen, self.look, self.file.empty)
        return self.file.bodies[key]

    def _variants(self, node, marks, shown):
        """{variant: what it changes}: its FLAGS, value and fields. KiCad fills in the variables in the fields anew for
        every variant."""
        out = {}
        for name in marks:
            new = {flag: its for flag, its, own in zip(FLAGS, marks[name], marks[""]) if its != own}
            fields = self.reader.fields(self.use, node, name) if name else {}
            fields = {k: text for k, text in fields.items() if text != shown[k]}
            if "Value" in fields:
                new["value"] = fields.pop("Value")
            if fields:
                new["fields"] = fields
            if new:
                out[name] = new
        return out

    # ------------------------------------------------------------ labels
    def label(self, node):
        self.sheet.labels.append(self._label(node, KIND[node[0]]))

    def _label(self, node, kind, names=None):
        """A label of any kind, with its text and its outline drawn. The way it points comes from its alignment, as in
        KiCad: a text that ends at its place runs to the left or down."""
        font, uuid, (x, y), text = _Font(node), _id(node), _at(node), expand(_word(node), names or self.names)
        shape = node[2] if kind == "pin" else val(node, "shape", "input")
        way = -1 if font.align == "right" else 1
        dx, dy = (0, -way) if _angle(node) % 180 else (way, 0)
        out = M.Label(kind, self._members(text), x, y, {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}[dx, dy],
                      uuid=uuid)
        gap, up, outline = self._form(kind, shape, text, font)
        start = x + dx * gap - (0 if dx else up), y + dy * gap - (up if dx else 0)              # of its text
        outline = [(x + dx * a + dy * b, y + dy * a + dx * b) for a, b in outline]
        points = list(outline)                                  # all that its box goes round
        if outline:
            self.draw("label", outline, uuid, True)
        for line, filled in _flag(shape, _num(node, "length", 2.54)) if kind == "class" else ():
            line = [(x + dy * a + dx * b, y - dx * a + dy * b) for a, b in line]                # it stands on its place
            self.draw("class", line, uuid, len(line) > 2, filled)
            points += line
        self._label_fields(node, out, text, (start[0] - x, start[1] - y) if kind == "global" else (0, 0))
        texts = _write("label", text, *start, font, 0 if dx else 90, "", font.level if kind == "local" else "middle",
                       uuid)
        self.sheet.texts += texts
        if texts:
            box = _covers(texts, font)
            points += [box[:2], box[2:]]
        out.box = curves.box(points or [(x, y)])
        return out

    def _label_fields(self, node, label, text, by):
        """Draw the fields of a label that are not hidden. KiCad moves those of a global label with its text, `by` some
        way. The text of a net class flag is the class that it gives."""
        for p in findall(node, "property"):
            shown, seen = self.shown(_word(p, 2)), not _hidden(p)
            if label.kind == "global" and "${INTERSHEET_REFS}" in shown:
                shown = shown.replace("${INTERSHEET_REFS}", self.reader.page_list(text, self.use.number))
                seen = self.look.show_pages                     # the project says it, not the file
            if seen:
                layer = "class" if label.kind == "class" else "field"
                self.sheet.texts += _field(p, layer, shown, label.uuid, by=by)[0]
            if label.kind == "class" and p[1].replace(" ", "").lower() == "netclass":
                label.text = shown

    def _form(self, kind, shape, text, font):
        """(how far along its way the text of a label starts, how far above its line, the outline round it)"""
        size, look = font.size, self.look
        if kind == "class":
            return 0, 0, []
        if kind == "local":
            return 0, look.text_gap * size + font.pen, []
        if kind == "global":                                    # its text is a little lower: room for a bar over it
            margin, points_back = look.label_margin * size, shape in ("input", "bidirectional", "tri_state")
            long = _length(readable(text), font) + 4 * font.pen + 2 * margin
            return margin + 0.75 * size * points_back, -0.0715 * size, _tag(shape, points_back, long,
                                                                            size / 2 + margin, font.pen)
        # the pin of a sheet's box shows an input the way a label shows an output: both point to where the signal goes
        shape = {"input": "output", "output": "input"}.get(shape, shape) if kind == "pin" else shape
        arrow = ARROW.get(shape, ARROW["passive"])
        return size * (1 + look.text_gap), 0, [(a * size / 2, b * size / 2) for a, b in arrow]

    def _members(self, text):
        """The text of a label, with the names that a bus alias stands for in the place of it."""
        def fill(match):
            return re.sub(r"[^ ,{}]+", lambda m: " ".join(self.reader.aliases.get(m[0]) or [m[0]]), match[0])

        return re.sub(r"(?<![~^_$])\{[^{}]+\}", fill, text) if "{" in text else text

    def sheet_box(self, node):
        reader, uuid, area = self.reader, _id(node), _area(node)
        below = reader.boxes[f"{self.use.ids}/{uuid}"]
        names = reader.sheet_names(below)                       # its texts are filled in as those of the sheet it opens
        self.draw("sheet", _corners(area), uuid, True, width=self.look.stroke(node)[0])
        box = M.SheetBox(below.name, reader.relative(reader.sheet_file(self.file.path, _fields(node))), area,
                         below.number, uuid=uuid)
        for p in findall(node, "property"):
            name, text = p[1].replace(" ", ""), expand(_word(p, 2), names)
            text = {"Sheetname": unescape(text), "Sheetfile": f"File: {text}"}.get(name, text)
            if not _hidden(p):
                layer = "title" if name in ("Sheetname", "Sheetfile") else "field"
                self.sheet.texts += _field(p, layer, text, uuid)[0]
        box.pins = [self._label(p, "pin", names) for p in findall(node, "pin")]
        if _yes(node, "dnp"):
            self.cross_out(area, uuid)
        self.sheet.boxes.append(box)

    # ------------------------------------------------------------ texts and drawings
    def text(self, node):
        x, y = _at(node)
        if not _hidden(node):                                   # KiCad itself puts it a quarter of a millimetre higher
            self.sheet.texts += _write("note", self.shown(node[1]), x, y - 0.25, _Font(node),
                                       90 if _angle(node) % 180 else 0, uuid=_id(node))

    def text_box(self, node):
        self._lines(node, _corners(_area(node)), True)
        self._cell(node)

    def _cell(self, node):
        self.sheet.texts += _in_box("note", self.shown(node[1]), node, curves.box(_corners(_area(node))),
                                    90 if _angle(node) % 180 else 0, _id(node))

    def table(self, node):
        """The texts of the cells, and the lines between and around them."""
        cells = [c for c in findall(find(node, "cells"), "table_cell") if (find(c, "span") or [0, "1", "1"])[1] != "0"]
        border, between, uuid = find(node, "border") or [], find(node, "separators") or [], _id(node)
        places = [_area(c) for c in cells]
        x0, y0, x1, y1 = _round(places)
        for cell, (left, top, right, bottom) in zip(cells, places):
            self._cell(cell)
            header = _yes(border, "header") and top <= y0 + 1e-6
            if right < x1 - 1e-6 and (header or _yes(between, "cols")):
                self.draw("note", [(right, top), (right, bottom)], uuid)
            if bottom < y1 - 1e-6 and (header or _yes(between, "rows")):
                self.draw("note", [(left, bottom), (right, bottom)], uuid)
        if _yes(border, "external"):
            self.draw("note", _corners((x0, y0, x1, y1)), uuid, True)

    def shape(self, node):
        self._lines(node, *_outline(node))

    def rule_area(self, node):
        self._lines(find(node, "polyline"), _points(find(node, "polyline")), True, "rule area")

    def _lines(self, node, points, closed, layer="note"):
        width, filled = self.look.stroke(node)
        if width >= 0 or filled:
            self.draw(layer, points, _id(node), closed, filled, max(width, 0))

    def image(self, node):
        (x, y), scale = _at(node), _num(node, "scale", 1)
        data = "".join(find(node, "data")[1:])
        kind, width, height = _picture(base64.b64decode(data))
        w, h = width * scale, height * scale
        self.sheet.images.append((x - w / 2, y - h / 2, w, h, f"data:image/{kind};base64,{data}"))

    READ = {"wire": wire, "bus": wire, "bus_entry": bus_entry, "junction": junction, "no_connect": no_connect,
            "symbol": symbol, "label": label, "global_label": label, "hierarchical_label": label,
            "netclass_flag": label, "directive_label": label, "sheet": sheet_box, "text": text, "text_box": text_box,
            "table": table, "image": image, "rule_area": rule_area, **dict.fromkeys(SHAPES, shape)}


KIND = {"label": "local", "global_label": "global", "hierarchical_label": "sheet", "netclass_flag": "class",
        "directive_label": "class"}
# the outlines of hierarchical labels, along and across their way, in half heights of their text
ARROW = {"input": [(0, 0), (1, 1), (2, 1), (2, -1), (1, -1)], "output": [(2, 0), (1, 1), (0, 1), (0, -1), (1, -1)],
         "bidirectional": [(0, 0), (1, 1), (2, 0), (1, -1)], "tri_state": [(0, 0), (1, 1), (2, 0), (1, -1)],
         "passive": [(0, 1), (2, 1), (2, -1), (0, -1)]}


def _tag(shape, points_back, long, half, pen):
    """The outline of a global label, along and across its way."""
    front = half if points_back else 0
    back = half if shape in ("output", "bidirectional", "tri_state") else 0
    wide, end = half + pen, front + long
    return [(front, wide), (end, wide), (end + back, 0), (end, -wide), (front, -wide), (0, 0)]


def _flag(shape, long):
    """[(points, filled)] of a net class flag, along its stem and across it."""
    size = 20 * MIL * {"dot": 0.7, "rectangle": 0.8}.get(shape, 1)
    stem = ([(0, 0), (long - size, 0)], False)
    if shape == "diamond":
        return [stem, ([(long - size, 0), (long, 2 * size), (long + size, 0), (long, -2 * size)], False)]
    if shape == "rectangle":
        return [stem, (_corners((long - size, 2 * size, long + size, -2 * size)), False)]
    return [stem, (curves.circle((long, 0), size), shape == "dot")]


def _picture(data):
    """(kind, width, height) of an image in millimetres. KiCad takes 300 dots an inch if the file does not say it."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", data[16:24])
        at, dots = 8, 300
        while at + 8 < len(data):
            length, name = struct.unpack(">I4s", data[at:at + 8])
            if name == b"pHYs" and data[at + 16] == 1:                      # dots for a metre
                dots = round(round(struct.unpack(">I", data[at + 8:at + 12])[0] / 100) * 2.54) or 300
            if name in (b"pHYs", b"IDAT"):
                break
            at += length + 12
        return "png", width * 25.4 / dots, height * 25.4 / dots
    if data[:2] == b"\xff\xd8":
        at, dots = 2, 300
        while at + 9 < len(data):
            mark, length = data[at + 1], struct.unpack(">H", data[at + 2:at + 4])[0]
            if mark == 0xE0 and data[at + 4:at + 8] == b"JFIF" and data[at + 11]:          # for an inch or a centimetre
                dots = round(struct.unpack(">H", data[at + 12:at + 14])[0] * (2.54 if data[at + 11] == 2 else 1)) or 300
            if mark in (0xC0, 0xC1, 0xC2):
                height, width = struct.unpack(">HH", data[at + 5:at + 9])
                return "jpeg", width * 25.4 / dots, height * 25.4 / dots
            at += length + 2
    raise ValueError("not a picture that can be shown")
