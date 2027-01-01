"""Read a .kicad_pcb into a model.Board: its parts, copper, holes, outline, stack-up, drawings and texts.

kicad-physics has a reader that is proven on the boards of KiCad 9, 10 and 11. Its copy in `copied/` reads the file, and
works out on which layers a pad or a via has no land. What a review needs beside that is taken here from the same tree,
so that the file is parsed only once: every footprint, the exact shape of every pad, the holes, what is drawn and
written, the outline.

What differs between the formats:

- a net is a number up to KiCad 9 and a name from 10;
- a footprint's place is an (at ...) up to 10 and a (transform ...), which can also scale it, from 11;
- a zone inside a footprint is in the board's frame up to 10 and in the footprint's own from 11. A dimension inside a
  footprint is in the board's frame in all of them, and so is the angle of a pad or a text;
- from 10 on, a pad's pin name can end with the pad's number ("VDD_3");
- KiCad 9 says which sides of a via are covered with solder mask, newer ones say it for each side.

Nothing is left out silently: what is not read, and copper that is read in a simpler form, is counted in `Board.notes`.
Only the look of the rest is plainer without a word: a line is never dashed there, and a text not cut out of a box.
"""
import datetime
import hashlib
import math
import re
import textwrap
import threading
from collections import ChainMap, namedtuple
from pathlib import Path

from . import curves
from .copied.kicad_physics import board as physics
from .copied.kicad_physics.board import _f, _filled, _rot, _stroke, _xy, _yes, in_polygon
from .copied.kicad_physics.sexpr import Q, find, findall, parse, val
from .errors import ReviewError
from .model import Board, Drawing, Drawn, Footprint, Layer, Pad, Text, Track, Via, Zone
from .project import read_file
from .schematic import _number
from .text import expand, readable, unescape

OLDEST, NEWEST = 20211014, 20261031     # the formats of KiCad 6, the first that is like today's, and of KiCad 11
JOIN = 0.01             # mm: the widest gap between two lines of the outline that is bridged, as in KiCad
DOT = 1e-6              # mm2: what covers no more than that has no size, as KiCad counts in millionths of a millimetre
THIN = 0.1              # mm: the line KiCad draws where a file gives no width
LETTER = 0.87           # how wide a letter is, on average, in KiCad's own font, as a part of the size of the text

# KiCad's titles of the layers that have another name in the file, and the kinds of the layers by the end of the name
TITLES = {"Adhes": "Adhesive", "SilkS": "Silkscreen", "CrtYd": "Courtyard", "Dwgs.User": "User.Drawings",
          "Cmts.User": "User.Comments", "Eco1.User": "User.Eco1", "Eco2.User": "User.Eco2"}
KINDS = {"Cu": "copper", "Mask": "mask", "Paste": "paste", "SilkS": "silk", "Adhes": "adhesive", "CrtYd": "courtyard",
         "Fab": "fab", "Edge.Cuts": "edge", "Margin": "margin"}
PADS = {"smd": "smd", "thru_hole": "through", "np_thru_hole": "hole", "connect": "edge", "non_component": "smd"}
CORNERS = ("top_left", "top_right", "bottom_right", "bottom_left")
DASHED = ("dash", "dot", "dash_dot", "dash_dot_dot")
METAL = re.compile(r"\b(al|alu|alumin(i)?um|metal|ims|mcpcb|copper (core|base))\b(?! (oxide|nitride))", re.I)

# what stands beside the drawings in a board or a footprint and is not one of them. Whatever is not named here and not
# read is counted in the notes, so that something new in the file cannot get lost
SILENT = set("""version generator generator_version general paper title_block layers setup net net_class embedded_fonts
    embedded_files group generated variants variant net_chains component_classes segment arc via zone footprint pad
    model uuid tstamp tedit locked placed layer at transform descr tags path sheetname sheetfile units attr clearance
    zone_connect thermal_width thermal_gap solder_mask_margin solder_paste_margin solder_paste_ratio
    solder_paste_margin_ratio private_layers net_tie_pad_groups duplicate_pad_numbers_are_jumpers jumper_pad_groups
    autoplace_cost90 autoplace_cost180 stackup point grid_item constraint constraints custom_property""".split())
UNREAD = {"image": "Reference pictures are left out", "drill_map": "Drill maps are left out",
          "drill_chart": "Drill charts are left out", "stackup_table": "Tables of the stack-up are left out"}
ELSEWHERE = "Tracks, vias and zones on copper layers that the board does not have are left out"

_Home = namedtuple("_Home", "owner place names")       # the board or a footprint, its frame, the variables of its texts


# ---------------------------------------------------------------- the file
_reading = threading.local()                           # the tree of the file this thread is reading


def _parse(text):
    """The parser of the copied reader. It keeps the tree, so that a file is parsed once for both readers, and turns the
    "\\n" of a text with several lines into a new line."""
    text = re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "", "t": "\t"}.get(m[1], m[0]), text)
    _reading.tree = parse(text)
    return _reading.tree


physics.parse = _parse                                 # the only things that are changed in the copied reader
physics.float = _number


def read(path, variables={}):
    """The board in a .kicad_pcb file. variables: the text variables of its project, {name: value}."""
    path = Path(path)
    data = _file(path)
    try:
        lands = physics.load(path)
        board = _Reader(path, _reading.tree, lands, variables).board
    except (ArithmeticError, AttributeError, LookupError, StopIteration, TypeError, ValueError) as e:
        if str(e) == "unbalanced parentheses":
            raise ReviewError(f"{path.name} is cut off or damaged: its parentheses do not match") from None
        raise ReviewError(f"{path.name} is damaged, or holds something this tool cannot read "
                          f"({type(e).__name__}: {e})") from e
    finally:
        _reading.tree = None
    board.sha256 = hashlib.sha256(data).hexdigest()
    return board


