"""Which net everything on the sheets is on.

    netlist = nets.read_netlist(text)                   # `kicad-cli sch export netlist --format kicadxml`
    classes = nets.connect(schematic, netlist, board)   # {net: class}; puts nets on pins, wires, labels and sheet pins

A sheet file does not say on which net a wire is. So what KiCad joins is joined here, and each group gets the name of
the net that its pins have in KiCad's netlist. Without a netlist the group gets the name that KiCad's own rules make,
from its labels and power symbols, else from one of its pins.

What joins, in KiCad 9, 10 and 11 (all of it found by trying them):
- On a sheet: wires where their ends meet (schematic.read() has cut them at the junctions), pins at the ends of wires or
  on each other, labels and the pins of sheet boxes anywhere on a wire, or 0.0001 mm beside it. A pin of the type
  no_connect joins nothing, and a bus entry only what is at its end on the wire.
- On the middle of a wire: KiCad 11 also joins a pin or the end of another wire. KiCad 9 and 10 do not, and do not join
  a label either that is on such a pin, KiCad 9 not even two labels in one place, unless two wires are there. Whose
  rules hold is known from the netlist or, without one, from the newest of the sheet files.
- In a part: the pins that its symbol calls jumpers (KiCad 10 and 11).
- By name on a sheet: labels of all kinds, the values of power symbols, the names of hidden power pins.
- By name on all sheets: global labels, power symbols and hidden power pins. Where a net goes through the pins of boxes
  and has other global names above than below, KiCad 9 and 10 take only those of the highest sheet.
- A pin of a sheet's box and the hierarchical label of that name on the sheet below. On its own sheet KiCad 9 and 10
  join the pin with the labels of its name, but only if these do not name their net, because a global label does, and
  if no label of a bus has the name.
- A bus is a bundle of nets and is on no net itself; the `net` of its wires is the text of its label, and `nets` are those
  in it. A label on a bus names its nets on that sheet as if each had a label; without a label the pins of sheet boxes
  on it do, but these join only the labels of single nets, never another bus. Two names of one bus belong together net
  by net: D[0..3] and E[4..7] by their position, A{P N} and B{P N} by the names inside.

Names are written as KiCad writes them on the board: "/A{slash}B", where its netlist has "/A/B". A wrong net is worse
than none: where two nets of the netlist meet in a group, the pins keep theirs, wires between them get none, and a note
says so. Once the nets are known, values and fields that ask for one are filled in: "${NET_NAME(1)}" of a test point.
"""
import fnmatch
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import chain
from typing import NamedTuple
from xml.etree import ElementTree

from . import parts
from .errors import ReviewError
from .project import read_file
from .schematic import DAMAGED, ELEVEN, TEN, Entry, natural, touches, unit_letter
from .text import for_xml, readable, unconnected, unescape

# what names a net: the highest wins, then the one nearest to the root, then the alphabet. From HIERARCHICAL up it is a
# label, from GLOBAL_PIN up it holds on all sheets. The two of a bus are for KiCad 11, see _Connection._first
PIN, SHEET_PIN, HIERARCHICAL, LOCAL, LOCAL_POWER, LOCAL_BUS, GLOBAL_BUS, GLOBAL_PIN, GLOBAL = range(1, 10)
RANK = {"local": LOCAL, "global": GLOBAL, "sheet": HIERARCHICAL}
MADE = ("Net-(", "unconnected-(")                       # how names begin that are made from a pin
WHOLE = 10000                                           # KiCad's own unit on a sheet is 1/10000 mm
# what a net class can set: where a net's own classes leave one of them open, KiCad adds "Default" to their names
VALUES = ("clearance", "track_width", "via_diameter", "via_drill", "microvia_diameter", "microvia_drill",
          "diff_pair_width", "diff_pair_gap", "wire_width", "bus_width")


@dataclass
class Netlist:
    """What KiCad's netlist says. It writes names of nets without "{slash}"."""
    version: str = ""                                   # of KiCad: "10.0.9"
    nets: dict = field(default_factory=dict)            # {name: class}
    pins: dict = field(default_factory=dict)            # {(reference, pin number): [(net, name, type), ...]}
    refs: dict = field(default_factory=dict)            # {("/" or "/<sheet id>/", id of the symbol): reference}
    parts: dict = field(default_factory=dict)           # {reference: (value, footprint)}


