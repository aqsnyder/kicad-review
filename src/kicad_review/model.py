"""What the readers hand over: a project's board, its sheets and its parts as plain objects.

Lengths are millimetres in the file's own frame (x to the right, y down), so a place on the board or on a sheet is the
one KiCad shows and reports. Angles are degrees, counter-clockwise on the screen, as KiCad shows them. A net is always
KiCad's full name ("/CM5/BL_GPIO24"), "" where there is none: only what is shown to people is shortened.

A shape is a tuple that starts with its kind:

    ("circle", x, y, radius)
    ("oval", x1, y1, x2, y2, width)           a line with round ends
    ("poly", [(x, y), ...])                   a filled outline
"""
from dataclasses import dataclass, field
from pathlib import Path


# ---------------------------------------------------------------- what is drawn, on a board and on a sheet
@dataclass
class Drawing:
    """A line or an outline. Used for the drawing the tool makes itself when there is no KiCad."""
    layer: str              # a board's layer name; on a sheet what it is: "symbol", "sheet", "note", "bus", ...
    points: list            # [(x, y), ...]
    closed: bool = False
    filled: bool = False    # filled with the colour of its line
    width: float = 0.0      # 0: the thinnest line
    uuid: str = ""


@dataclass
class Text:
    layer: str              # as in Drawing; on a sheet also "ref", "value", "field", "pin", "label", "title"
    text: str               # as people read it: variables filled in, "{slash}" turned back into "/"
    x: float
    y: float
    size: float = 1.27      # the height of a capital
    angle: float = 0.0
    align: str = "center"   # left, center or right: where (x, y) is on the line of text
    level: str = "middle"   # top, middle or bottom: where (x, y) is in its height
    bold: bool = False
    italic: bool = False
    mirror: bool = False    # written to be read from behind, as on the back of a board
    uuid: str = ""


# ---------------------------------------------------------------- the board
@dataclass
class Layer:
    name: str               # KiCad's name in every file: "F.Cu", "In1.Cu", "F.SilkS", "F.CrtYd", "User.1"
    title: str              # the name this board gives it ("GND plane"), else KiCad's own ("F.Silkscreen")
    kind: str               # copper, mask, paste, silk, adhesive, courtyard, fab, edge, margin or drawing
    side: str = ""          # front, back or inner; "" if it belongs to no side


@dataclass
class Pad:
    number: str
    net: str = ""
    name: str = ""          # the name of its pin in the schematic ("GPIO24"), as the board file keeps it
    type: str = ""          # the pin's electrical type, as the board file keeps it: "power_in", "passive", ...
    kind: str = "smd"       # smd, through (a plated hole), hole (a bare hole) or edge (a finger of an edge connector)
    x: float = 0.0          # the middle of its copper, or of the hole if it has none
    y: float = 0.0
    layers: tuple = ()      # the copper layers it is on, "F.Cu" ..., top to bottom
    copper: list = field(default_factory=list)      # its shapes; empty for a bare hole
    hole: tuple = ()        # (x, y, width, height, angle); width == height for a round one
    openings: tuple = ()    # the mask and paste layers it opens: "F.Mask", "F.Paste", ...
    uuid: str = ""
    apart: bool = False     # set to have no connection to the copper zones of its net


@dataclass
class Footprint:
    ref: str
    value: str = ""
    lib: str = ""           # "Resistor_SMD:R_0402_1005Metric"
    x: float = 0.0
    y: float = 0.0
    angle: float = 0.0
    side: str = "front"     # front or back
    uuid: str = ""
    path: str = ""          # KiCad's link to its symbol: "/<sheet id>/.../<symbol id>"
    kind: str = ""          # smd, through or "" (unspecified), as set in the footprint
    description: str = ""
    datasheet: str = ""
    fields: dict = field(default_factory=dict)      # the others: MPN, Manufacturer, ...
    dnp: bool = False       # not fitted
    nobom: bool = False     # fitted, but left out of the parts list
    nopos: bool = False     # left out of the placement file
    boardonly: bool = False # not in the schematic, and meant to be so
    pads: list = field(default_factory=list)
    body: list = field(default_factory=list)        # [(x, y), ...] its outline: courtyard, else fabrication drawing,
                                                    # else a box round its pads and drawings
    models: list = field(default_factory=list)      # the 3D model files it names and shows, as written
    drawings: list = field(default_factory=list)    # [Drawing] on any layer, on the board (not in its own frame)
    texts: list = field(default_factory=list)       # [Text] that is visible, on the board
    zones: list = field(default_factory=list)       # the numbers, in Board.zones, of the zones it holds