def _file(path):
    """The bytes of a board file. A ReviewError says what is wrong with a file that is none, or too old."""
    try:
        data = read_file(path)
        text = data.decode("utf-8")
    except OSError as e:
        raise ReviewError(f"{path.name} cannot be read: {e.strerror}") from None
    except UnicodeDecodeError:
        raise ReviewError(f"{path.name} is damaged, or no KiCad board: it is not a text in UTF-8") from None
    if not text.strip():
        raise ReviewError(f"{path.name} is empty")
    head = re.match(r"\s*\(\s*kicad_pcb\s*\(\s*version\s+(\d{1,9})\s*\)", text)
    if not head:
        raise ReviewError(f"{path.name} is not a KiCad board")
    if int(head[1]) < OLDEST:
        raise ReviewError(f"{path.name} was saved by KiCad 5 or older: open it in KiCad 9, 10 or 11 and save it")
    if "\n<<<<<<< " in text and "\n>>>>>>> " in text:
        raise ReviewError(f"{path.name} holds the marks of a git merge that was not finished")
    return data


class _Fields(dict):
    """The fields of a footprint, by their names in capitals. A text finds them in any spelling, unlike all else."""

    def __contains__(self, name):
        return super().__contains__(name.upper())

    def __getitem__(self, name):
        return super().__getitem__(name.upper())