def read_netlist(text):
    """The Netlist in KiCad's XML."""
    try:
        root = ElementTree.fromstring(for_xml(text))
    except ElementTree.ParseError as e:
        raise ReviewError(f"KiCad's netlist cannot be read: {e}")
    if root.tag != "export":
        raise ReviewError("KiCad's netlist cannot be read: it is not in the format kicadxml")
    out = Netlist(re.sub(r"^\D*", "", root.findtext("design/tool") or ""))
    for part in root.iterfind("components/comp"):
        ref, sheet = part.get("ref", ""), part.find("sheetpath")
        out.parts[ref] = part.findtext("value") or "", part.findtext("footprint") or ""
        for uuid in (part.findtext("tstamps") or "").split():
            out.refs[sheet.get("tstamps") if sheet is not None else "/", uuid] = ref
    for net in root.iterfind("nets/net"):
        name = net.get("name", "")
        out.nets[name] = net.get("class", "")
        for node in net.iterfind("node"):
            out.pins.setdefault((node.get("ref"), node.get("pin")), []).append(
                (name, node.get("pinfunction") or "", node.get("pintype") or ""))
    return out


def members(text):
    """[(key, name)] of the nets in a bus: D[0..2] holds D0, D1 and D2, USB{DP DM} holds USB.DP and USB.DM. The keys say
    which nets of two names of a bus belong together. [] if the text is no name of a bus."""
    if text[-1:] not in ("]", "}"):
        return []
    text = unescape(text)
    vector = re.fullmatch(r"([^ ]*)\[(\d{1,5})\.\.(\d{1,5})\]", text)
    if vector:
        first, last = sorted((int(vector[2]), int(vector[3])))
        return [(i, f"{vector[1]}{n}") for i, n in enumerate(range(first, last + 1))]
    group = re.fullmatch(r"((?:[~^_]\{[^{}]*\}|[^ {}])*)(?<![~^_])\{((?:[~^_]\{[^{}]*\}|[^{}])*)\}", text)
    if not group:
        return []
    names = [n for word in re.split("[ ,]+", group[2]) if word for n in [n for _, n in members(word)] or [word]]
    return [(name, f"{group[1]}.{name}" if group[1] else name) for name in names]


def connect(schematic, netlist=None, board=None):
    """Put its net on every pin, wire, label and sheet pin of a schematic. {name of a net: its class}"""
    if netlist:                                         # a reference is what KiCad says it is
        for sheet in schematic.sheets:
            ids = "/" + "".join(i + "/" for i in sheet.ids.split("/")[2:])
            for s in sheet.symbols:
                s.ref = netlist.refs.get((ids, s.uuid), s.ref)
    one = _Connection(schematic, netlist, board)
    one.join()
    one.name()
    classes = one.classes()
    for sheet in schematic.sheets:
        for s in sheet.symbols:
            if "${" in s.value or any("${" in text for text in s.fields.values()):
                _fill(sheet, s, classes)
    return classes


def _fill(sheet, s, classes):
    """Fill in the text variables that ask for a net. A test point often has the value "${NET_NAME(1)}"."""
    pins = {getattr(p, "drawn", "") or p.number: p for p in s.pins}         # named by what the symbol says: "[4,5]"

    def about(match):
        p = pins.get(match[2])
        if not p:
            return match[0]
        name = unescape(p.net)
        short = "NC" if unconnected(p.net) else unescape(p.net.rsplit("/", 1)[-1])
        return {"NET_NAME": name, "SHORT_NET_NAME": short, "NET_CLASS": classes.get(p.net, ""), "PIN_NAME": p.name}[
            match[1]]

    def fill(text):
        return re.sub(r"\$\{((?:SHORT_)?NET_NAME|NET_CLASS|PIN_NAME)\(([^(){}]+)\)\}", about, text)

    s.value, s.fields = fill(s.value), {name: fill(text) for name, text in s.fields.items()}
    for t in sheet.texts:
        if t.uuid == s.uuid:
            t.text = readable(fill(t.text))


# ---------------------------------------------------------------- places, groups and lines
def _at(x, y):
    """A place in KiCad's own whole units, so that places can be compared."""
    return round(x * WHOLE), round(y * WHOLE)


def _called(pin):
    """(number, name) of a pin in the names that KiCad makes: see schematic.Pin."""
    return getattr(pin, "called", None) or (pin.number, pin.name)


def _escape(name):
    return unescape(name).replace("/", "{slash}")