@dataclass
class Track:
    net: str
    layer: str
    width: float
    points: list            # [start, end], or [start, middle, end] for an arc
    uuid: str = ""


@dataclass
class Via:
    net: str
    x: float
    y: float
    size: float
    drill: float
    top: str                # the first and the last copper layer it joins
    bottom: str
    kind: str = "through"   # through, blind, buried or micro
    tented: tuple = ()      # the sides on which solder mask covers it, "front" and "back", where the file says so
    uuid: str = ""


@dataclass
class Zone:
    net: str
    name: str = ""
    layers: tuple = ()
    outline: list = field(default_factory=list)     # [(x, y), ...] as it was drawn
    fills: list = field(default_factory=list)       # [(layer, [(x, y), ...]), ...] the copper poured, holes joined to
                                                    # the outline by a line of no width (KiCad's own form)
    filled: bool = False    # KiCad has poured it (even if nothing was left of it)
    keepout: tuple = ()     # what a rule area forbids: "tracks", "vias", "pads", "copperpour", "footprints"; empty for
                            # a zone of copper
    rule: bool = False      # a rule area (keep-out), whatever it forbids
    teardrop: bool = False
    priority: int = 0
    uuid: str = ""


@dataclass
class Drawn:
    """Copper drawn as a graphic or written as a text: an antenna, a net tie, a logo."""
    net: str
    layer: str
    shapes: list            # as at the top of this file; none for a text, whose place is then x, y
    x: float = 0.0
    y: float = 0.0
    text: str = ""
    uuid: str = ""
    ref: str = ""           # the part that holds it, if one does


@dataclass
class Board:
    path: Path
    sha256: str = ""
    format: str = ""        # "20241229 (KiCad 9.0)"
    title: str = ""
    rev: str = ""
    date: str = ""
    company: str = ""
    comments: list = field(default_factory=list)
    layers: list = field(default_factory=list)      # [Layer], copper from top to bottom first
    footprints: list = field(default_factory=list)
    tracks: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    zones: list = field(default_factory=list)
    drawn: list = field(default_factory=list)       # [Drawn]
    drawings: list = field(default_factory=list)    # [Drawing] of the board itself, on any layer but copper
    texts: list = field(default_factory=list)       # [Text] of the board itself, dimensions included
    outlines: list = field(default_factory=list)    # the closed outer edges of the board (or boards), [[(x, y), ...]]
    cutouts: list = field(default_factory=list)     # the closed holes drawn inside them
    gaps: list = field(default_factory=list)        # [(x, y), ...] loose ends of an outline that is not closed
    crossed: list = field(default_factory=list)     # [(x, y), ...] a corner of each loop that crosses another one
    thickness: float = 0.0
    stack: list = field(default_factory=list)       # [{name, type, thickness, material, epsilon_r, color}], top first
    mask_color: str = ""    # as KiCad writes them: "Green", "Black", "#1A2B3C"
    silk_color: str = ""
    finish: str = ""        # "ENIG", "HAL lead-free"
    metal_core: bool = False
    notes: list = field(default_factory=list)       # what the reader did not read, in plain sentences

    @property
    def copper(self):
        return [x.name for x in self.layers if x.kind == "copper"]

    def items(self):
        """(kind, object) of everything with an id: footprint, pad, track, via, zone, drawn, drawing, text."""
        for fp in self.footprints:
            yield "footprint", fp
            yield from (("pad", p) for p in fp.pads)
            yield from (("drawing", d) for d in fp.drawings)
            yield from (("text", t) for t in fp.texts)
        for kind, some in (("track", self.tracks), ("via", self.vias), ("zone", self.zones), ("drawn", self.drawn),
                           ("drawing", self.drawings), ("text", self.texts)):
            yield from ((kind, x) for x in some)