class _Reader:
    """Fills a model.Board from the tree of a file."""

    def __init__(self, path, tree, lands, variables):
        self.tree, self.format = tree, int(val(tree, "version"))
        version = lands.version.replace("?", "6 or 7") if self.format < 20240108 else lands.version
        self.board = b = Board(path, format=version, layers=_layers(find(tree, "layers")))
        self.layers = {x.name: x for x in b.layers}
        self.nets = {n[1]: str(n[2]) for n in findall(tree, "net") if len(n) > 2}
        self.bare = {}                                 # (reference, pad number) -> [the layers where it has no land]
        for key, pads in lands.pads.items():
            self.bare[key] = iter([p.bare for p in pads])
        self.on_layers, self.simpler, self.edges = {}, {}, []
        self.names = self._title_block(variables)
        self._zones(tree, b)
        self._footprints()
        if any(True for pads in self.bare.values() for _ in pads):
            raise ValueError("the pads cannot be told apart")
        self._tracks()
        self._vias(lands.vias)
        self._drawings(tree, _Home(b, physics._Place(0, 0), self.names))
        self._outline()
        self._stack()
        if self.format > NEWEST:
            b.notes.append(f"The file was saved by a newer KiCad than this tool knows (format {self.format}): "
                           "something in it may be missing here")
        b.notes += [f"{what} ({n})" for what, n in sorted(self.simpler.items())]

    # ------------------------------------------------------------ what all parts of a file have in common
    def _note(self, what):
        self.simpler[what] = self.simpler.get(what, 0) + 1

    def _on(self, node):
        """The layers a node is on, in the board's order. "*.Cu" are all copper layers, "F&B.Cu" the two outer ones."""
        names = (*(find(node, "layers") or ())[1:], *(find(node, "layer") or ())[1:2])
        if names not in self.on_layers:
            some = set(names)
            for n in names:
                if n[:2] == "*.":
                    some |= {x for x in self.layers if x.endswith(n[1:])}
                elif n[:4] == "F&B.":
                    some |= {"F" + n[3:], "B" + n[3:]}
            self.on_layers[names] = tuple(x for x in self.layers if x in some)
        return self.on_layers[names]

    def _net(self, node):
        """The full name of a node's net: KiCad 9 numbers the nets and lists them once, newer files name them."""
        n = find(node, "net")
        if n is None or len(n) < 2:
            return ""
        numbered = len(n) == 2 and n[1].isdigit() and not isinstance(n[1], Q)
        return self.nets.get(n[1], "") if numbered else str(n[-1])

    def _title_block(self, variables):
        """Reads the title block. Gives the variables that every text on the board can use, {name: text}. KiCad fills in
        the title block from the project alone: its "${REVISION}" is the project's variable of that name."""
        b, node = self.board, find(self.tree, "title_block") or []
        names = {**variables, "PROJECTNAME": b.path.stem, "FILENAME": b.path.name, "FILEPATH": b.path.name,
                 "CURRENT_DATE": datetime.date.today().isoformat(), "VARIANT": "", "VARIANT_DESC": ""}
        texts = {"TITLE": val(node, "title", ""), "REVISION": val(node, "rev", ""), "ISSUE_DATE": val(node, "date", ""),
                 "COMPANY": val(node, "company", ""), **{f"COMMENT{i}": "" for i in range(1, 10)},
                 **{f"COMMENT{c[1]}": c[2] for c in findall(node, "comment")}}
        texts = {name: expand(text, names) for name, text in texts.items()}
        b.title, b.rev, b.date, b.company, *b.comments = map(readable, texts.values())
        while b.comments and not b.comments[-1]:
            b.comments.pop()
        return names | {name: text for name, text in texts.items() if f"${{{name}}}" not in text}

    # ------------------------------------------------------------ footprints
    def _footprints(self):
        some = [(node, self._footprint(node)) for node in findall(self.tree, "footprint")]
        for node, home in some:                        # a text can name a field of any footprint: they come first
            fp, place = home.owner, home.place
            zones = str(val(node, "zone_connect", ""))
            fp.pads = [self._pad(p, home, zones) for p in findall(node, "pad")]
            self._drawings(node, home)
            fp.zones = self._zones(node, fp, place if self.format >= physics.FOOTPRINT_FRAME else None)
            fp.body = _body(fp, place)
        self.board.footprints = [home.owner for _, home in some]
        self._pin_names()

    def _footprint(self, node):
        """A footprint with what its properties and flags say, as a _Home for its pads and drawings."""
        fields = {str(p[1]): str(p[2]) for p in findall(node, "property")
                  if not p[1].startswith(("ki_", "KiLib_")) and p[1] not in ("Sheetname", "Sheetfile")}
        for t in findall(node, "fp_text"):             # KiCad 6 and 7
            if t[1] in ("reference", "value"):
                fields[t[1].capitalize()] = str(t[2])
        library, _, name = str(node[1]).rpartition(":")
        own = _Fields({"REFERENCE": "", "VALUE": ""} | {key.upper(): text for key, text in fields.items()})
        more = {"FOOTPRINT_LIBRARY": library, "FOOTPRINT_NAME": name}
        for p in findall(node, "pad"):
            net = self._net(p)
            more |= {f"NET_NAME({p[1]})": net, f"SHORT_NET_NAME({p[1]})": net.rpartition("/")[2],
                     f"PIN_NAME({p[1]})": str(val(p, "pinfunction", ""))}
        uuid = _uuid(node)
        for who in (uuid, own["REFERENCE"]) if self.format > 20241229 else (uuid,):        # KiCad 9 knows only ids
            for key, text in (*own.items(), *fields.items(), *more.items()):
                self.names.setdefault(f"{who}:{key}", text)            # "${R1:VALUE}" is that of the first R1
        names = ChainMap(more, own, self.names)
        ref, value, _, datasheet, description = (
            unescape(expand(fields.pop(k, ""), names)) for k in ("Reference", "Value", "Footprint", "Datasheet",
                                                                  "Description"))
        attr, place = find(node, "attr") or [], physics._place(node)
        return _Home(Footprint(
            ref, value, str(node[1]), place.x, place.y, place.angle,
            "back" if val(node, "layer") == "B.Cu" else "front", uuid, str(val(node, "path", "")),
            "smd" if "smd" in attr else "through" if "through_hole" in attr else "", description, datasheet,
            {k: unescape(expand(v, names)) for k, v in fields.items()},
            dnp="dnp" in attr, nobom="exclude_from_bom" in attr, nopos="exclude_from_pos_files" in attr,
            boardonly="board_only" in attr,            # KiCad 11 can also make a body itself, without a file
            models=[str(m[1]) for m in findall(node, "model") if isinstance(m[1], str) and
                    not (_yes(m, "hide") or "hide" in m)]), place, names)

    def _pad(self, node, home, zones):
        """A pad with its exact copper. A pad of the solder mask or the paste only has a shape too, but no layers. `zones`
        is how the part says that copper zones join its pads."""
        number, kind, shape, place = str(node[1]), node[2], node[3], home.place
        at, size, drill, layers = find(node, "at"), find(node, "size"), find(node, "drill") or [], self._on(node)
        copper = tuple(x for x in layers if x.endswith(".Cu"))
        # the copied reader knows the pads on copper, in the same order, and where they have no land
        bare = next(self.bare[home.names["REFERENCE"], number]) if copper else ()
        if kind == "np_thru_hole" or not copper:       # KiCad gives them no number, whatever the file says
            number = ""
        if kind == "thru_hole":                        # and puts a plated hole on every copper layer
            copper = self.board.copper
        copper = tuple(x for x in copper if x not in bare)
        x, y = place.point(_number(at[1]), _number(at[2]))
        angle = _number(at[3]) if len(at) > 3 else 0.0
        mean = (place.sx + place.sy) / 2               # KiCad keeps what is round in a scaled footprint round
        su, sv = place.scale_at(angle)
        hole = [_number(v) for v in drill[1:] if not isinstance(v, list) and v != "oval"]
        if hole and kind in ("thru_hole", "np_thru_hole"):
            slot = "oval" in drill
            hole = (x, y, hole[0] * (su if slot else mean), hole[-1] * (sv if slot else mean), angle)
        else:
            hole = ()
        offset = find(drill, "offset")                 # the copper stands off the hole, or off the pad's own place
        if offset is not None:
            dx, dy = _rot(_number(offset[1]) * su, _number(offset[2]) * sv, angle)
            x, y = x + dx, y + dy
        if shape == "circle":
            su = sv = mean
        w, h = _number(size[1]) * su, _number(size[2]) * sv
        if kind == "np_thru_hole" and hole and shape in ("circle", "oval") and w <= hole[2] and h <= hole[3]:
            copper = ()                                # a bare hole: KiCad gives it a pad as large as itself
        shapes = self._pad_shapes(node, shape, physics._Place(x, y, angle, su, sv), w, h)
        if find(node, "padstack") is not None:
            self._note("Pads with another shape on some layers are shown with the one of the top layer")
        self._machined(node)
        home.owner.drawings += [_painted(x, s, _uuid(node)) for x in layers for s in shapes
                                if not x.endswith((".Cu", ".Mask", ".Paste"))]
        return Pad(number, self._net(node), unescape(str(val(node, "pinfunction", ""))), str(val(node, "pintype", "")),
                   PADS.get(kind, "smd"), x, y, copper, shapes if copper or not hole else [], hole,
                   tuple(x for x in layers if x.endswith((".Mask", ".Paste"))), _uuid(node),
                   str(val(node, "zone_connect", zones)) == "0")

    def _pad_shapes(self, node, shape, frame, w, h):
        """The shapes of a pad's copper. `frame` is the pad's own: its lines are scaled in it, w and h are already."""
        x, y, angle = frame.x, frame.y, frame.angle
        if shape == "custom":
            shape = val(find(node, "options") or [], "anchor", "circle")
            more = [s for g in (find(node, "primitives") or [])[1:] if g[0][3:] in LINES for s in _copper(g, frame)]
        else:
            more = []
        if shape == "circle":
            return [("circle", x, y, w / 2), *more]
        if shape == "oval":
            r, dx, dy = min(w, h) / 2, max(w - h, 0) / 2, max(h - w, 0) / 2
            (ax, ay), (bx, by) = _rot(-dx, -dy, angle), _rot(dx, dy, angle)
            return [("oval", x + ax, y + ay, x + bx, y + by, 2 * r) if dx or dy else ("circle", x, y, r), *more]
        if shape == "trapezoid":
            dx, dy = _f(node, "rect_delta", 1) / 2, _f(node, "rect_delta", 2) / 2
            corners = [(-w / 2 - dy, h / 2 + dx), (w / 2 + dy, h / 2 - dx), (w / 2 - dy, -h / 2 + dx),
                       (-w / 2 + dy, -h / 2 - dx)]
        else:
            short, size = min(w, h), find(node, "size")     # a scaled footprint keeps the radius of the corners
            ratio = _f(node, "roundrect_rratio", 1, 0.25) if shape == "roundrect" else 0.0
            corners = _box(w, h, min(ratio * min(_number(size[1]), _number(size[2])), short / 2),
                           _f(node, "chamfer_ratio") * short, find(node, "chamfer") or ())
        return [("poly", [(x + dx, y + dy) for dx, dy in (_rot(u, v, angle) for u, v in corners)]), *more]

    def _pin_names(self):
        """KiCad 10 and newer write "VDD_3" for the pin VDD on pad 3, once a board was updated from its schematic.
        Before that, and in older files, the name stands alone. The board as a whole tells which of the two it is: a
        connector's pins are named "Pin_3" by themselves, so they do not count."""
        def ends(p):
            return p.name.endswith("_" + p.number)

        named = [p for f in self.board.footprints for p in f.pads if p.name and p.number]
        telling = [p for p in named if p.name != "Pin_" + p.number]
        if self.format > 20241229 and telling and 2 * sum(map(ends, telling)) >= len(telling):
            for p in filter(ends, named):
                p.name = p.name[:-len(p.number) - 1]

    def _machined(self, node):
        if any(find(node, k) is not None for k in physics.MACHINED):
            self._note("Pads and vias that are drilled back, counterbored or countersunk are shown with all of their "
                       "copper")

    # ------------------------------------------------------------ tracks, vias, zones
    def _tracks(self):
        for node in self.tree:
            if node[0] in ("segment", "arc"):          # one with an open solder mask is on that layer too
                ends, layers = ("start", "end") if node[0] == "segment" else ("start", "mid", "end"), self._on(node)
                if not layers:
                    self._note(ELSEWHERE)
                    continue
                self.board.tracks.append(Track(self._net(node), layers[0], _f(node, "width"),
                                               [_xy(node, k) for k in ends], _uuid(node)))

    def _vias(self, lands):
        setup = find(self.tree, "setup") or []
        usual = {"front": True, "back": True, **_tented(setup)}
        plot = val(find(setup, "pcbplotparams") or [], "viasonmask")
        if plot is not None:                           # up to KiCad 8 it was a choice of the plot, for all vias
            usual = dict.fromkeys(usual, plot in ("no", "false"))
        for node, land in zip(findall(self.tree, "via"), lands, strict=True):
            ends = [x for x in self.board.copper if x in land.layers]
            if len(ends) != 2:
                self._note(ELSEWHERE)
                continue
            tented = {**usual, **_tented(node)}
            self.board.vias.append(Via(
                self._net(node), land.x, land.y, land.size, land.drill, *ends,
                next((k for k in ("blind", "buried", "micro") if k in node), "through"),
                tuple(side for side, layer in (("front", "F.Cu"), ("back", "B.Cu")) if layer in ends and tented[side]),
                _uuid(node)))
            if land.bare:
                self._note("Vias have no ring of copper on layers where nothing joins them, but are shown with one")
            if find(node, "padstack") is not None:
                self._note("Vias with another size on some layers are shown with the one of the top layer")
            self._machined(node)

    def _zones(self, parent, owner, place=None):
        """Reads the zones of the board or of a footprint, which stand in `place`. Gives their numbers."""
        zones, first = self.board.zones, len(self.board.zones)

        def points(node):
            some = _walk(find(node, "pts"))
            return [place.point(*p) for p in some] if place else some

        for node in findall(parent, "zone"):
            layers = self._on(node)
            if not layers:
                self._note(ELSEWHERE)
                continue
            outline, *holes = [points(p) for p in findall(node, "polygon")] or [[]]
            if not outline:                             # it covers nothing, and KiCad 10 and 11 forget it
                continue
            for hole in holes:                         # joined to the outline by a line of no width, as in a fill
                outline += outline[:1] + hole + hole[:1]
            fills = [(str(val(p, "layer")), points(p)) for p in findall(node, "filled_polygon")
                     if val(p, "layer") in layers and owner is self.board]         # KiCad makes none in a footprint
            if fills and self.format <= 20241229 and val(node, "filled_areas_thickness") != "no":
                self._note("Zones that KiCad 5 filled are shown without the line round their copper")
            rule = find(node, "keepout")
            zones.append(Zone(
                str(val(node, "net_name", "")) or self._net(node), str(val(node, "name", "")), layers, outline, fills,
                filled=val(node, "fill") == "yes", rule=rule is not None,
                keepout=tuple(c[0] for c in (rule or [])[1:] if c[1] == "not_allowed"),
                teardrop=find(find(node, "attr") or [], "teardrop") is not None,
                priority=int(val(node, "priority", 0)), uuid=_uuid(node)))
            owner.drawings += [Drawing(layer, some, True, True) for layer, some in fills if not layer.endswith(".Cu")]
        return list(range(first, len(zones)))

    # ------------------------------------------------------------ what is drawn and written
    def _drawings(self, parent, home):
        """The drawings and texts of the board or of a footprint."""
        private = {*(find(parent, "private_layers") or ())[1:]}        # only the footprint editor shows them
        for node in parent[1:]:
            if not isinstance(node, list) or private and self._on(node) and private.issuperset(self._on(node)):
                continue
            kind = node[0]
            if kind[3:] in LINES and kind[:3] in ("gr_", "fp_"):
                self._drawing(node, home)
            elif kind in ("gr_text", "fp_text", "property"):
                at = find(node, "at")
                if at is None or kind != "gr_text" and _hidden(node):      # a property without a place is only a value
                    continue
                x, y = home.place.point(_number(at[1]), _number(at[2]))
                angle = _number(at[3]) if len(at) > 3 and at[3] != "unlocked" else 0.0
                if kind != "gr_text" and not _yes(node, "unlocked") and "unlocked" not in at:
                    angle = 90 - (90 - angle) % 180    # kept readable: more than -90 and up to 90 degrees
                self._text(node, home, node[1 if kind == "gr_text" else 2], x, y, angle)
            elif kind in ("gr_text_box", "fp_text_box"):
                self._text_box(node, home)
            elif kind == "table":
                self._table(node, home)
            elif kind == "dimension":
                self._dimension(node, home)
            elif kind == "target":
                self._target(node, home)
            elif kind == "barcode":
                self._barcode(node, home)
            elif kind not in SILENT:
                self._note(UNREAD.get(kind, f'Unknown items "{kind}" are left out'))

    def _drawing(self, node, home):
        closed, points = _line(node)
        points, width = [home.place.point(*p) for p in points], _width(node, home.place)
        if any(val(node, k, "none") != "none" for k in ("start_shape", "end_shape")):
            self._note("Arrows and other shapes at the ends of lines are left out")
        for layer in self._on(node):
            if layer.endswith(".Cu"):
                self._drawn(node, home, layer, _copper(node, home.place), points[0])
                line, fill = val(find(node, "stroke") or [], "type"), str(val(node, "fill", ""))
                if line in DASHED or fill.endswith("hatch"):
                    self._note("Hatched and dashed copper is shown as solid copper")
                continue
            filled = closed and _filled(node)
            if layer == "Edge.Cuts":
                self.edges.append((closed, points))
                filled = filled and find(node, "fill") is not None     # an outline is filled only if it says so
            home.owner.drawings.append(Drawing(layer, points, closed, filled, width, _uuid(node)))

    def _drawn(self, node, home, layer, shapes, at, text=""):
        """Copper that is drawn or written."""
        ref = getattr(home.owner, "ref", "")
        self.board.drawn.append(Drawn(self._net(node), layer, shapes, *at, text, _uuid(node), ref))

    def _lines(self, node, home, lines, width):
        """The lines of a text box, a table, a dimension and the like. On a copper layer they are copper."""
        for layer in self._on(node):
            if layer.endswith(".Cu"):
                self._drawn(node, home, layer, [s for x in lines for s in _stroked(x, width or THIN)], lines[0][0])
            else:
                home.owner.drawings += [Drawing(layer, x, width=width, uuid=_uuid(node)) for x in lines]

    def _text(self, node, home, text, x, y, angle, room=0.0):
        """A text at (x, y) on the board. room: the width of the box it has to fit in."""
        effects = find(node, "effects") or []
        font, justify = find(effects, "font") or [], find(effects, "justify") or ()
        for layer in self._on(node):
            shown = readable(expand(text, ChainMap({"LAYER": self.layers[layer].title}, home.names)))
            if not shown.strip():
                continue
            if "@{" in shown:                          # from KiCad 10 on
                self._note("Texts that KiCad calculates, @{...}, are shown as they are written")
            if room:
                n = max(1, int(room / (LETTER * (_f(font, "size", 2) or 1.27))))
                shown = "\n".join(textwrap.fill(x, n, break_long_words=False, break_on_hyphens=False)
                                  for x in shown.split("\n"))
            home.owner.texts.append(Text(
                layer, shown, x, y, _f(font, "size", 1, 1.27) * home.place.sy, angle,
                next((k for k in ("left", "right") if k in justify), "center"),
                next((k for k in ("top", "bottom") if k in justify), "middle"),
                _yes(font, "bold") or "bold" in font, _yes(font, "italic") or "italic" in font, "mirror" in justify,
                _uuid(node)))
            if layer.endswith(".Cu"):
                self._drawn(node, home, layer, [], (x, y), shown)
                if "knockout" in (find(node, "layer") or ()) or val(node, "knockout") == "yes":
                    self._note("Copper with a text cut out of it is shown as the text alone")

    def _text_box(self, node, home):
        """A text in a frame, or a cell of a table."""
        corners = [home.place.point(*p) for p in _corners(node)]
        if node[0] != "table_cell" and val(node, "border", "yes") == "yes" and _stroke(node) >= 0:     # KiCad 7: < 0
            self._lines(node, home, [corners + corners[:1]], _stroke(node))
        effects = find(node, "effects") or []
        angle, justify = _f(node, "angle") + home.place.angle, find(effects, "justify") or ()
        x, y = (sum(p[i] for p in corners) / 4 for i in (0, 1))
        us, vs = zip(*(_rot(px - x, py - y, -angle) for px, py in corners))        # the box as its text sees it
        usual = 0.75 * _f(find(effects, "font") or [], "size", 1, 1.27)         # KiCad 7 and 8 do not write it
        left, top, right, bottom = (_f(node, "margins", i, usual) for i in (1, 2, 3, 4))
        left, top, right, bottom = min(us) + left, min(vs) + top, max(us) - right, max(vs) - bottom
        u, v = 0.0, top if "top" in justify else bottom if "bottom" in justify else 0.0
        if "left" in justify or "right" in justify:
            u = left if ("left" in justify) != ("mirror" in justify) else right
        du, dv = _rot(u, v, angle)
        self._text(node, home, node[1], x + du, y + dv, angle, right - left)

    def _table(self, node, home):
        """The cells of a table and the lines round them. The node (border ...) says what is round the whole table and
        under its first row, (separators ...) what is between the other cells."""
        cells, columns = findall(find(node, "cells"), "table_cell"), int(val(node, "column_count"))
        lines, header = {"border": [], "separators": []}, val(find(node, "border"), "header") == "yes"
        for i, cell in enumerate(cells):
            self._text_box(cell, home)
            row, col = divmod(i, columns)
            wide, high = (int(_f(cell, "span", k, 1)) for k in (1, 2))
            if not wide or not high:                   # it is a part of another one
                continue
            a, b, c, d = (home.place.point(*p) for p in _corners(cell))
            for line, outer, inner in (([a, b], row == 0, "rows"), ([b, c], col + wide == columns, "cols"),
                                       ([c, d], (row + high) * columns == len(cells), "rows"),
                                       ([d, a], col == 0, "cols")):
                rule, key = (("border", "external") if outer else
                             ("border", "header") if header and row == 0 else ("separators", inner))
                if val(find(node, rule), key) == "yes":
                    lines[rule].append(line)
        for rule, some in lines.items():
            if some:
                self._lines(node, home, some, _stroke(find(node, rule)))

    def _dimension(self, node, home):
        """The lines and the text of a dimension. It has the board's frame, also inside a footprint."""
        self._lines(node, home, _measure(node), _f(find(node, "style"), "thickness"))
        for text in findall(node, "gr_text"):
            at = find(text, "at")
            self._text(text, home._replace(place=physics._Place(0, 0)), text[1], _number(at[1]), _number(at[2]),
                       _number(at[3]) if len(at) > 3 else 0.0)

    def _target(self, node, home):
        """A mark to lay films on each other: a ring and a cross."""
        (x, y), half = _xy(node, "at"), _f(node, "size") / 2
        r, ends = (half, ((half, half), (half, -half))) if node[1] == "x" else (half / 1.5, ((half, 0), (0, half)))
        ring, cross = curves.circle((x, y), r), [[(x + u, y + v), (x - u, y - v)] for u, v in ends]
        self._lines(node, home, [ring + ring[:1], *cross], _f(node, "width"))

    def _barcode(self, node, home):
        """The place of a barcode, which has the board's frame, also inside a footprint."""
        at, size = find(node, "at"), find(node, "size")
        frame = physics._Place(*(_number(v) for v in at[1:4]))
        box = [frame.point(*p) for p in _box(_number(size[1]), _number(size[2]))]
        self._lines(node, home, [box + box[:1]], THIN)
        self._note("Barcodes are shown as an empty box")

    # ------------------------------------------------------------ the board as a whole
    def _outline(self):
        """The edges of the board, from everything on Edge.Cuts. In a loop inside a loop is no board, in one inside that
        there is again."""
        b = self.board
        loops, loose = _join(self.edges)
        b.gaps, nested = [*dict.fromkeys(loose)], _nest(loops)
        for loop, around, crosses in nested:
            (b.cutouts if around % 2 else b.outlines).append(loop)
            if crosses:
                b.crossed.append(loop[0])
        for _ in loops[len(nested):]:
            self._note("Loops of the outline that are drawn twice are read once")

    def _stack(self):
        b = self.board
        b.thickness = _f(find(self.tree, "general") or [], "thickness", 1, 1.6)
        stack = find(find(self.tree, "setup") or [], "stackup")
        if stack is None:                              # none was saved: Board.stack stays empty
            return
        for _, name, sheet in physics._sheets(stack):
            b.stack.append({"name": name, "type": str(val(sheet, "type", "")), "thickness": _f(sheet, "thickness"),
                            "material": str(val(sheet, "material", "")), "epsilon_r": _f(sheet, "epsilon_r") or None,
                            "color": str(val(sheet, "color", ""))})
        b.thickness = round(sum(x["thickness"] for x in b.stack), 6) or b.thickness
        color = {x["name"]: x["color"] for x in b.stack}
        b.mask_color = color.get("F.Mask") or color.get("B.Mask") or ""
        b.silk_color = color.get("F.SilkS") or color.get("B.SilkS") or ""
        b.finish = str(val(stack, "copper_finish", "")).replace("None", "")
        b.metal_core = any(METAL.search(x["material"]) for x in b.stack)