class _Name(NamedTuple):
    """A name that something on a sheet can give its net. See _Connection._first."""
    rank: int                                           # as above, but less than 0
    depth: int                                          # of the sheet, 0 for a global label or power symbol
    plain: bool                                         # it does not come from a bus
    local: bool                                         # it holds only on its sheet
    text: str
    sheet: int
    kind: int                                           # the rank of its label or box pin itself, less than 0
    bus: tuple | None                                   # the group of its bus

    @property
    def short(self):
        """(its sheet, the name without the way to the sheet)"""
        return self.sheet, unescape(self.text.rsplit("/", 1)[-1])


class _Groups:
    """Things that are joined. A thing is anything that can be the key of a dict."""

    def __init__(self):
        self.up = {}

    def of(self, thing):
        """The thing that stands for its whole group."""
        up = self.up
        up.setdefault(thing, thing)
        while up[thing] != thing:
            up[thing] = thing = up[up[thing]]
        return thing

    def join(self, a, b):
        self.up[self.of(a)] = self.of(b)


class _Lines:
    """Lines from one place to another, each with something that stands for it, to find those that a place lies on."""

    def __init__(self, lines):
        self.rows, self.columns, self.others = defaultdict(list), defaultdict(list), []
        for a, b, what in lines:
            (x1, y1), (x2, y2) = _at(*a), _at(*b)
            some = self.rows[y1] if y1 == y2 else self.columns[x1] if x1 == x2 else self.others
            some.append((x1, y1, x2, y2, what))

    def at(self, x, y):
        """[what stands for a line] for every line that a place is on, or one of KiCad's units beside."""
        near = [line for d in (-1, 0, 1) for line in (*self.rows.get(y + d, ()), *self.columns.get(x + d, ()))]
        return [what for x1, y1, x2, y2, what in near + self.others
                if min(x1, x2) - 1 <= x <= max(x1, x2) + 1 and min(y1, y2) - 1 <= y <= max(y1, y2) + 1
                and abs((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)) <= 1.99 * math.hypot(x2 - x1, y2 - y1)]