# ---------------------------------------------------------------- the schematic
@dataclass
class Pin:
    number: str
    name: str = ""
    type: str = ""          # "power_in", "passive", "no_connect", ...
    x: float = 0.0          # the end a wire joins
    y: float = 0.0
    net: str = ""
    hidden: bool = False


@dataclass
class Symbol:
    """A symbol on one sheet. A part with several units is several of them, all with the part's reference."""
    ref: str
    unit: int = 1
    units: int = 1          # how many units its part has
    value: str = ""
    lib: str = ""           # "Device:R"
    x: float = 0.0
    y: float = 0.0
    box: tuple = ()         # (x0, y0, x1, y1) round its drawing and its pins
    pins: list = field(default_factory=list)
    footprint: str = ""
    description: str = ""
    datasheet: str = ""
    fields: dict = field(default_factory=dict)
    dnp: bool = False
    nobom: bool = False
    offboard: bool = False  # not meant to be on the board
    nopos: bool = False     # left out of the placement file (KiCad 10 and newer)
    power: bool = False     # a power symbol or a flag, which is no part
    uuid: str = ""
    variants: dict = field(default_factory=dict)    # {name: {dnp, nobom, offboard, nopos, value, fields}}, what differs


@dataclass
class Wire:
    x1: float
    y1: float
    x2: float
    y2: float
    net: str = ""           # of a bus: the text of its label
    bus: bool = False
    uuid: str = ""
    nets: list = None       # of a bus: the nets in it


@dataclass
class Label:
    kind: str               # local, global, sheet (hierarchical), pin (of a sheet's box) or class (a net class flag)
    text: str
    x: float
    y: float
    angle: float = 0.0
    box: tuple = ()         # (x0, y0, x1, y1) round its text
    net: str = ""
    uuid: str = ""
    nets: list = None       # on a bus: the nets in it; of a flag on the border of a rule area: those in the area


@dataclass
class SheetBox:
    """The box on a sheet that stands for a sheet below it."""
    name: str
    file: str
    box: tuple = ()
    sheet: int = -1         # the number, in Schematic.sheets, of the sheet it opens; -1 if its file is missing
    pins: list = field(default_factory=list)        # [Label] of kind "pin"
    uuid: str = ""


@dataclass
class Sheet:
    """One use of a sheet file. A file used four times gives four of them, each with its own references and nets."""
    name: str               # the name on its box: "CH2"; the project's name for the root sheet
    path: str = "/"         # KiCad's readable path, as in net names and reports: "/", "/CH2/"
    ids: str = ""           # the same path as ids: "/<root id>/<sheet id>"
    page: str = ""          # KiCad's page number, which can be any text
    file: str = ""          # its file, relative to the root sheet's folder, with "/"
    up: int = -1            # the sheet that holds its box; -1 for a sheet at the top
    title: str = ""
    rev: str = ""
    date: str = ""
    company: str = ""
    comments: list = field(default_factory=list)
    width: float = 297.0    # of the page
    height: float = 210.0
    symbols: list = field(default_factory=list)
    wires: list = field(default_factory=list)       # [Wire], buses too
    labels: list = field(default_factory=list)      # [Label]
    boxes: list = field(default_factory=list)       # [SheetBox]
    drawings: list = field(default_factory=list)    # [Drawing] of everything but the wires
    texts: list = field(default_factory=list)       # [Text] of everything that can be read on it
    images: list = field(default_factory=list)      # [(x, y, width, height, "data:image/png;base64,...")]


@dataclass
class Schematic:
    path: Path              # the root sheet
    sheets: list = field(default_factory=list)      # [Sheet] in the order of KiCad's page numbers
    files: dict = field(default_factory=dict)       # {file relative to the root sheet's folder: sha256}
    sha256: str = ""        # of all the files, as kicad-spice makes it
    alike: list = field(default_factory=list)       # what it would be with other line ends, see project.sums
    missing: list = field(default_factory=list)     # sheet files that are not there or cannot be read
    variants: dict = field(default_factory=dict)    # {name: description} of the design variants (KiCad 10 and newer)
    notes: list = field(default_factory=list)       # what the reader did not read, in plain sentences