# ---------------------------------------------------------------- small things of a file
def _uuid(node):
    return str(val(node, "uuid", val(node, "tstamp", "")))


def _hidden(node):
    """Is a text of a footprint hidden? (KiCad shows a board's own texts even if their file says they are hidden.)"""
    effects = find(node, "effects") or []
    return any(_yes(x, "hide") or "hide" in x for x in (node, effects))


def _layers(node):
    """[Layer] of a board: the copper from top to bottom, then the others as they are in the file."""
    out = []
    for item in node[1:]:
        name = str(item[1])
        side, _, end = name.partition(".")
        title = str(item[3]) if len(item) > 3 else TITLES.get(name, f"{side}.{TITLES[end]}" if end in TITLES else name)
        out.append(Layer(name, title, KINDS.get(name) or KINDS.get(end, "drawing"),
                         {"F": "front", "B": "back"}.get(side, "inner" if end == "Cu" else "")))
    if sum(x.kind == "copper" for x in out) < 2:       # KiCad does not open it either
        raise ValueError("it has fewer than two copper layers")
    return sorted(out, key=lambda x: x.kind != "copper")


def _tented(node):
    """{"front": is it covered with solder mask, "back": ...}, for the sides a via or the board setup says it for."""
    says = find(node, "tenting")
    if says is None:
        return {}
    if isinstance(says[1], str):                       # KiCad 9: (tenting front back) or (tenting none)
        return {side: side in says for side in ("front", "back")}
    return {side: word == "yes" for side, word in says[1:] if word != "none"}