# ---------------------------------------------------------------- the nets of one schematic
class _Connection:
    """What touches is a group; groups that are joined by names, boxes and buses are a net. The things in them are
    places (sheet, x, y), places on a bus (sheet, x, y, "bus"), names on a sheet ("name", sheet, name), names on all
    sheets ("all", name), nets in a bus ("in", bus, key), pins that are joined in their part ("jumper", sheet, symbol,
    jumper), and what is joined to nothing: the end of a bus entry on its bus (sheet, wire, end, "entry") and a pin of
    the type no_connect (sheet, symbol, pin number, "alone")."""

    def __init__(self, schematic, netlist, board):
        self.schematic, self.sheets, self.netlist, self.board = schematic, schematic.sheets, netlist, board
        self.project = _project(schematic.path)
        version, newest = re.match(r"\d+", netlist.version if netlist else ""), getattr(schematic, "format", 0)
        self.major = int(version[0]) if version else 9 + (newest > TEN) + (newest > ELEVEN)
        self.groups, self.nets = _Groups(), _Groups()
        self.wires = []                                 # [(wire, its two places)]
        self.labels = [[] for _ in self.sheets]         # for each: [(label or pin of a box, that box or None, place)]
        self.pins = defaultdict(list)                   # {group: [(sheet, symbol, pin)]}
        self.crosses = set()                            # the places with a no-connect cross
        self.names = defaultdict(list)                  # {thing: [_Name]} that it can give its net
        self.taken = {}                                 # {name that a net has: the last number added to it}
        self.called = set()                             # {(sheet, name)} of all labels but those of buses
        self.silent = []                                # [(thing, a global name that does not count for its net)]
        self.doors = set()                              # {(sheet, name)} of the hierarchical labels
        self.buses = {}                                 # {group of a bus: its name}
        self.chains = _Groups()                         # buses that go on through the pins of boxes
        self.prefix = [self._prefix(i) for i in range(len(self.sheets))]
        self.on_board = defaultdict(list)               # {name as the netlist writes it: [names as the board does]}
        for net in dict.fromkeys(pad.net for fp in (board.footprints if board else ()) for pad in fp.pads):
            self.on_board[unescape(net)].append(net)

    def _prefix(self, i):
        """What the names of the nets of a sheet begin with: "/CH1/"."""
        sheet = self.sheets[i]
        return sheet.path if sheet.up < 0 else f"{self._prefix(sheet.up)}{_escape(sheet.name)}/"

    # ------------------------------------------------------------ what joins
    def join(self):
        for i, sheet in enumerate(self.sheets):
            self._touching(i, sheet)
            self._labels(i)
            self._symbols(i, sheet)
        for i in range(len(self.sheets)):
            self._boxes(i)
            self._bundles(i)
        self._lone_boxes()
        self._on_all_sheets()

    def _touching(self, i, sheet):
        buses = _Lines(((w.x1, w.y1), (w.x2, w.y2), (i, *_at(w.x1, w.y1), "bus")) for w in sheet.wires if w.bus)
        wires = [(w, self._ends(i, n, w, buses)) for n, w in enumerate(sheet.wires)]
        lines = _Lines(((w.x1, w.y1), (w.x2, w.y2), a) for w, (a, _) in wires if not (w.bus or isinstance(w, Entry)))

        def inside(place):
            """The wires that a place is on, if being on the middle of one joins: only in KiCad 11."""
            return lines.at(*place[1:]) if self.major > 10 and len(place) == 3 else ()

        self.wires += wires
        for w, (a, b) in wires:
            self.groups.join(a, b)
            for place in () if w.bus else (a, b):
                self._join_on(place, inside(place))
        # the place of a cross is the middle of its two lines
        crosses = {(i, *_at((x1 + x2) / 2, (y1 + y2) / 2))
                   for (x1, y1), (x2, y2) in (d.points for d in sheet.drawings if d.layer == "noconnect")}
        self.crosses |= crosses
        pins = dict.fromkeys(self._pin_place(i, s, p) for s in sheet.symbols for p in s.pins)
        for place in [*crosses, *pins]:
            self._join_on(place, inside(place))
            if (*place, "bus") in self.groups.up:       # a pin at the end of a bus is on it as on a wire
                self.groups.join(place, (*place, "bus"))
        labels = [*((label, None) for label in sheet.labels), *((pin, box) for box in sheet.boxes for pin in box.pins)]
        count = Counter(_at(label.x, label.y) for label, _ in labels)
        for label, box in labels:
            at = _at(label.x, label.y)
            place, on_wires, on_buses = (i, *at), lines.at(*at), buses.at(*at)
            # the name of a bus that is on a wire or on a pin is the name of one net
            if on_buses if label.kind == "class" else members(label.text) and (
                    on_buses or not on_wires and place not in pins):
                place, on_wires = (*place, "bus"), on_buses
            # in one place with something else it is not joined with a wire that runs through, unless there are two
            elif self.major < 11 and (place in pins or place in crosses or self.major < 10 and count[at] > 1) \
                    and (box or len(on_wires) == 1):
                on_wires = ()
            self.labels[i].append((label, box, place))
            self._join_on(place, on_wires)

    def _pin_place(self, i, s, p):
        return (i, s.uuid, p.number, "alone") if p.type == "no_connect" else (i, *_at(p.x, p.y))

    def _ends(self, i, n, w, buses):
        """The two places of a wire. Where a bus entry meets its bus it joins nothing, not even another entry."""
        ends = [(i, *_at(w.x1, w.y1)), (i, *_at(w.x2, w.y2))]
        if w.bus:
            return [(*end, "bus") for end in ends]
        if isinstance(w, Entry):
            return [(i, n, k, "entry") if buses.at(*end[1:]) else end for k, end in enumerate(ends)]
        return ends

    def _join_on(self, place, lines):
        """Join a place with the lines that it is on. Without one it is a group of its own."""
        self.groups.of(place)
        for end in lines:
            self.groups.join(place, end)

    def _name(self, thing, i, name, rank):
        """A thing on a sheet can give its net a name. In KiCad 11 the label of a bus wins over all local labels."""
        kind, local, bus = -rank, rank < GLOBAL_PIN, thing[1] if thing[0] == "in" else None
        if bus and rank > SHEET_PIN:
            rank = LOCAL if self.major < 11 else LOCAL_BUS if local else GLOBAL_BUS
        text = (self.prefix[i] if local else "") + _escape(name)
        depth = self.prefix[i].count("/") if local or bus else 0
        self.names[thing].append(_Name(-rank, depth, not bus, local, text, i, kind, bus))

    def _call(self, thing, i, name, rank):
        """A label or a power symbol on a sheet: it gives its name, and joins everything else that has it."""
        name = unescape(name)
        self.nets.join(thing, ("name", i, name))
        if thing[0] != "in":
            self.called.add((i, name))
        self._name(thing, i, name, rank)

    def _labels(self, i):
        for label, _, place in self.labels[i]:
            if label.kind == "sheet":
                self.doors.add((i, unescape(label.text)))
            if label.kind in RANK and place[-1] != "bus":
                self._call(self.groups.of(place), i, label.text, RANK[label.kind])

    def _symbols(self, i, sheet):
        for s in sheet.symbols:
            for p in s.pins:
                group = self.groups.of(self._pin_place(i, s, p))
                self.pins[group].append((i, s, p))
                if getattr(p, "jumper", ""):
                    self.nets.join(group, ("jumper", i, s.uuid, p.jumper))
                if p.type == "power_in" and s.power:
                    self._call(group, i, s.value, LOCAL_POWER if s.power == "local" else GLOBAL_PIN)
                elif p.type == "power_in" and p.hidden and p.name:
                    self._call(group, i, p.name, GLOBAL_PIN)

    def _boxes(self, i):
        """Join the pins of the boxes on a sheet with the labels on the sheets below."""
        for pin, box, place in self.labels[i]:
            if box and place[-1] != "bus":
                group, name = self.groups.of(place), unescape(pin.text)
                if (box.sheet, name) in self.doors:
                    self.nets.join(group, ("name", box.sheet, name))
                self._name(group, i, name, SHEET_PIN)

    def _lone_boxes(self):
        """KiCad 9 and 10 join a pin of a box with the labels of its name on its sheet, but only if these do not name
        their net and no label of a bus holds the name."""
        if self.major > 10:
            return
        bundled = {one.short for some in self.names.values() for one in some if one.bus and one.rank < -SHEET_PIN}
        best, free = {thing: min(some) for thing, some in self.names.items() if thing[0] != "in"}, self.called - bundled
        count = Counter((one.local, one.short) for one in best.values())
        for thing, one in best.items():
            if one.rank < -SHEET_PIN:
                self.taken[one.text] = 0
            elif count[True, one.short] == 1 and not count[False, one.short] and one.short in free:
                self.nets.join(thing, ("name", *one.short))

    def _bundles(self, i):
        """Join the nets in the buses of a sheet with what has their names, here and on the sheets below."""
        names = defaultdict(list)                       # {bus: [(what decides, text, box or None)]}
        for label, box, place in self.labels[i]:
            if place[-1] == "bus" and label.kind != "class":
                names[self.groups.of(place)].append((-RANK.get(label.kind, SHEET_PIN), label.text, box))
        for bus, some in names.items():
            some.sort(key=lambda x: x[:2])
            self.buses[bus] = some[0][1]
            self._name(bus, i, some[0][1], -some[0][0])
        count = Counter(text for (_, text, _), *_ in names.values())
        loud = {text for (rank, text, _), *_ in names.values() if rank == -GLOBAL}
        for bus, some in names.items():
            for n, (rank, text, box) in enumerate(some):
                self.chains.join(bus, (box.sheet if box else i, unescape(text)))
                for key, name in members(text):
                    net = "in", bus, key
                    if box is None:
                        self._call(net, i, name, -rank)
                        continue
                    self._name(net, i, name, SHEET_PIN)
                    # a bus without a label joins the labels of its nets. KiCad 9 and 10 do so only if no other bus here
                    # has its name, but for D[0..3] KiCad 10 does not mind one that has no global label
                    if n == 0 and (i, name) in self.called and (count[text] == 1 or self.major > 10 or (
                            self.major == 10 and text[-1] == "]" and text not in loud)):
                        self.nets.join(net, ("name", i, name))
                    if (box.sheet, unescape(text)) in self.doors:
                        self.nets.join(net, ("name", box.sheet, name))

    def _on_all_sheets(self):
        """Join what has the same global name. KiCad 9 and 10 take only the global names on the sheet whose name the net
        gets, the highest where it goes through the pins of boxes: what has one of the others elsewhere stays apart."""
        given = defaultdict(list)                       # {net: [(_Name, thing)]}
        for thing, some in self.names.items():
            given[self.nets.of(thing)] += [(one, thing) for one in some]
        for some in given.values():
            first = min((one for one, _ in some), key=lambda one: (
                self.prefix[one.sheet].count("/") if one.rank <= -GLOBAL_PIN else math.inf, one))
            kept = {one.text for one, _ in some if not one.local
                    and (self.major > 10 or (one.sheet, one.plain) == (first.sheet, first.plain))}
            for one, thing in some:
                if one.text in kept:
                    self.nets.join(thing, ("all", one.text))
                elif not one.local:
                    self.silent.append((thing, one.text))

    # ------------------------------------------------------------ what the nets are called
    def name(self):
        """Find the name of every net and write it on everything that is on it."""
        nets = defaultdict(dict)                        # {net: {group: None}}
        for place in list(self.groups.up):
            if place[-1] != "bus":
                group = self.groups.of(place)
                nets[self.nets.of(group)][group] = None
        made = self._made(nets)
        self.net_of, torn = (self._ask_netlist if self.netlist else self._ask_board)(nets, made)
        self.name_of = {self.nets.of(group): name for group, name in self.net_of.items()}           # {net: its name}
        ends = defaultdict(set)                         # {place: the nets of its pins}
        for group, some in self.pins.items():
            for i, s, p in some:
                p.net, own = self.net_of[group], self._known(s, p)
                if len(own) == 1 and unescape(p.net) not in own:
                    p.net = self._spelled(*own)
                ends[self._pin_place(i, s, p)].add(p.net)
        lost = Counter()
        for w, (a, b) in self.wires:
            group = self.groups.of(a)
            w.net = self.buses.get(group, "") if w.bus else self.net_of[group]
            w.nets = self._nets_at(a) if w.bus else None
            if group in torn:                           # what a pin touches is on the net of the pin
                near = ends.get(a, set()) | ends.get(b, set())
                w.net = near.pop() if len(near) == 1 else ""
                lost[torn[group], self.sheets[a[0]].path] += not w.net
        for label, _, place in chain(*self.labels):
            label.net = "" if place[-1] == "bus" else self.net_of[self.groups.of(place)]
            label.nets = self._nets_at(place, "" if label.kind == "class" else label.text) if place[-1] == "bus" else None
        for i, sheet in enumerate(self.sheets):
            self._areas(i, sheet)
        self.schematic.notes += [
            f"{path}: {n} {'wire is' if n == 1 else 'wires are'} shown without a net, because nets meet there that are "
            f"different ones in KiCad's netlist: {', '.join(names)}" for (names, path), n in lost.items() if n]

    def _nets_at(self, place, text=""):
        """The names of the nets at a place. On a bus: of those in it, or of those that one of its names stands for."""
        group = self.groups.of(place)
        names = [self.net_of[group]] if place[-1] != "bus" else [
            self.name_of.get(self.nets.of(("in", group, key)), "") for key, _ in members(text or self.buses.get(group, ""))]
        return [name for name in dict.fromkeys(names) if name]

    def _areas(self, i, sheet):
        """A net class flag on the border of a rule area holds for all nets that have a piece in the area."""
        for area in (d.points for d in sheet.drawings if d.layer == "rule area"):
            border = _Lines((a, b, True) for a, b in zip(area, area[1:] + area[:1]))
            flags = [x for x in sheet.labels if x.kind == "class" and border.at(*_at(x.x, x.y))]
            nets = {net for place in self._places_in(i, area) for net in self._nets_at(place)} if flags else ()
            for flag in flags:
                flag.nets = sorted({*(flag.nets or ()), *nets}, key=natural)

    def _made(self, nets):
        """{net: the name that KiCad's own rules give it, "" if they give none}"""
        names, silent = defaultdict(list), {(self.nets.of(net), name) for net, name in self.silent}
        for thing, some in self.names.items():
            net = self.nets.of(thing)
            names[net] += [one for one in some if not one.plain or (net, one.text) not in silent]
        called = {net: self._first(some) for net, some in names.items() if some}
        for net, one in called.items():
            if (one.rank < -SHEET_PIN if net in nets else self.major > 10):     # nets that only a bus has: KiCad 11
                self.taken[one.text] = 0
        crossed, out = {self.groups.of(place) for place in self.crosses}, {}
        for net, groups in nets.items():
            one = called.get(net) or _Name(-PIN, 0, True, True, self._pins_name(groups, crossed), 0, -PIN, None)
            out[net] = self._counted(one.text) if one.text and one.rank >= -SHEET_PIN else one.text
        return out

    def _first(self, names):
        """The name that KiCad takes of those that a net can have: the least. But a bus gives it only one, also where it
        goes on through the pins of boxes, and there the kind of label decides before the depth of the sheet. In KiCad 9
        and 10 it counts as much as the best local label on the sheets where the bus meets a label of the net."""
        out, chains = [one for one in names if one.plain], defaultdict(list)
        for one in sorted((one for one in names if one.bus), key=lambda one: (one.kind, one)):
            chains[self.chains.of(one.bus)].append(one)
        for first, *rest in chains.values():
            if self.major < 11:
                sheets = {one.sheet for one in (first, *rest) if one.short in self.called}
                met = min((one for one in names if one.plain and one.local and one.sheet in sheets), default=first)
                first = first._replace(rank=met.rank, depth=met.depth)
            out.append(first)
        return min(out)

    def _counted(self, name):
        """A name that joins nothing. If another net has it, a number is added: "Net-(R1-Pad1)_1"."""
        free = name
        while free in self.taken:
            self.taken[name] += 1
            free = f"{name}_{self.taken[name]}"
        self.taken[free] = 0
        return free

    def _pins_name(self, groups, crossed):
        """The name that a net gets from its pins, "" if it has none. crossed: the groups with a no-connect cross."""
        # a stack of pins counts as one; in KiCad 11 the pin of a power flag does not count
        pins = {(s.uuid, _called(p)[0], p.x, p.y): (s, p) for group in groups
                for _, s, p in self.pins.get(group, ()) if not (self.major > 10 and s.power)}
        alone = len(pins) == 1 or not crossed.isdisjoint(groups)
        # names with the name of a pin go first; KiCad 11 looks at them as if the pin was not alone
        some = [(self._pin_name(s, p, alone and self.major < 11), self._pin_name(s, p, alone))
                for s, p in pins.values() if not (s.power or s.ref.startswith("#"))]
        return min(some, key=lambda names: ("-Pad" in names[0], names), default=("", ""))[1]

    def _pin_name(self, s, p, alone):
        """The name that a pin gives its net: "Net-(U1A-VCC)", "Net-(R1-Pad2)" or, if it is alone or has a no-connect
        cross, "unconnected-(...)"."""
        number, name = _called(p)
        twins = any(_called(q)[1] == name and _called(q)[0] != number and q.type != "no_connect" for q in s.pins)
        if s.ref[-1:] in ("", "?"):
            inner = f"{s.uuid}-Pad{number}"
        elif name and name != number:
            letter = unit_letter(s.unit, self.project) if s.units > 1 else ""
            inner = f"{s.ref}{letter}-{_escape(name)}" + (f"-Pad{number}" if alone or twins else "")
        else:
            inner = f"{s.ref}-Pad{number}"
        return f"{'unconnected' if alone else 'Net'}-({inner})"

    def _known(self, s, p):
        """The nets on which the netlist has a pin: none, one, or several if two symbols have one reference."""
        return {name for name, _, _ in self.netlist.pins.get((s.ref, p.number), ())} if self.netlist else set()

    def _spelled(self, name, made=""):
        """A name of the netlist as the board writes it, else as the rules made it."""
        some = self.on_board.get(name, [])
        return made if made in some or not some and unescape(made) == name else (some or [name])[0]

    def _ask_netlist(self, nets, made):
        """({group: name of its net}, {group in which nets of the netlist meet: their names})"""
        out, torn = {}, {}
        for net, groups in nets.items():
            known = {group: [own for _, s, p in self.pins.get(group, ()) for own in [self._known(s, p)] if own]
                     for group in groups}
            every = [own for some in known.values() for own in some]
            together = set.intersection(*every) if every else {unescape(made[net])}
            for group in groups:
                names = together or set.intersection(*known[group] or [set()])
                if len(names) > 1:                      # two parts with one reference
                    names = names & {unescape(made[net])}
                out[group] = self._spelled(*names, made=made[net]) if names else ""
                if not names:
                    torn[group] = tuple(sorted(set().union(*every)))
        return out, torn

    def _ask_board(self, nets, made):
        """({group: name of its net}, {}). A name that the rules made from a pin can be another one on the board: an
        older KiCad made it, or KiCad counted the nets that would have the same name in another order. Then the board's
        name is taken, but never for two nets: the board can be out of date."""
        names, pads = dict(made), self._on_pads()
        for net, groups in nets.items():
            if made[net].startswith(MADE):
                votes = Counter(pads.get((i, s.uuid), {}).get(p.number, "") for group in groups
                                for i, s, p in self.pins.get(group, ()))
                other = max(votes, key=lambda name: (name.startswith(MADE), votes[name]), default="")
                if made[net] not in votes and other.startswith(MADE):
                    names[net] = other
        twice = names
        while twice:
            count = Counter(names.values())
            twice = [net for net, name in names.items() if name != made[net] and count[name] > 1]
            names.update({net: made[net] for net in twice})
        return {group: self._spelled(unescape(names[net]), names[net]) for net, groups in nets.items()
                for group in groups}, {}

    def _on_pads(self):
        """{(sheet, id of a symbol): {number of a pin: the net of its pad}}"""
        pads = {}
        for f, places in parts.pair(self.board, self.schematic) if self.board else ():
            # pads that are joined to nothing have a net each: KiCad counts them where the sheet has them in one place
            some = {pad.number: re.sub(r"_\d+$", "", pad.net) if unconnected(pad.net) else pad.net
                    for pad in (self.board.footprints[f].pads if f >= 0 else ())}
            pads.update({(i, self.sheets[i].symbols[k].uuid): some for i, k in places})
        return pads

    # ------------------------------------------------------------ net classes
    def classes(self):
        """{name of a net: its class}, or its classes with commas between them, as KiCad writes them."""
        used = [p.net for some in self.pins.values() for _, _, p in some] \
            + [w.net for w, _ in self.wires if not w.bus] + [label.net for label, *_ in chain(*self.labels)]
        used, known = [name for name in dict.fromkeys(used) if name], self.netlist.nets if self.netlist else {}
        out = {name: known[unescape(name)] for name in used if unescape(name) in known}
        rest, seen = [name for name in used if name not in out], {unescape(name) for name in out}
        out.update({self._spelled(name): kind for name, kind in known.items() if name not in seen})
        try:
            out.update(_classes(rest, self.project.get("net_settings") or {}, self._flags(), self.schematic.notes)
                       if rest else {})
        except DAMAGED:
            out.update(dict.fromkeys(rest, ""))
            self.schematic.notes.append("the net classes in the .kicad_pro file cannot be read, so they are not shown")
        return out

    def _flags(self):
        """{net: the classes that net class flags give it}"""
        flags = defaultdict(set)
        for label, *_ in chain(*self.labels):
            if label.kind == "class":
                for net in [label.net, *(label.nets or ())]:
                    flags[net].add(label.text)
        return flags

    def _places_in(self, i, area):
        """The places of the wires, labels and pins of a sheet that have anything in common with an area on it."""
        for w, (a, _) in self.wires:
            if a[0] == i and touches(area, (min(w.x1, w.x2), min(w.y1, w.y2), max(w.x1, w.x2), max(w.y1, w.y2))):
                yield a
        for label, _, place in self.labels[i]:
            if touches(area, (label.x, label.y, label.x, label.y)):
                yield place
        for s in self.sheets[i].symbols:
            yield from (self._pin_place(i, s, p) for p in s.pins if touches(area, (p.x, p.y, p.x, p.y)))