# ---------------------------------------------------------------- both together
@dataclass
class Part:
    """A part of the design: a footprint, the symbol or symbols it was made from, or both."""
    ref: str
    value: str = ""
    lib: str = ""           # its footprint
    description: str = ""
    datasheet: str = ""
    fields: dict = field(default_factory=dict)
    dnp: bool = False
    nobom: bool = False
    footprint: int = -1     # its number in Board.footprints; -1: it is not on the board
    symbols: list = field(default_factory=list)     # [(number of the sheet, number of the symbol on it), ...]
    pins: list = field(default_factory=list)        # [(number, name, net, type), ...] in the order of their numbers
    variants: dict = field(default_factory=dict)    # as in Symbol
    offboard: bool = None   # what the variant that is reviewed says about that, None: what its symbols say


@dataclass
class Place:
    """Where something is: on the board, or on a sheet if `sheet` is not -1."""
    x: float
    y: float
    layer: str = ""         # a board layer, if one is meant
    sheet: int = -1


@dataclass
class Finding:
    """One thing to look at: from a rule of KiCad, a study, a check of this tool or a person."""
    id: str                 # the same on every run for the same thing: "DRC-clearance-9b661cca"
    source: str             # drc, erc, parity (board against schematic), study, check or note
    rule: str               # what kind of thing it is: "clearance". Findings of one source and rule are one group
    group: str              # the name of that group for people: "Clearance violation"
    severity: str           # high (blocks a release), medium or low
    title: str
    text: str = ""
    advice: str = ""
    places: list = field(default_factory=list)      # [Place], the one to go to first
    parts: list = field(default_factory=list)       # numbers in the list of parts
    pins: list = field(default_factory=list)        # [(number of the part, pin number), ...]
    nets: list = field(default_factory=list)        # full names
    status: str = "open"    # open, accepted or fixed (a note that is done)
    decision: dict = field(default_factory=dict)    # {decision: "accept" or "fix", reason, by, date}
    study: tuple = ()       # (tool, name of the check or circuit), if a study found it
    note: dict = field(default_factory=dict)        # a person's note: the fields of the notes file, as they are there

    @property
    def blocks(self):
        return self.severity == "high" and self.status == "open"


# ---------------------------------------------------------------- the studies
@dataclass
class Row:
    cells: list             # [str], one for each column; "–" where there is no value
    state: str = ""         # ok, fail, warn or "" (nothing to judge)
    place: Place = None
    parts: list = field(default_factory=list)       # references
    nets: list = field(default_factory=list)        # full names


@dataclass
class Table:
    title: str
    columns: list           # [str]
    rows: list = field(default_factory=list)


@dataclass
class Study:
    """One check of kicad-physics or one circuit of kicad-spice."""
    tool: str               # "kicad-physics" or "kicad-spice"
    name: str               # the check ("rails") or the circuit's folder ("input-filter")
    title: str              # for people: "Supply rails", "Input filter"
    state: str              # passed, failed, measured (it has no limits), error (it did not finish), missing (it is
                            # set up and has no record) or unreadable
    stale: list = field(default_factory=list)       # what has changed since: "the board", "the SPICE models"
    reason: str = ""        # why it did not pass, in one sentence
    made: str = ""          # when, as in the record
    version: str = ""       # of the tool
    notes: list = field(default_factory=list)       # what to keep in mind: guessed models, parts left out
    tables: list = field(default_factory=list)
    pictures: list = field(default_factory=list)    # [(name, Path)]
    record: Path = None     # its summary.json; None if there is none
    sha256: str = ""        # of that file
    models: str = ""        # the checksum of the SPICE models that it uses, as they are now
    guessed: dict = field(default_factory=dict)     # {reference of a part: why its SPICE model is only a guess}


@dataclass
class Checked:
    """One line of the answer to: what was checked, and what was not?"""
    what: str               # "Design rules (DRC)", "Supply rails (kicad-physics)"
    state: str              # done, stale, failed (could not be run), missing or skipped (left out on purpose)
    text: str = ""          # "KiCad 10.0.9: 2 errors, 14 warnings"
    needed: bool = True     # without it there is no OK
    key: tuple = ()         # which findings come from it: those of this source or, for a study, ("study", tool, name)