# ---------------------------------------------------------------- lines and shapes
def _box(w, h, radius=0.0, cut=0.0, cuts=()):
    """The outline of a box round (0, 0). Its corners are rounded by `radius`; those in `cuts` are cut off by `cut`."""
    out = []
    for i, (name, sx, sy) in enumerate(zip(CORNERS, (-1, 1, 1, -1), (-1, -1, 1, 1))):
        if name in cuts:
            x, y, ends = sx * w / 2, sy * h / 2, [(0, -sy * cut), (-sx * cut, 0)]
            out += [(x + dx, y + dy) for dx, dy in (ends if i % 2 == 0 else ends[::-1])]
        elif radius:
            out += curves.circle((sx * (w / 2 - radius), sy * (h / 2 - radius)), radius, start=math.pi * (1 + i / 2),
                          sweep=math.pi / 2)
        else:
            out.append((sx * w / 2, sy * h / 2))
    return out


def _walk(pts):
    """The points of a (pts ...) node, with those along its arcs."""
    out = []
    for c in pts[1:]:
        out += [(_number(c[1]), _number(c[2]))] if c[0] == "xy" else \
            curves.arc(*(_xy(c, k) for k in ("start", "mid", "end")))
    return out


def _corners(node):
    """The four corners of the box of a text."""
    if find(node, "pts") is not None:                  # it is turned
        return _walk(find(node, "pts"))
    (x0, y0), (x1, y1) = _xy(node, "start"), _xy(node, "end")
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _ellipse(node):
    start, end = (math.radians(_f(node, k, 1, d)) for k, d in (("start_angle", 0), ("end_angle", 360)))
    if node[0].endswith("_arc"):
        sweep = (end - start) % (2 * math.pi) or 2 * math.pi
    else:
        start, sweep = 0.0, 2 * math.pi
    return curves.circle(_xy(node, "center"), _f(node, "major_radius"), _f(node, "minor_radius"),
                  math.radians(_f(node, "rotation_angle")), start, sweep)