def _project(root):
    """The .kicad_pro beside the root sheet, {} if there is none that can be read."""
    try:
        found = json.loads(read_file(root.with_suffix(".kicad_pro")).decode("utf-8-sig"))
    except (OSError, RecursionError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _classes(names, settings, flags, notes):
    """{net: its class} from the patterns in the project's settings and the flags on the sheets. The settings also have
    "netclass_assignments", but these are what KiCad last found from the flags, and it finds them anew."""
    order = {c["name"]: (c.get("priority") or 0, c["name"]) for c in settings.get("classes") or []}
    has = {c["name"]: {value for value in VALUES if c.get(value) is not None} for c in settings.get("classes") or []}
    patterns = [(_matcher(p["pattern"], notes), p["netclass"]) for p in settings.get("netclass_patterns") or []]
    out = {}
    for name in names:
        some = {*flags.get(name, ()), *(c for matches, c in patterns if matches(unescape(name)))} - {"", "Default"}
        some = sorted(some, key=lambda c: (c not in order, order.get(c, (0, c))))
        whole = set().union(*(has.get(c, ()) for c in some)) == set(VALUES)
        out[name] = ",".join(some if whole else [*some, "Default"])
    return out


def _matcher(pattern, notes):
    """A test for a net's name: the pattern has * and ? in it or is a regular expression, and fits all of the name."""
    simple = re.compile(fnmatch.translate(pattern.replace("[", "[[]"))).fullmatch
    try:
        whole = re.compile(pattern).fullmatch
    except (OverflowError, RecursionError, re.error):
        return simple
    # Python tries all ways in which the parts of an expression can share a name of 200 letters. If these can be too many,
    # or nobody knows how many, one test can take for ever
    signs = re.sub(r"\\.|\[\^?\]?[^]]*\]", "", pattern).replace("(?:", "(")       # without \( and sets of letters
    ways = 200 ** len(re.findall(r"[*+{]", signs)) * 2 ** signs.count("?") * (signs.count("|") + 1) ** signs.count("(")
    if ways > 1e9 or re.search(r"\)[*+{]|\(\?(?!i\))", signs):
        notes.append(f'the net class pattern "{pattern[:80]}" is read with * and ? for any letters only, because as a '
                     f"regular expression it could take for ever")
        return simple
    return lambda name: simple(name) or len(name) <= 200 and whole(name)