def _rect(node):
    (x0, y0), (x1, y1) = _xy(node, "start"), _xy(node, "end")
    w, h = abs(x1 - x0), abs(y1 - y0)
    return [((x0 + x1) / 2 + x, (y0 + y1) / 2 + y) for x, y in _box(w, h, min(_f(node, "radius"), w / 2, h / 2))]


LINES = {                                              # kind -> (is it closed, how to get its points)
    "line": (False, lambda n: [_xy(n, "start"), _xy(n, "end")]),
    "arc": (False, lambda n: curves.arc(_xy(n, "start"), _xy(n, "mid"), _xy(n, "end"))),
    "curve": (False, lambda n: curves.bezier(_walk(find(n, "pts")))),
    "ellipse_arc": (False, _ellipse),
    "ellipse": (True, _ellipse),
    "circle": (True, lambda n: curves.circle(_xy(n, "center"), math.dist(_xy(n, "center"), _xy(n, "end")))),
    "rect": (True, _rect),
    "poly": (True, lambda n: _walk(find(n, "pts"))),
}


def _line(node):
    """(is it closed, its points) of a drawn line or shape (gr_line, fp_rect, ...), in the frame it was drawn in."""
    closed, points = LINES[node[0][3:]]
    return closed, points(node)


def _copper(node, place):
    """A drawn line or shape as the shapes of its copper: what is filled, and its line with round ends."""
    closed, points = _line(node)
    filled, width = closed and _filled(node), _width(node, place)
    if filled and node[0].endswith("circle") and place.sx == place.sy:
        (x, y), end = place.point(*_xy(node, "center")), place.point(*_xy(node, "end"))
        return [("circle", x, y, math.dist((x, y), end) + width / 2)]
    points = [place.point(*p) for p in points]
    return ([("poly", points)] if filled else []) + (
        _stroked(points + points[:1] if closed else points, width) if width else [])


def _stroked(points, width):
    """The copper of a line."""
    return [("oval", *p, *q, width) for p, q in zip(points, points[1:])]


def _painted(layer, shape, uuid):
    """A shape of a pad on a layer that is none of copper, such as the silkscreen."""
    if shape[0] == "oval":
        return Drawing(layer, [shape[1:3], shape[3:5]], width=shape[5], uuid=uuid)
    return Drawing(layer, shape[1] if shape[0] == "poly" else curves.circle(shape[1:3], shape[3]), True, True, uuid=uuid)


def _ends(shape):
    """[(x, y, radius)]: the corners or the ends of a shape."""
    if shape[0] == "poly":
        return [(x, y, 0.0) for x, y in shape[1]]
    if shape[0] == "circle":
        return [shape[1:]]
    x1, y1, x2, y2, width = shape[1:]
    return [(x1, y1, width / 2), (x2, y2, width / 2)]


def _width(node, place):
    """The width of a drawn line on the board. 0 for a shape that is filled and has no line round it."""
    width = _stroke(node) or (0.0 if LINES[node[0][3:]][0] and _filled(node) else THIN)
    return width * (place.sx + place.sy) / 2


def _measure(node):
    """The lines of a dimension."""
    kind, style, points = val(node, "type"), find(node, "style"), _walk(find(node, "pts"))
    (ax, ay), (bx, by) = a, b = points[0], points[-1]
    arrow, offset, over = (_f(style, k) for k in ("arrow_length", "extension_offset", "extension_height"))
    dx, dy = bx - ax, by - ay
    if kind == "center":
        return [[(ax - dx, ay - dy), b], [(ax - dy, ay + dx), (ax + dy, ay - dx)]]
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length

    def head(tip, vx, vy):
        """The two strokes of an arrow head that opens towards (vx, vy)."""
        return [[tip, (tip[0] + p, tip[1] + q)] for p, q in (_rot(arrow * vx, arrow * vy, t) for t in (27.5, -27.5))]

    if kind == "leader":
        start = ax + ux * offset, ay + uy * offset
        return [[start, b], *head(start, ux, uy), *_to_text(b, find(node, "gr_text"), 2, val(style, "text_frame"))]
    if kind == "radial":
        knee = (bx + ux * _f(node, "leader_length"), by + uy * _f(node, "leader_length"))
        return [[(ax - arrow, ay), (ax + arrow, ay)], [(ax, ay - arrow), (ax, ay + arrow)], [b, knee],
                *head(b, ux, uy), *_to_text(knee, find(node, "gr_text"), 1)]
    height = _f(node, "height")
    if kind == "orthogonal":                           # it measures only along x or only along y
        across = int(_f(node, "orientation")) == 0
        ux, uy = (math.copysign(1, dx), 0.0) if across else (0.0, math.copysign(1, dy))
        p = (0.0, height) if across else (height, 0.0)
        ends = (ax + p[0], ay + p[1]), (bx, ay + p[1]) if across else (ax + p[0], by)
    else:
        p = (-uy * height, ux * height)
        ends = (ax + p[0], ay + p[1]), (bx + p[0], by + p[1])
    lines = [list(ends)]
    for (x, y), (ex, ey) in zip((a, b), ends):         # from what is measured to a little beyond the line between them
        far = math.dist((x, y), (ex, ey)) or 1.0
        vx, vy = (ex - x) / far, (ey - y) / far
        lines.append([(x + vx * offset, y + vy * offset), (ex + vx * over, ey + vy * over)])
    if val(style, "arrow_direction") == "inward":      # the arrows stand outside, each with a tail
        ux, uy = -ux, -uy
        lines += [[(x, y), (x + s * 2 * arrow * ux, y + s * 2 * arrow * uy)] for (x, y), s in zip(ends, (1, -1))]
    return lines + head(ends[0], ux, uy) + head(ends[1], -ux, -uy)


def _to_text(p, node, room, frame=None):
    """The line from p to where the text of a dimension begins, and the frame round it: "1" is a box, "2" a circle.
    room: how many times the width of its lines KiCad leaves free above and below it. How wide it is, is estimated."""
    if node is None or not node[1]:
        return []
    at, effects, lines = find(node, "at"), find(node, "effects") or [], node[1].split("\n")
    font, justify = find(effects, "font") or [], find(effects, "justify") or ()
    high, wide = _f(font, "size", 1) or 1.27, _f(font, "size", 2) or 1.27
    pen = _f(font, "thickness", 1, wide / 8)
    w = wide * (LETTER * max(map(len, lines)) + 0.8) + 3 * pen
    h = 1.17 * (high + 3 * pen) + 1.61 * high * (len(lines) - 1) + 2 * room * pen
    way = ("left" in justify) - ("right" in justify)   # to which side of its place the text goes on, 0: both
    aside = (w - wide) / 2 * (-way if "mirror" in justify else way)
    text = physics._Place(_number(at[1]), _number(at[2]), _number(at[3]) if len(at) > 3 else 0.0)
    text = physics._Place(*text.point(aside, 0), text.angle)       # its middle
    dx, dy = _rot(p[0] - text.x, p[1] - text.y, -text.angle)       # p as the text sees it
    r = (w - pen) / 2
    far = math.hypot(dx, dy) / r if frame == "2" else max(abs(dx) / (w / 2), abs(dy) / (h / 2))
    ring = [text.point(*q) for q in {"1": _box(w, h), "2": curves.circle((0, 0), r)}.get(frame, ())]
    out = [[p, text.point(dx / far, dy / far)]] if far > 1 else []
    return out + ([ring + ring[:1]] if ring else [])


# ---------------------------------------------------------------- outlines
def _join(edges):
    """(closed loops, loose ends) of lines and shapes, [(is it closed, its points)]. A dot, or a line drawn there and
    back again, is no loop: its ends are loose."""
    there, loops, loose = {}, [], []                   # there: place -> {line: (the place it leads to, its points)}

    def found(loop):
        if _area(loop) > DOT:
            loops.append(loop)
        else:
            loose.extend((loop[0], loop[len(loop) // 2]))

    for i, (closed, line) in enumerate(edges):
        a, b = line[0], line[-1]
        if closed or a == b:
            found(line)
        else:
            there.setdefault(a, {})[i] = b, line
            there.setdefault(b, {})[i] = a, line[::-1]
    _bridge(there)
    for start in sorted(there, key=lambda p: len(there[p]) % 2 == 0):      # first where a line ends alone
        while there[start]:
            at, path, way = start, {start: 0}, []      # path: place -> how many lines lead to it
            while there[at]:
                i, (at, line) = there[at].popitem()
                there[at].pop(i, None)
                way.append(line)
                if at in path:                         # round: what lies behind this place is a loop
                    n = path[at]
                    found([p for x in way[n:] for p in x[:-1]])
                    way, path = way[:n], {p: k for p, k in path.items() if k <= n}
                path[at] = len(way)
            if way:
                loose += [start, at]
    return loops, loose


def _bridge(there):
    """Moves each end of a line that meets no other to the nearest one, if that is not further away than JOIN."""
    grid = {}
    for x, y in there:
        grid.setdefault((math.floor(x / JOIN), math.floor(y / JOIN)), []).append((x, y))
    for p in [p for p, lines in there.items() if len(lines) == 1]:
        (i, (far, line)), *more = there[p].items()
        x, y = math.floor(p[0] / JOIN), math.floor(p[1] / JOIN)
        near = [q for a in (x - 1, x, x + 1) for b in (y - 1, y, y + 1) for q in grid.get((a, b), ())
                if q != p and there[q] and math.dist(p, q) <= JOIN]    # it can be the other end of the same line
        if near and not more:
            q = min(near, key=lambda q: math.dist(p, q))
            there[p] = {}
            there[far][i], there[q][i] = (q, line[::-1]), (far, line)


def _area(loop):
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(loop, loop[1:] + loop[:1]))) / 2


def _nest(loops):
    """[(loop, how many others are around it, does it cross one)], the largest first. One drawn twice is given once."""
    out = []                                           # each of them also with its box and its area
    for area, loop in sorted(((_area(x), x) for x in loops), reverse=True):
        x0, y0, x1, y1 = box = *map(min, zip(*loop)), *map(max, zip(*loop))
        near = [(_inside(loop, box, line), more) for line, _, _, (left, top, right, bottom), more in out
                if left < x1 and x0 < right and top < y1 and y0 < bottom]
        ring = 2 * JOIN * (x1 - x0 + y1 - y0)          # the area between two loops that are nowhere further apart
        parts = [part for part, _ in near]
        if not any(part > 0.5 and more - area <= ring for part, more in near):
            out.append((loop, sum(x > 0.5 for x in parts), any(0 < x < 1 for x in parts), box, area))
    return [x[:3] for x in out]


def _inside(loop, box, other):
    """How much of a loop is inside another one, from 0 to 1. Some of its points tell it, moved by JOIN towards its
    middle, because the two may touch."""
    some, (x0, y0, x1, y1) = loop[::math.ceil(len(loop) / 8)], box

    def moved(v, middle):
        return v + max(-JOIN, min(JOIN, middle - v))

    return sum(in_polygon(other, moved(x, (x0 + x1) / 2), moved(y, (y0 + y1) / 2)) for x, y in some) / len(some)


def _around(points, place):
    """The box round some points, [(x, y, how far it goes beyond that place)], turned as the part in this place is."""
    if not points:
        return []
    own = [(*_rot(x - place.x, y - place.y, -place.angle), r) for x, y, r in points]
    x0, y0 = min(x - r for x, _, r in own), min(y - r for _, y, r in own)
    x1, y1 = max(x + r for x, _, r in own), max(y + r for _, y, r in own)
    turned = physics._Place(place.x, place.y, place.angle)
    return [turned.point(*p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def _body(fp, place):
    """The outline of a part: its courtyard, else a box round its fabrication drawing, else one round all it has. What
    is much smaller than the place of its pads is none of these, but a mark that another program has put there."""
    side = "F." if fp.side == "front" else "B."
    points = [p for pad in fp.pads for s in pad.copper for p in _ends(s)]
    points += [(p.hole[0], p.hole[1], max(p.hole[2:4]) / 2) for p in fp.pads if p.hole]
    pads = _area(_around(points, place))
    for layer in ("CrtYd", "Fab"):
        drawn = [d for d in fp.drawings if d.layer == side + layer]
        box = _around([(*p, 0.0) for d in drawn for p in d.points], place)
        if _area(box) > pads / 10:
            loops = _nest(_join([(d.closed, d.points) for d in drawn])[0]) if layer == "CrtYd" else []
            outer = [loop for loop, around, _ in loops if not around]
            return outer[0] if len(outer) == 1 else box
    return _around(points + [(*p, 0.0) for d in fp.drawings for p in d.points], place)
