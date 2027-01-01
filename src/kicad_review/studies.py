"""The studies of a design: the physics checks of kicad-physics and the circuit simulations of kicad-spice.

Both tools leave a record beside the design for every check and every circuit:

    <board>.physics/<check>/summary.json            set up in <board>.physics.toml
    <schematic>.spice/<circuit>/summary.json        set up in <schematic>.spice.toml

read() makes a Study of each check and circuit that is set up, also when its record is missing or cannot be read. What
is set up, what passes and what makes a record out of date are the rules of `kicad-physics status` and of `kicad-spice
status`: a review never says OK where they do not, with two exceptions. Line ends, which git changes between Windows and
other systems, make no record out of date here. And where the file of a SPICE model is missing, as on GitHub if its maker
lets nobody pass it on, kicad-spice stops: here that is a finding of its own, which does not block a release. findings()
makes findings of what is wrong with the studies.

The tables have the words of the tools' own reports. Where a record has no value the table has "–", never 0. The numbers
of kicad-physics have the digits of the record. A row knows the place, the parts and the nets it is about.
"""
import fnmatch
import hashlib
import json
import math
import re
import tomllib
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import PureWindowsPath

from . import curves, model
from .findings import footprint_place, pad_place
from .model import Finding, Place, Row, Table
from .project import foreign, read_file, read_text, sha256
from .text import listed, readable, when

PHYSICS, SPICE = "kicad-physics", "kicad-spice"
SCHEMA = 1                      # of the records this module knows
NONE, NO_LIMIT, NO_VIA, BARE = "–", "no limit set", "no via", "copper with no net"
UNJUDGED, BLIND = "measured, no limit set", "not judged"        # results of what has no limit, and of what has no value
STATUS = {"ok": "ok", "over": "over the limit", "open": "open", "error": "not solved"}     # as kicad-physics has them
DAMAGED = (AttributeError, KeyError, TypeError, ValueError, IndexError, ArithmeticError, RecursionError)


@dataclass
class Fault:
    """A thing in a record that did not pass: findings() makes a finding of it."""
    what: str                   # "5V to four ports"
    why: str                    # "drop 36.5 mV, limit 5"
    state: str = ""             # "open" or "error" if it could not be judged
    key: str = ""               # the limits it misses, "drop", or its place. With what and state it makes the id of the
                                # finding, so an acceptance never covers a limit or a place that is missed later
    text: str = ""
    advice: str = ""
    places: list = field(default_factory=list)
    parts: list = field(default_factory=list)           # references
    pins: list = field(default_factory=list)            # [(reference, number of the pin), ...]
    nets: list = field(default_factory=list)


@dataclass
class Study(model.Study):
    """A study with what findings() needs to know of it."""
    faults: list = field(default_factory=list)          # [Fault]
    again: str = ""             # the command that makes its record again
    now: str = ""               # eight digits that name the state of the files that have changed since
    away: list = field(default_factory=list)            # files of its SPICE models that are not here to be compared
    given: dict = field(default_factory=dict)           # the settings: all of a board, or those of a circuit
    newer: str = ""             # "schema 2" if its record is of a form that this version does not know


# ---------------------------------------------------------------- values of a record as text
# The folders in front of a file name: "C:\Users\me\", "/home/me/my board/", and "/data/x/" if a file of the tools comes
# after it. "/CM5/BL_GPIO24" and "/media/CTS" are nets.
ROOTS = "home|Users|root|tmp|var|private|usr|opt|mnt|media|srv|Volumes|workspace|builds"
FILES = r"kicad_\w+|toml|json|lib|mod|sub|inc|cir|sp|spice|txt|log|csv|png|svg"
INSIDE = r"[^\\/:\"'`\n]*[^\\/:\"'`\s][\\/]"
FOLDER = re.compile(r"(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\|(?<![\w.])/(?=(?:" + ROOTS + r")/(?:" + INSIDE
                    + r"|\S+\.\w)))(?:" + INSIDE + r")*"
                    r"|(?<![\w.])/(?:[^\s\\/:\"'`]+/)*(?=[^\s\\/:\"'`]+\.(?:" + FILES + r")\b)")
# What a message gives as an example is no part of this design: "a key is a part, as U1, or pads of it, as U1:9"
EXAMPLE = re.compile(r"(?:, as|such as|for example) .*", re.DOTALL)


def _real(value):
    """A number of a record, also one that the settings give as a text. None for everything else."""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _above(value, limit, status=""):
    """Is a value over its limit? The tools compare it first, and round it then for the record. So where their status is
    "ok", the limit is rounded in the same way before they are compared here."""
    value, limit = _real(value), _real(limit)
    if value is None or limit is None:
        return False
    return value > (round(limit, -Decimal(str(value)).as_tuple().exponent) if status == "ok" else limit)


def _say(value, how=""):
    """A value of a record as text, a number with all its digits. how: "+" gives a number its sign, "Hz" makes it
    "10 MHz", and "and" joins a list with this word."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        if _real(value) is None:
            return NONE
        sign = "+" if how == "+" and value else ""
        return _human(value, "Hz", 10) if how == "Hz" else f"{value:{sign}z.10g}"
    if isinstance(value, dict):
        value = [f"{_say(key)} = {_say(x)}" for key, x in value.items()]
    if isinstance(value, list):
        return (" and " if how == "and" else ", ").join(map(_say, value)) or NONE
    return ("" if value is None else readable(str(value)).strip()) or NONE


def _prose(text):
    """What a tool wrote for people, without the folders of the computer it ran on and without Markdown."""
    return readable(FOLDER.sub("", str(text or "")).replace("`", "").replace("sidecar file", "settings file"))


def _why(e):
    """Why a file cannot be read, in words for people and without its folder."""
    if isinstance(e, UnicodeDecodeError):
        return "it is not a text in UTF-8"
    if isinstance(e, json.JSONDecodeError):
        return f"it is damaged from line {e.lineno} on ({e.msg})"
    if isinstance(e, OSError):
        return f"{e.strerror}: {_last(e.filename)}"
    return _prose(e) if isinstance(e, ValueError) else "something in it has the wrong form"


def _last(path):
    """The name at the end of a path, also of one of Windows on another system."""
    return PureWindowsPath(str(path)).name


def _human(value, unit, digits=3, like=None):
    """6800.0, "Hz" -> "6.8 kHz", as kicad-spice writes it. like: a number whose prefix is to be taken."""
    for size, prefix in ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ"),
                         (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if abs(like or value) >= size * 0.9995:
            return f"{value / size:.{digits}g} {prefix}{unit}"
    return f"{value:.{digits}g} {unit}"


def _look(thing, key):
    """The value of "fault.copper.x" in a thing of a record; None if it has none."""
    for part in key.split("."):
        thing = thing.get(part) if isinstance(thing, dict) else None
    return thing


def _fill(text, thing):
    """The text with a thing's values in it: "{loss_mW} mW" -> "50.49 mW". It can have several parts, "one|another": a
    part is left out if the thing has none of its values."""
    known = []

    def value(m):
        known[-1] |= _look(thing, m[1]) not in (None, "", [], {})
        return _say(_look(thing, m[1]), m[2] or "")

    def part(text):
        known.append(False)
        text = re.sub(r"\{([\w.]+)(?::([^}]+))?\}", value, text)
        return text if known[-1] else ""
    return "".join(map(part, text.split("|")))


def _end(text):
    """A sentence with its dot, and without a colon that nothing follows."""
    text = text.rstrip(": ")
    return text if not text or text.endswith((".", "?")) else f"{text}."


def _sentence(text):
    """What a tool wrote for people, as a sentence. A name at its start stays as it is, only a word gets a capital."""
    shown = _prose(text)
    return _end(shown[:1].upper() + shown[1:] if re.match("[a-z]+ ", str(text)) else shown)


def _small(text):
    """"Drop" -> "drop", for the middle of a sentence."""
    return text[:1].lower() + text[1:]


def _places(number):
    """1 -> "1 place", 26 -> "26 places"."""
    return f"{_say(number)} place{'' if number == 1 else 's'}"


def _apart(things):
    """The things of a list, each with a name that gives an id of its own. A second one with the same, as two without a
    name have, gets a number: else its finding would take over the id of the first one, with its sign-off, when that is
    cured."""
    names = [_say(x.get("name")) for x in things]
    ids = [_id(name) for name in names]
    return [{**x, "name": f"{name} ({ids[:n].count(ids[n]) + 1})" if ids[n] in ids[:n] else name}
            for n, (name, x) in enumerate(zip(names, things))]


def _names(why):
    """The limits that are missed, by name: "drop 36.5 mV, limit 5; resistance 2 mΩ, limit 1" -> "drop resistance"."""
    return " ".join(re.split(r"[-+,\d]", part)[0].strip() for part in why.split("; "))


# ---------------------------------------------------------------- places
class Spots:
    """Finds what the records name: the parts, the pads ("U1:8", "J2:1,2", "C21:2-1") and the nets of a board, or the
    parts, the pins ("U1.8") and the nets of the sheets. What the design does not have any more leads nowhere."""

    def __init__(self, board=None, schematic=None):
        self.parts, self.pads, self.pins, self.tracks, self.sheets, self.known = {}, {}, {}, {}, {}, set()
        for fp in board.footprints if board else ():
            self.parts.setdefault(fp.ref, footprint_place(fp, board))
            for pad in fp.pads:
                self.pads.setdefault((fp.ref, pad.number), pad)
        for kind, item in board.items() if board else ():
            self.known.add(getattr(item, "net", ""))
            if kind == "track":
                self.tracks.setdefault(item.net, []).append(item)
        for n, sheet in enumerate(schematic.sheets if schematic else ()):
            for symbol in sheet.symbols:
                self.parts.setdefault(symbol.ref, Place(symbol.x, symbol.y, sheet=n))
                if symbol.ref[:1] != "#":                   # which KiCad does not count as a part
                    self.sheets.setdefault(symbol.ref, sheet.path)
                for pin in symbol.pins:
                    self.known.add(pin.net)
                    self.pins.setdefault((symbol.ref, pin.number), (n, pin))

    def nets(self, thing):
        """The nets that a thing of a record names."""
        names = [thing.get("net"), *(thing.get("nets") or [])]
        return list(dict.fromkeys(n for n in names if isinstance(n, str) and n and n in self.known))

    def named(self, *values):
        """[(reference, number), ...] of the pads that are named in texts and lists of texts."""
        found = {}
        for value in values:
            text = " ".join(map(str, value)) if isinstance(value, list) else str(value)
            for ref, numbers in re.findall(r"([^\s:;,()]+):([^\s:;()]+)", text):
                for number in [numbers, *re.split("[,-]", numbers)]:
                    if (ref, number.strip(".,")) in self.pads:
                        found[ref, number.strip(".,")] = True
        return list(found)

    def refs(self, *values):
        """The references of the parts that are named in some values, by themselves or by a pad."""
        found = []
        for value in values:
            names = value if isinstance(value, list) else [value]
            found += [x for x in names if isinstance(x, str) and x in self.parts]
            found += [ref for ref, _ in self.named(value)]
        return list(dict.fromkeys(found))

    def place(self, *values):
        """The place of the first value that has one: a point {x, y, layer}, a box [x0, y0, x1, y1], a pad or a part."""
        for value in values:
            if isinstance(value, Place):
                return value
            point = [_real(value.get(key)) for key in "xy"] if isinstance(value, dict) else [None]
            if None not in point:
                return Place(*point, str(value.get("layer") or "").split(" to ")[0])
            corners = [_real(x) for x in value] if isinstance(value, list) and len(value) == 4 else [None]
            if None not in corners:
                return Place(*curves.middle([corners[:2], corners[2:]]))
            pads, refs = self.named(value), self.refs(value)
            if pads:
                return pad_place(self.pads[pads[0]])
            if refs:
                return self.parts[refs[0]]
        return None

    def places(self, *values):
        """The places of all the values that have one, each once."""
        found = [self.place(value) for value in values]
        return [p for n, p in enumerate(found) if p and p not in found[:n]]

    def track(self, nets):
        """The middle of the longest track of some nets."""
        best = max((t for net in nets for t in self.tracks.get(net, ())),
                   key=lambda t: math.dist(t.points[0], t.points[-1]), default=None)
        if best is None:
            return None
        return Place(*(best.points[1] if len(best.points) == 3 else curves.middle(best.points)), best.layer)

    def chosen(self, given):
        """The parts that the settings of a circuit choose, as kicad-spice does it (select in its netlist.py)."""
        def fits(ref, key):
            return any(fnmatch.fnmatchcase(ref, pattern) for pattern in given.get(key) or [])
        return [ref for ref, path in self.sheets.items() if not fits(ref, "exclude") and (
            fits(ref, "refs") or any(path.startswith(f"{name.rstrip('/')}/") for name in given.get("sheets") or []))]

    def probe(self, name):
        """(place, [(reference, number)], [net]) of a probe of kicad-spice: "U1.8" or the name of a net."""
        key = tuple(str(name).rsplit(".", 1))
        if key in self.pins:
            sheet, pin = self.pins[key]
            return Place(pin.x, pin.y, sheet=sheet), [key], self.nets({"net": pin.net})
        return None, [], self.nets({"net": name})


# ---------------------------------------------------------------- what is shown of the things a check judges
@dataclass
class Kind:
    """How the rails, loops, heat cases, ... of a record are shown. All its texts are filled in by _fill()."""
    title: str                  # of the table with one row for each of them
    columns: tuple              # ((head, text), ...); the result comes after them
    limits: tuple               # ((what, key of the value, unit, key of its limit, key of its place), ...)
    facts: tuple                # ((what, text), ...): all else that is known
    about: str                  # what a finding says of the thing
    advice: str                 # what helps if it does not pass
    places: tuple               # the keys that name its place and its parts, the best one first
    limited: tuple = ()         # more keys that show that it has a limit
    prefix: str = ""            # tells its findings from those of another kind in the same study


RAIL = Kind(
    "Supply rails",
    (("Rail", "{name}"), ("Net", "{net}"), ("Current (A)", "{current_A}"), ("Resistance (mΩ)", "{R_mOhm}"),
     ("Drop (mV)", "{drop_mV}"), ("Loss (mW)", "{loss_mW}"), ("Peak (A/mm²)", "{peak_A_mm2}"),
     ("Largest via (A)", "{via_max_A}")),
    (("Drop", "drop_mV", "mV", "max_drop_mV", "worst"),
     ("Resistance", "R_mOhm", "mΩ", "max_mOhm", "worst"),
     ("Peak current density", "peak_A_mm2", "A/mm²", "max_A_mm2", "peak_at"),
     ("Largest via current", "via_max_A", "A", "max_via_A", "via_at")),
    (("Current in at", "{sources}"), ("Current out at", "{sinks}"), ("Heat in the copper", "{loss_mW} mW"),
     ("Densest current at", "{peak_at.x}, {peak_at.y} mm on {peak_at.layer}"),
     ("Vias that carry 1 % of the current or more", "{vias_carrying}"),
     ("Copper taken at", "{temp_C} °C, plated holes with a {plating_um} µm wall"),
     ("Grid", "{mesh_mm} mm|, {nodes} nodes"),
     ("Drop on a {mesh_check.mesh_mm} mm grid", "{mesh_check.drop_mV} mV ({mesh_check.moved_pct:+} %)")),
    "{current_A} A on {net} from {sources} to {sinks}.",
    "Give the current more copper or more vias where it is densest.",
    ("peak_at", "worst", "sources", "sinks"), ("fault",))
SENSE = Kind(
    "Sense resistors",
    (("Sense", "{name}"), ("Resistor", "{resistor}, {mOhm} mΩ"), ("Current (A)", "{current_A}"),
     ("Its own drop (mV)", "{ideal_mV}"), ("Copper adds (mV)", "{error_mV}"), ("Error (%)", "{error_pct:+}"),
     ("Reads as (mΩ)", "{reads_as_mOhm}")),
    (("Error of the reading", "error_pct", "%", "max_error_pct", "resistor"),), (),
    "{current_A} A through {resistor}, {mOhm} mΩ.", "Take each tap from the pad of the resistor itself.",
    ("resistor", "taps"), prefix="sense ")
LOOP = Kind(
    "Loops",
    (("Loop", "{name}"), ("L (nH)", "{L_nH}"), ("R (mΩ)", "{R_mOhm}"), ("Area (mm²)", "{area_mm2}"),
     ("Overshoot (V)", "{switching.overshoot_V}"), ("Ring (MHz)", "{switching.ring_MHz}"),
     ("Field at 3 m (dBµV/m)", "{switching.field_dBuV_m}")),
    (("Inductance", "L_nH", "nH", "max_nH", "port"),
     ("Overshoot of the switch node", "switching.overshoot_V", "V", "max_overshoot_V", "port"),
     ("Field at 3 m", "switching.field_dBuV_m", "dBµV/m", "max_dBuV_m", "port")),
    (("Port (the part the loop is opened at)", "{port}"), ("Path (parts shorted pad to pad)", "{path}"),
     ("Nets", "{nets}"),
     ("Area the current encloses", "{area_mm2} mm²: {area_flat_mm2} flat on the board, {area_standing_mm2} standing "
                                   "between the layers"),
     ("Frequency", "{freq_Hz:Hz}"),
     ("Pours meshed", "on a {mesh_mm} mm grid, {margin_mm} mm round the loop's pads, {filaments} filaments"),
     ("With {margin_check.margin_mm} mm round the pads",
      "{margin_check.L_nH} nH ({margin_check.moved_pct:+} %)|, {margin_check.area_mm2} mm² "
      "({margin_check.area_moved_pct:+} %)|not solved: {margin_check.error}"),
     ("Checked with {cross_check.solver} on {cross_check.voxel_mm} mm voxels",
      "{cross_check.L_nH} nH| ({cross_check.apart_pct:+} %)|, {cross_check.R_mOhm} mΩ|, {cross_check.voxels} voxels|"
      " in a grid of {cross_check.grid}|not solved: {cross_check.error}"),
     ("Current the switch turns off", "{switching.current_A} A| at {switching.switch_kHz} kHz"),
     ("Time the current takes to fall", "{switching.edge_ns} ns"),
     ("L × dI/dt across the loop", "{switching.spike_V} V"),
     ("Capacitance of the switch node", "{switching.node_pF} pF"),
     ("Resistance that damps the ringing", "{switching.ring_ohm} Ω"),
     ("Energy the loop holds", "{switching.energy_nJ} nJ, lost at every turn-off"),
     ("Lost at {switching.switch_kHz} kHz", "{switching.loss_mW} mW"),
     ("Field of any harmonic from {switching.field_from_MHz} MHz up", "{switching.field_uV_m} µV/m at most")),
    "The loop of {port} through {path}.",
    "Bring the parts of the loop closer together, or put its return on the layer next to it.", ("port", "path"))
COUPLING = Kind(
    "Coupling between loops",
    (("Coupling", "{name}"), ("From", "{from}"), ("To", "{to}"), ("M (nH)", "{M_nH}"), ("k", "{k}"),
     ("Shared R (mΩ)", "{shared_mOhm}"), ("At the victim (mV)", "{switching.victim_mV}")),
    (("Mutual inductance M", "M_nH", "nH", "max_nH", "ports"),
     ("Voltage at the victim's port", "switching.victim_mV", "mV", "max_mV", "ports")),
    (("Nets", "{nets}"), ("The two loops in this model", "{L_from_nH} nH and {L_to_nH} nH"),
     ("Current the switch turns off", "{switching.current_A} A"),
     ("Time the current takes to fall", "{switching.edge_ns} ns"),
     ("M × dI/dt across the victim's port", "{switching.edge_mV} mV"),
     ("I × shared R", "{switching.shared_mV} mV"), ("Frequency", "{freq_Hz:Hz}"),
     ("Pours meshed", "on a {mesh_mm} mm grid|, {margins_mm:and} mm round the pads of the two loops|, {filaments} "
                      "filaments"),
     ("With {margin_check.margins_mm:and} mm round the pads",
      "{margin_check.M_nH} nH ({margin_check.moved_pct:+} %)|not solved: {margin_check.error}")),
    "From {from} into {to}.",
    "Move the two loops apart, and keep them off the same copper.", ("ports",), prefix="coupling ")
HEAT = Kind(
    "Heat cases",
    (("Case", "{name}"), ("Air (°C)", "{ambient_C}"), ("Heat (W)", "{heat_W}"), ("Hottest (°C)", "{hottest_C}"),
     ("Rise (K)", "{rise_K}"), ("Hottest at", "{hottest.pad} on |{hottest.layer}")),
    (("Hottest copper", "hottest_C", "°C", "max_C", "hottest"),
     ("Its rise over the air", "rise_K", "K", "max_rise_K", "hottest")),
    (("Hottest point", "{hottest.x}, {hottest.y} mm on {hottest.layer}"),
     ("Heat from the parts", "{parts_W} W"), ("Heat made in the rails' copper", "{copper_W} W"),
     ("The top face loses", "{h_top_W_m2K} W/(m² K) to the air, here {out_top_W} W"),
     ("The bottom face loses", "{h_bottom_W_m2K} W/(m² K) to the air, here {out_bottom_W} W"),
     ("Grid", "{mesh_mm} mm|, {nodes} nodes"),
     ("Hottest on a {mesh_check.mesh_mm} mm grid",
      "{mesh_check.hottest_C} °C ({mesh_check.moved_pct:+} % of the rise)")),
    "{heat_W} W in air of {ambient_C} °C.",
    "Give the heat more copper and more vias to flow away, or lower the power.",
    ("hottest", "hottest.pad"), ("part_limits",))
LINE = Kind(
    "Lines",
    (("Line", "{name}"), ("Target (Ω)", "{target}"), ("Routed at (Ω)", "{ohm}|{bare}"), ("Length (mm)", "{length_mm}"),
     ("Off target (mm)", "{off_mm}"), ("Allowed (mm)", "{allowed_mm}")),
    (("Length that is off its target", "off_mm", "mm", "allowed_mm", "track"),),
    (("Nets", "{nets}"), ("It is", "{tracks}"), ("Target", "{aim}"),
     ("All of it", "{low_ohm} Ω to {high_ohm} Ω, |{ohm} Ω on the longest stretch|{bare} on the longest stretch"),
     ("Of it with no plane under or over it", "{no_plane_mm} mm"),
     ("Of it at its own holes, which is not judged", "{at_holes_mm} mm"), ("Vias, not in the numbers", "{vias}"),
     ("Delay", "{delay_ps} ps along the tracks"), ("Length of each track", "{each}"),
     ("They differ by", "{skew_mm} mm|, {skew_ps} ps"),
     ("To meet the target",
      "row {fit.row}, the longest stretch that is off it, would need a width of {fit.width_mm} mm")),
    "{nets}, {length_mm} mm long.",
    "Change the width of the track, or its distance to the plane and to the other track of its pair.",
    ("track",), ("target_ohm",))
KEEPOUT = Kind(
    "Keep-outs",
    (("Keep-out", "{name}"), ("Area", "{what}"), ("Size (mm²)", "{area_mm2}"), ("Layers", "{looked_at}"),
     ("Copper inside, all these layers (mm²)", "{copper_mm2}")),
    (("Copper inside", "copper_mm2", "mm²", "max_mm2", "box"),),
    (("Between x, y and x, y (mm)", "{box}"), ("Nets allowed in it", "{allowed.nets}"),
     ("Parts allowed in it", "{allowed.parts}")),
    "The area is {what}.",
    "Take the copper out of the area, or allow its net in the physics settings.", ("box", "around"))


class Reading:
    """What a record says, put together by the function of its check."""

    def __init__(self, spots):
        self.spots, self.tables, self.notes, self.faults, self.guessed = spots, [], {}, [], {}
        self.limited, self.free = [], []        # the names of what has a limit, and of what has none
        self.nothing = "No limits are set, so the values are measurements only."     # why nothing was judged, if so
        self.pictures = {}                      # {file: what it shows}

    def note(self, notes, name=""):
        """Keep notes, each once with the names of all that it is about. Gives them as sentences."""
        notes = [_sentence(note) for note in notes or []]
        for note in notes:
            self.notes.setdefault(note, {})[name] = True
        return notes

    def table(self, title, columns, things, places=(), state=None, nets=()):
        """A table with one row for each thing of a list; none if the list is empty. columns: ((head, text), ...).
        places: the keys that name the place and the parts of a thing, "" for the thing itself."""
        rows = []
        for x in things or []:
            where = [_look(x, key) if key else x for key in places]
            rows.append(Row([_fill(text, x) or NONE for _, text in columns], state(x) if state else "",
                            self.spots.place(*where), self.spots.refs(*where), list(nets) or self.spots.nets(x)))
        if rows:
            self.tables.append(Table(title, [head for head, _ in columns], rows))

    def facts(self, title, thing, facts):
        """A table of what is known about one thing. facts: ((what, text), ...); without a value they are left out. If
        the text is only "{port}" or "{nets}", its row leads to the pads, the parts or the nets that this names."""
        rows = []
        for what, text in facts:
            named = _look(thing, text.strip("{}"))
            named = named if isinstance(named, list) else [named]
            places = self.spots.places(*named)
            rows.append(Row([_fill(what, thing) or what, _fill(text, thing)],
                            place=places[0] if len(places) == 1 else None,
                            parts=self.spots.refs(*named), nets=self.spots.nets({"nets": named})))
        rows = [row for row in rows if row.cells[1]]
        if rows:
            self.tables.append(Table(title, ["What", "Value"], rows))

    def limits(self, title, thing, limits):
        """A table of the values of one thing that can have a limit, as in Kind.limits. Gives its rows: one that is over
        its limit has the state fail, one that has a limit and no value the state warn. Whether the thing keeps its
        limits is what the tool says, as long as its own numbers do not say otherwise."""
        rows, nets, status, said = [], self.spots.nets(thing), thing.get("status"), thing.get("over") or []
        for what, key, unit, most, at in limits:
            value, limit, at = _look(thing, key), _real(thing.get(most)), _look(thing, at)
            number = _real(value)
            # Some checks give the keys of the limits that are missed, and others a sentence that begins with the name
            missed = most in said or any(str(o).startswith(f"{_small(what)} ") for o in said) or (
                status == "over" and len(limits) == 1)
            if number is None and value != NO_VIA:
                value, result, state = None, BLIND, "warn"
            elif limit is not None and (missed or _above(number, limit, status)):
                result, state = "over the limit", "fail"
            else:
                result, state = ("measured", "") if limit is None else ("ok", "ok")
            if (value, limit) != (None, None):
                rows.append(Row([what, _say(value) if number is None else f"{_say(number)} {unit}".strip(),
                                 NO_LIMIT if limit is None else f"{_say(limit)} {unit}".strip(), result],
                                state, self.spots.place(at), self.spots.refs(at), nets))
        if rows:
            self.tables.append(Table(title, ["What", "Value", "Limit", "Result"], rows))
        return rows

    def things(self, kind, things, more=None):
        """The rails, loops, lines, ... of a record: a table of them all, tables of each, and a fault for each that did
        not pass. more(name, thing, self) adds the tables that only this kind has."""
        if not things:
            return
        overview = Table(kind.title, [head for head, _ in kind.columns] + ["Result"])
        self.tables.append(overview)
        for x in _apart(things):
            name, nets = x["name"], self.spots.nets(x)
            rows = self.limits(f"{name}: its limits", x, kind.limits)
            over, blind = ([row for row in rows if row.state == state] for state in ("fail", "warn"))
            judged = any(row.state in ("ok", "fail") for row in rows) or any(x.get(key) for key in kind.limited)
            unjudged = blind or x.get("unjudged")       # it has a limit that was not judged, and a note says why
            if judged:
                self.limited.append(name)
            elif unjudged:
                self.nothing = "No limit could be judged, so the values are measurements only."
            else:
                self.free.append(name)
            # A rail is solved, and still an error, if the fault to try on it is set up wrongly
            solved = x.get("status") in ("ok", "over") or any(row.cells[1] != NONE for row in rows)
            self.facts(f"{name}: how it {'was worked out' if solved else 'is set up'}", x, kind.facts)
            self.pictures[x.get("plot")] = name
            notes = self.note(x.get("notes"), name)
            if x.get("status") == "ok":
                self.note([f"The limit {row.cells[2]} for the {_small(row.cells[0])} was not judged, because the "
                           f"record has no such value." for row in blind], name)
            where = [_look(x, key) for key in kind.places] + [EXAMPLE.sub("", str(x.get("detail")))]
            place, parts = self.spots.place(*where), self.spots.refs(*where)
            result, why, state = _verdict(x, "ok" if judged else BLIND if unjudged else UNJUDGED, over,
                                          [limit[3] for limit in kind.limits])
            overview.rows.append(Row([_fill(text, x) or NONE for _, text in kind.columns] + [result],
                                     {"ok": "ok", UNJUDGED: "", BLIND: "warn"}.get(result, "fail"), place, parts, nets))
            if why:
                about = _sentence(x.get("detail")) or _fill(kind.about, x)
                self.faults.append(Fault(
                    kind.prefix + name, why, state, "" if state else _names(why), " ".join([about, *notes]),
                    kind.advice, self.spots.places(*[row.place for row in over], place), parts,
                    self.spots.named(*where), nets))
            if more:
                more(name, x, self)

    def whole(self, r, fine, what):
        """Did a check give its one result for the whole board? If not, what is a fault, and the zeros in the record
        are no results. fine: the statuses of a result."""
        if r.get("status") not in fine:
            self.faults.append(Fault(what, _prose(r.get("detail")) or "the record does not say why", "error"))
        return r.get("status") in fine


def _verdict(x, passed, over, keys):
    """(result, why it did not pass, the state of its fault) of one thing. passed: its result if it did. over: its rows
    over their limit. keys: the names of its limits: some checks give those that are missed, and others write a sentence
    for each."""
    status, detail = x.get("status"), _prose(x.get("detail")).rstrip(": ")
    missed = [f"{_small(row.cells[0])} {row.cells[1]}, limit {row.cells[2]}" for row in over]
    if status == "ok" and not over:
        return passed, "", ""
    if status in ("ok", "over"):
        why = "; ".join([_prose(o) for o in x.get("over") or [] if o not in keys] or missed)
        return f"over the limit: {why}" if why else "over the limit", x.get("own", why or "over the limit"), ""
    word = STATUS.get(str(status), f"its status is {_say(status)}")
    first = re.split(r"[.] (?=[A-Z])", detail)[0]
    return ("; ".join([f"{word}: {detail}" if detail else word, *missed]),
            "; ".join([f"{word}, {first}" if detail else word, *missed]), "open" if status == "open" else "error")


# ---------------------------------------------------------------- the checks of kicad-physics, one function each
def _selftest(record, out):
    r = record.get("selftest") or {}
    words = {"listed": "not routed yet, as the settings say", "kicad": "not routed yet, as KiCad's DRC says"}
    split = []
    for s in r.get("split") or []:
        pieces = [[":".join(pad.rsplit(".", 1)) for pad in piece] for piece in s.get("pieces") or []]
        split.append({**s, "count": len(pieces) or None,
                      "ends": [piece[0] for piece in sorted(pieces, key=len) if piece],
                      "shown": listed([listed(piece, 6) for piece in pieces], 12, " / "),
                      "result": words.get(s.get("unrouted"), "in pieces")})
    checked = _real(r.get("nets_checked"))
    out.facts("What the reader found", {**r, "whole": None if checked is None else checked - len(split)}, (
        ("Nets with two or more pads", "{nets_checked}"), ("Of them in one piece of copper", "{whole}"),
        ("Pieces of copper with no pad on them", "{copper_without_pads}"),
        ("Compared with KiCad's DRC report", "{drc_report}")))
    out.table("Nets in more than one piece of copper", (
        ("Net", "{net}"), ("Pads", "{pads}"), ("Pieces", "{count}"), ("Result", "{result}"), ("The pieces", "{shown}")),
        split, ("ends",), lambda s: "warn" if s.get("unrouted") else "fail")
    if checked:
        out.limited.append("the nets")
    out.nothing = "No net of this board has two pads, so there was nothing to check."
    out.note(r.get("notes"))
    out.note(f"KiCad's DRC reports {_say(net)} as unconnected, but its copper touches."
             for net in r.get("joined_but_open_in_kicad") or [])
    out.pictures[r.get("plot")] = "All the copper the reader found"
    for s in split:
        if not s.get("unrouted"):
            out.faults.append(Fault(
                _say(s.get("net")), _fill("in {count} pieces of copper instead of one", s) or "in pieces",
                text=f"The pieces: {s['shown']}.",
                advice="If this net is not routed yet, list it under [selftest] unrouted in the physics settings. "
                       "If it is, kicad-physics misses copper there, and its other studies of this board cannot be "
                       "trusted.",
                places=out.spots.places(*s["ends"]), parts=out.spots.refs(s["ends"]), pins=out.spots.named(s["ends"]),
                nets=out.spots.nets(s)))


def _loops(record, out):
    loops, couplings = record.get("loops") or [], record.get("couplings") or []
    ports = {loop.get("name"): loop.get("port") for loop in loops}
    out.things(LOOP, [{**x, "notes": [*(x.get("notes") or []), *(_look(x, "cross_check.notes") or [])]} for x in loops])
    out.things(COUPLING, [{**c, "ports": [ports.get(c.get("to")), ports.get(c.get("from"))]} for c in couplings])


def _rails(record, out):
    senses = []
    for s in record.get("senses") or []:
        sides = [{**x, "rail": _solved(x["rail"]) if x.get("rail") else None} for x in s.get("sides") or []]
        senses.append({**s, "sides": sides, "taps": [x.get("tap") for x in sides],
                       "nets": [x.get("net") for x in sides]})
    out.things(RAIL, [_solved(r) for r in record.get("rails") or []], _rail)
    out.things(SENSE, senses, _sense)


def _solved(r):
    """A rail with its loads by name, and with words where its record has no via because there is none."""
    loads = r.get("loads") or []
    worst = max(loads, key=lambda x: _real(x.get("drop_mV")) or 0, default={})
    via = NO_VIA if "drop_mV" in r and "via_max_A" not in r else r.get("via_max_A")
    return {**r, "via_max_A": via, "sinks": [x.get("pads") for x in loads], "worst": worst.get("pads")}


def _rail(name, r, out):
    """The tables of one rail beside its limits and facts, those of the tool's own report."""
    loads, most, status, nets = r.get("loads") or [], r.get("max_drop_mV"), r.get("status"), out.spots.nets(r)
    if len(loads) > 1:
        out.table(f"{name}: its loads", (("Load", "{pads}"), ("Current (A)", "{A}"), ("Drop (mV)", "{drop_mV}")), loads,
                  ("pads",), lambda x: "" if most is None else "fail" if _above(x.get("drop_mV"), most, status) else "ok",
                  nets)
    for side, alone, word in (("from", 1, "enters"), ("to", len(loads), "leaves")):
        pads = _look(r, f"shares.{side}") or []
        if len(pads) > alone:
            out.table(f"{name}: how the current divides between the pads it {word} at",
                      (("Pad", "{pad}"), ("Current (A)", "{A}")), pads, ("pad",), nets=nets)
    out.table(f"{name}: its largest vias", (
        ("Via or plated hole at (mm)", "{x}, {y}"), ("Hole (mm)", "{hole_mm}"), ("Current (A)", "{A}")),
        r.get("vias"), ("",), nets=nets)
    fault, spots = r.get("fault") or {}, []
    for key, what, where in (("copper", "Hardest-worked copper", "{layer} at {x}, {y} mm"),
                             ("via", "Hardest-worked via", "hole of {hole_mm} mm at {x}, {y} mm, {A} A")):
        if key in fault:
            spots.append({**fault[key], "what": what, "where": _fill(where, fault[key]), "start": fault.get("start_C"),
                          "limit": fault.get("max_C"), "ms": fault.get("ms")})
    out.table(_fill("{name}: after a fault of {fault.A} A for {fault.ms} ms at {fault.at}", r), (
        ("What", "{what}"), ("Where", "{where}"), ("Current density (A/mm²)", "{A_mm2}"),
        ("Starts at (°C)", "{start}"), ("Ends at (°C)", "{end_C}"), ("Limit (°C)", "{limit}"),
        ("Would melt after (ms)", "{melts_after_ms}")), spots, ("",),
        lambda x: "fail" if _above(x.get("end_C"), x["limit"], status) or _above(x["ms"], x.get("melts_after_ms"), status)
        else "ok", nets)


def _sense(name, s, out):
    sides = s.get("sides") or []
    out.table(f"{name}: its two sides", (
        ("Net", "{net}"), ("Tap ends on", "{tap}"), ("All the copper on this side (mΩ)", "{path_mOhm}"),
        ("Of it inside the tap, which adds (mV)", "{error_mV}"), ("The tap has a pad of its own on", "{own_pad_net}")),
        sides, ("tap",))
    rails = [x["rail"] for x in sides if x.get("rail")]
    out.table(f"{name}: the copper on its two sides", RAIL.columns, rails, ("peak_at", "sources"))
    for rail in rails:
        side = f"{name}: {_say(rail.get('name'))}"
        out.facts(f"{side}: how it was worked out", rail, RAIL.facts)
        _rail(side, rail, out)
    out.pictures.update({x.get("plot"): f"{name}: {_say(x.get('net'))}" for x in sides})


def _thermal(record, out):
    cases = []
    for r in record.get("heat") or []:
        over, limits, said = r.get("over") or [], [], []
        for x in r.get("part_limits") or []:                    # a part can have more than one limit
            its = [o for o in over if o.startswith(f"{x.get('ref')} ") and o.endswith(f" {_say(x.get('limit_C'))} °C")]
            limits.append({**x, "missed": bool(its) or _above(x.get("C"), x.get("limit_C"), "ok")})
            said += its                                         # _heat has a fault for each of them
        own = "; ".join(_prose(o) for o in over if o not in said)
        cases.append({**r, "part_limits": limits, "unjudged": r.get("part_max_C") and not limits,
                      **({"status": "over", "own": own} if over or any(x["missed"] for x in limits) else {})})
    out.things(HEAT, cases, _heat)


def _heat(name, r, out):
    """The tables of one heat case beside its limits and facts, and a fault for each part over a limit of its own."""
    limits = r.get("part_limits") or []
    out.table(f"{name}: parts with a limit", (("Part", "{ref}"), ("At (°C)", "{C}"), ("Limit (°C)", "{limit_C}"),
                                              ("Measured at its", "{of}")), limits, ("ref",),
              lambda x: "fail" if x["missed"] else "ok")
    for x in limits:
        if x["missed"]:
            out.faults.append(Fault(f"{_say(x.get('ref'))} in {name}", _fill("{C} °C, limit {limit_C} °C", x),
                                    text=_fill("Measured at its {of}.", x), advice=HEAT.advice,
                                    places=out.spots.places(x.get("ref")), parts=out.spots.refs(x.get("ref"))))
    out.table(f"{name}: where the heat comes from", (
        ("Heat from", "{name}"), ("Heat (W)", "{W}"), ("Pads", "{pads}"), ("Its pads (°C)", "{C}"),
        ("Hottest of them (°C)", "{hottest_C}"), ("Junction (°C)", "{junction_C}"),
        ("Junction to pads (K/W)", "{junction_K_W}")), r.get("sources"), ("name",))
    out.table(f"{name}: rails whose loss is in it", (
        ("Rail", "{name}"), ("Current (A)", "{current_A}"), ("Loss (W)", "{W}"),
        ("Copper taken at (°C)", "{copper_at_C}")), r.get("rails"))
    out.table(f"{name}: the hottest parts, by their pads", (("Part", "{ref}"), ("At (°C)", "{C}")), r.get("parts"),
              ("ref",))


CROSSES = {"split": "crosses a split", "gap": "crosses a gap", "off": "runs off the plane",
           "via": "changes layer with no return path close by"}


def _crossing(f):
    """What a net does where: "+5V crosses a gap on F.Cu"."""
    layer = _say(f.get("layer"))
    return f"{_say(f.get('net'))} {CROSSES.get(f.get('kind'), _say(f.get('kind')))} " \
           f"{'from' if ' to ' in layer else 'on'} {layer}"


def _returns(record, out):
    r = record.get("returns") or {}
    if not out.whole(r, ("ok", "over"), "The return paths could not be screened"):
        return
    most, layers = r.get("max_listed"), r.get("layers") or []
    found = [{**f, "it": CROSSES.get(f.get("kind"), _say(f.get("kind")))} for f in r.get("findings") or []]
    judged = out.limits("Return paths", r, (("Places listed", "listed", "", "max_listed", ""),))
    over = any(row.state == "fail" for row in judged)
    out.table("Places to look at", (
        ("#", "{n}"), ("Net", "{net}"), ("Layer", "{layer}"), ("It", "{it}: {what}"), ("No plane for (mm)", "{run_mm}"),
        ("Way round (mm)", "{way_mm}"), ("Nearest return path (mm)", "{far_mm}"), ("At (mm)", "{x}, {y}"),
        ("Accepted", "{accepted}")), found, ("",),
        lambda f: "ok" if f.get("accepted") else "fail" if over else "warn")
    out.table("What was screened", (
        ("Layer", "{layer}"), ("Its planes are on", "{planes}"), ("Track screened (mm)", "{track_mm}"),
        ("No plane under (mm)", "{off_mm}")), layers)
    out.table("What was taken as a plane", (("Layer", "{layer}"), ("Net", "{net}"), ("Pieces", "{pieces}"),
                                            ("Area (mm²)", "{mm2}")), r.get("planes"))
    counts = [f"{CROSSES.get(kind, kind)}: {_say(n)}" for kind, n in (r.get("counts") or {}).items()]
    out.facts("How it was screened", {**r, "counts": counts}, (
        ("Places by what they are", "{counts}"),
        ("Places accepted in the settings", "{accepted}"), ("Track screened", "{track_mm} mm"),
        ("Of it with no plane under or over it", "{off_mm} mm"),
        ("Layer changes that need a return path", "{layer_changes.judged}"),
        ("Distance to the nearest one",
         "{layer_changes.median_mm} mm at the median, {layer_changes.worst_mm} mm at worst"),
        ("A pour is a plane from", "{settings.plane_mm2} mm²"),
        ("A gap is listed from", "a way round it of {settings.min_way_mm} mm"),
        ("A run off the plane is listed from", "{settings.min_run_mm} mm"),
        ("A layer change is listed from", "{settings.via_reach_mm} mm to the nearest return path")))
    out.note(r.get("notes"))
    out.nothing = "No limit is set, so this is a list and not a result." if layers else "No track was screened."
    if layers and most is not None:
        out.limited.append("the places")
    for plot, x in zip(r.get("plots") or [], layers):
        out.pictures[plot] = f"Return paths on {_say(x.get('layer'))}"
    alike = {}
    for f in found if over else ():
        if not f.get("accepted"):
            alike.setdefault(_crossing(f), []).append(f)
    for what, some in alike.items():                    # what a net does on a layer, the worst place first
        why = _fill("no plane for {run_mm} mm|, the way round is {way_mm} mm", some[0])
        why = why or _fill("the nearest one is {far_mm} mm away", some[0]) or _say(some[0].get("what"))
        out.faults.append(Fault(
            what, why + (f" at the worst of {len(some)} places" if len(some) > 1 else "")
            + f"; {_places(r.get('listed'))} listed, limit {_say(most)}",
            text=_sentence(some[0].get("what")),
            advice="Keep the plane whole under the track, or give the return current a via close by. A net that is "
                   "right as it is can be named under [returns] accept in the physics settings.",
            places=out.spots.places(*some), nets=out.spots.nets(some[0])))


RULES = {"B1": "inside the board", "B2": "outer layer, bare, up to 3050 m", "B3": "outer layer, bare, above 3050 m",
         "B4": "outer layer, under solder mask", "A5": "outer layer, conformal coating",
         "A6": "at a pad, bare, up to 3050 m", "A7": "at a pad, conformal coating"}
HIDDEN = "kicad-physics lists only the tightest place of two nets for each layer and rule. Others that are too close " \
         "may be hidden behind it, even behind an accepted one."


def _between(x):
    """The two nets and the rule of a place that is too close: "GND to VIN on B.Cu (B4)"."""
    return _fill("{a} to {b} on {layer} ({rule})", {**x, "a": x.get("a") or BARE, "b": x.get("b") or BARE})


def _clearance(record, out):
    r = record.get("clearance") or {}
    if not out.whole(r, ("ok", "under"), "The clearances could not be measured"):
        return

    def words(x, a="a", b="b"):
        """A place with what its rows need: the names of its nets, what lies there and what its rule means."""
        return {**x, "nets": [x.get(a), x.get(b)], "a": x.get(a) or BARE, "b": x.get(b) or BARE,
                "is": " to ".join(map(_say, x.get("between") or [])) + _fill(", both of {same_part}", x),
                "why": f"{_say(x.get('rule'))}, {RULES.get(x.get('rule'), 'a rule this version does not know')}"}

    nets = []
    for x in r.get("nets") or []:
        near = words(x["closest"], "to", "to") if x.get("closest") else None
        nets.append({**x, "near": near, "nets": near and near["nets"],
                     "call": _fill("to {b}: {is}", near) if near else _fill("none within {looked_mm} mm", x),
                     "result": "ok" if x.get("status") == "ok" else f"too close in {_places(x.get('under'))}"})
    out.table("Nets with a voltage", (
        ("Net", "{net}"), ("Voltage (V)", "{volts}"), ("Closest copper at another voltage", "{call}"),
        ("Apart by (V)", "{near.volts}"), ("Spacing (mm)", "{near.mm}"), ("Needs (mm)", "{near.need_mm}"),
        ("Rule", "{near.why}"), ("Layer", "{near.layer}"), ("At (mm)", "{near.x}, {near.y}"), ("Result", "{result}")),
        nets, ("near", "near.between"), lambda x: "ok" if x.get("status") == "ok" else "fail")
    places = [words(x) for x in r.get("findings") or []]
    out.table("Places that are too close", (
        ("#", "{n}"), ("Between", "{a} and {b}"), ("Apart by (V)", "{volts}"), ("Layer", "{layer}"), ("It is", "{is}"),
        ("Spacing (mm)", "{mm}"), ("Needs (mm)", "{need_mm}"), ("Margin (mm)", "{margin_mm}"), ("Rule", "{why}"),
        ("At (mm)", "{x}, {y}"), ("Accepted", "{accepted}")), places, ("", "between"),
        lambda x: "ok" if x.get("accepted") else "fail")
    out.facts("How it was measured", {**r, "rules_from": _prose(_look(r, "settings.rules_from"))}, (
        ("Measured against", "{standard}"), ("Places that are too close", "{listed}"),
        ("Places accepted in the settings", "{accepted}"),
        ("Tracks and pours are under solder mask", "{settings.coated}"),
        ("The assembled board has a conformal coating", "{settings.conformal}"),
        ("The board is used up to", "{settings.altitude_m} m"),
        ("Rules for KiCad are written above", "{settings.rules_above_mm} mm, {rules_from}")))
    out.note(r.get("notes"))
    out.pictures[r.get("plot")] = "The nets with a voltage, and what is too close to them"
    if nets:
        out.limited.append("the nets")
    out.note([HIDDEN] if places else [])
    for x in places:
        if not x.get("accepted"):
            between, at = x.get("between") or [], out.spots.place(x)
            out.faults.append(Fault(
                _between(x), _fill("{mm} mm, {need_mm} mm needed for {volts} V", x),
                key=f"at {at.x:.0f} {at.y:.0f}" if at else "",
                text=f"{_fill('It is {is}. The rule is {why}.', x)} {HIDDEN}",
                advice="Move the copper apart. Where both are pads of one part, take a part with more room between "
                       "them, or name it under [clearance] accept in the physics settings.",
                places=[at] if at else [], parts=out.spots.refs(between), pins=out.spots.named(between),
                nets=out.spots.nets(x)))


def _impedance(record, out):
    lines = []
    for x in record.get("impedance") or []:
        x = {**x, "bare": "no plane" if x.get("rows") and x.get("ohm") is None else None}
        target, aim = x.get("target_ohm"), _fill("{target_ohm} Ω within {tolerance_pct} %", x)
        if target is None:
            target = aim = NO_LIMIT if x.get("status") != "error" else None
        lines.append({**x, "target": target, "aim": aim,
                      "track": out.spots.track(out.spots.nets(x)),
                      "tracks": {"single": "a single track", "pair": "a pair"}.get(x.get("kind"), x.get("kind")),
                      "each": [f"{_say(net)} {_say(mm)} mm" for net, mm in (x.get("net_mm") or {}).items()],
                      "over": [_fill("{ohm} Ω|{bare}|, target {target_ohm} Ω; {off_mm} mm is off target, {allowed_mm} "
                                     "mm allowed", x)]})
    out.things(LINE, lines, _line)


def _line(name, x, out):
    """The cross-sections a line has on its way, the longest first. Where they are is not in the record, so none of them
    leads to the board."""
    rows, limited, missed = [], x.get("target_ohm") is not None, x.get("status") == "over"
    for r in x.get("rows") or []:
        planes = [_fill("{layer} ({net}) {mm} mm {side}", p) for p in r.get("planes") or []]
        pours = r.get("pour_mm") or []                  # on the two sides of the track, None where there is none
        sides = sorted({mm for mm in pours if mm is not None})
        rows.append({**r, "plane": planes or "none",
                     "pour": f"{_say(sides[0])} on one side" if sides and None in pours else _say(sides, "and"),
                     "gap": "apart" if x.get("kind") == "pair" and r.get("gap_mm") is None else r.get("gap_mm"),
                     "ohm": r.get("why") or "no plane" if r.get("ohm") is None else r["ohm"]})
    out.table(f"{name}: its cross-sections", (
        ("#", "{n}"), ("Layer", "{layer}"), ("Its plane", "{plane}"), ("Width (mm)", "{width_mm}"),
        ("Gap (mm)", "{gap}"), ("Pour beside it (mm)", "{pour}"), ("Length (mm)", "{length_mm}"),
        ("Impedance (Ω)", "{ohm}"), ("Off target (%)", "{off_pct:+}"), ("Effective permittivity", "{er_eff}"),
        ("Delay (ps/mm)", "{ps_mm}")), rows, (),
        lambda r: "" if not limited else "ok" if r.get("on_target") else "fail" if missed else "warn")


def _keepouts(record, out):
    out.things(KEEPOUT, [{**x, "looked_at": [layer.get("layer") for layer in x.get("layers") or []]}
                         for x in record.get("keepouts") or []], _keepout)


def _keepout(name, x, out):
    """The copper in a keep-out, layer by layer and net by net."""
    rows, at = [], out.spots.place(x.get("box"))
    for layer in x.get("layers") or []:
        for c in layer.get("copper") or [{"what": "nothing"}]:
            rows.append({**layer, **c, "whose": c.get("net") or (BARE if "mm2" in c else None),
                         "at": at and Place(at.x, at.y, _say(layer.get("layer")))})
    out.table(f"{name}: the copper in it", (
        ("Layer", "{layer}"), ("Copper inside (mm²)", "{copper_mm2}"), ("Net", "{whose}"), ("Of it (mm²)", "{mm2}"),
        ("What", "{what}"), ("Nearest copper outside (mm)", "{nearest_mm}")), rows, ("at", "what"),
        lambda r: "ok" if not r.get("copper_mm2") else "fail" if x.get("status") == "over" else "")


# In the order of `kicad-physics status`
CHECKS = {"selftest": ("Self-test of the board reader", _selftest), "loops": ("Loop inductance", _loops),
          "rails": ("Supply rails", _rails), "thermal": ("Heat", _thermal), "returns": ("Return paths", _returns),
          "impedance": ("Impedance", _impedance), "clearance": ("Clearance by voltage", _clearance),
          "keepout": ("Keep-outs", _keepouts)}
WAS = (("was_L_nH", "nH"), ("was_M_nH", "nH"), ("was_drop_mV", "mV"), ("was_hottest_C", "°C"),
       ("was_rise_K", "K over the air"), ("was_ohm", "Ω"), ("was_copper_mm2", "mm²"), ("was_status", ""))


def _since(since, out):
    """What has moved since the record before this one: things by their names, places by their nets and layer."""
    moved, words = [], {"newly_split": "in pieces now", "no_longer_split": "in one piece now"}
    for key, things in since.items():
        kind = "coupling " if key.startswith("couplings") else ""       # they stand beside the loops
        for x in things if isinstance(things, list) else ():
            if isinstance(x, str):
                moved.append({"what": kind + x, "change": words.get(key, "not set up any more")})
            elif x.get("change") != "same":
                times = f", {_say(x['count'])} times" if _above(x.get("count"), 1) else ""
                what = _say(x["name"]) if "name" in x else _between(x) if "a" in x else _crossing(x) + times
                moved.append({
                    "what": kind + what, "change": key if key in ("new", "gone") else x.get("change"),
                    "was": [f"{_say(STATUS.get(str(x[was]), x[was]))} {unit}".strip()
                            for was, unit in WAS if x.get(was) is not None]})
    title = f"Moved since the record of {when(since.get('record'))}"
    title += "" if since.get("was_listed") is None else f", which listed {_places(since['was_listed'])}"
    title += ", made from another state of the board" if since.get("board_changed") else ""
    out.table(title, (("What", "{what}"), ("Change", "{change}"), ("It was", "{was}")),
              moved or [{"what": "all results", "change": "nothing has moved", "was": "the same"}])


# ---------------------------------------------------------------- the circuits of kicad-spice
RUNS = {"op": "DC operating point", "ac": "small-signal sweep", "tran": "transient run", "noise": "noise analysis"}
MEASURES = {"v": "voltage", "peak_db": "peak gain", "peak_hz": "frequency of the peak", "gain_db": "gain",
            "phase_deg": "phase", "f_low": "low corner", "f_high": "high corner", "max": "highest", "min": "lowest",
            "pp": "peak to peak", "mean": "mean", "rms": "RMS", "final": "final value", "onoise_rms": "output noise",
            "inoise_rms": "input-referred noise"}
KNOWN = {"name", "type", "checks", "voltages", "onoise_rms", "inoise_rms", "contributors", "placeholder_share", "error"}
CHANGED = {"the schematic": "a sheet", "the sidecar": "the SPICE settings", "the models": "the SPICE models"}


def _circuit(record, out):
    out.guessed, left, models = (record.get(key) or {} for key in ("placeholders", "left_out", "models"))
    before = record.get("since") or {}
    if not record.get("analyses"):
        out.nothing = "It has no analysis, so nothing was simulated."
    for run in _apart(record.get("analyses") or []):
        _run(run, record.get("parts") or [], out)
    out.table("Parts with a model of their own", (("Part", "{ref}"), ("Model", "{model}"), ("Guessed", "{why}")),
              [{"ref": ref, "model": models.get(ref), "why": out.guessed.get(ref, "no")}
               for ref in {**models, **out.guessed}],
              ("ref",), lambda x: "warn" if x["ref"] in out.guessed else "")
    out.table("Parts left out of the simulation", (("Part", "{ref}"), ("Because", "{why}")),
              [{"ref": ref, "why": why} for ref, why in left.items()], ("ref",),
              lambda x: "warn" if x["why"] == "no model" else "")
    out.facts("The circuit", {**record, "before": before and when(before.get("record")),
                              "changed": [CHANGED.get(what, what) for what in before.get("changed") or []]}, (
        ("Parts in the simulation", "{parts}"),
        ("Nets left open, because their other parts are not in it", "{boundary}"),
        ("Simulated with", "{simulator}"), ("Netlist made by KiCad", "{netlist_tool}"),
        ("The record before this one", "{before}"), ("Results that have moved since", "{since.moved}"),
        ("Changed since that record", "{changed}")))
    out.note(f"The model of {ref} is guessed: {why}" for ref, why in out.guessed.items())
    out.note(f"{ref} is left out of the simulation, because it has no model."
             for ref, why in left.items() if why == "no model")
    if models and not record.get("models_sha256"):
        out.note(["The record has no checksum of its models, so a change of one would not be noticed."])


def _run(a, refs, out):
    """The tables of one analysis, and a fault for each limit it misses. refs: the parts of the circuit."""
    name = _say(a.get("name"))
    title = f"{name}: {RUNS.get(a.get('type'), 'a kind of analysis this version does not know')}"
    out.pictures[_slug(name) + ".png"] = name
    if a.get("error"):
        lines = [line.strip() for line in _prose(a["error"]).splitlines() if line.strip()]
        lines = lines[1:] or lines                  # the first one only says that the run did not finish
        out.tables.append(Table(title, ["It did not finish"], [Row([line], "fail") for line in lines]))
        out.faults.append(Fault(name, f"did not finish ({lines[0].rstrip(':')})", "error", text=" ".join(lines)))
        return
    checks = a.get("checks") or []
    probed = [c.get("probe") for c in checks]
    checks = checks + [{"probe": probe, "measure": "v", "unit": "V", "value": v}
                       for probe, v in (a.get("voltages") or {}).items() if probe not in probed]
    if checks:
        out.tables.append(Table(title, ["Probe", "What", "Value", "Limit", "Result", "Since the last record"],
                                [_check(c, name, out) for c in checks]))
    else:
        out.note([f"The analysis {name} ran, but its settings ask for no value of it."])
    parts = []
    for x in a.get("contributors") or []:
        part, share = _say(x.get("part")), _real(x.get("share"))
        ref = part if part in refs else next(               # U3A is a unit of U3
            (r for r in refs if part.startswith(r) and part[len(r):].isalpha()), part)
        parts.append({**x, "ref": ref, "noise": _amount(_real(x.get("onoise_rms")), "V rms"),
                      "percent": None if share is None else 100 * share})
    out.table(f"{name}: where the noise comes from", (
        ("Part", "{part}"), ("Output noise", "{noise}"), ("Share of its power (%)", "{percent}")), parts, ("ref",),
        lambda x: "warn" if x["ref"] in out.guessed else "")
    if a.get("placeholder_share"):
        out.note([f"{_say(100 * a['placeholder_share'])} % of the noise power in {name} comes from parts with guessed "
                  f"models."])
    for key, value in a.items():                    # what a newer kicad-spice may add
        if key not in KNOWN:
            things = value if isinstance(value, list) and all(isinstance(x, dict) for x in value) else [{key: value}]
            heads = list(dict.fromkeys(k for x in things for k in x))
            out.tables.append(Table(f"{name}: {key.replace('_', ' ')}", [k.replace("_", " ") for k in heads], [
                Row([_prose(_say(x.get(k))) or NONE for k in heads], parts=out.spots.refs(*x.values()))
                for x in things]))


def _check(c, name, out):
    """The row of one value of an analysis, and a fault if it misses its limit."""
    what = MEASURES.get(c.get("measure"), _say(c.get("measure")))
    what += _fill(" at {at:Hz}", c) + _fill(" from {from} s", c) + _fill(" to {to} s", c)
    value, unit, low, high = _real(c.get("value")), str(c.get("unit") or ""), _real(c.get("min")), _real(c.get("max"))
    ends = [x for x in (low, high) if x is not None]
    shown = "not found in the run" if value is None else _near(value, unit, ends)
    most = max(map(abs, ends), default=0)           # it gives both ends their unit, 0.9 V to 1.1 V, but not 1 Hz to 1 MHz
    limit = " to ".join(f"{_say(x)} {unit}" if unit in ("dB", "°") else
                        _amount(x, unit, 10, None if 999 * abs(x) < most else most) for x in ends) or NO_LIMIT
    if len(ends) == 1:
        limit = f"at {'most' if low is None else 'least'} {limit}"
    place, pins, nets = out.spots.probe(c.get("probe"))
    parts = [ref for ref, _ in pins]
    if ends:
        out.limited.append(what)
    side = "not found" if value is None else "too low" if _above(low, value) else "too high" if _above(value, high) else ""
    if ends and (side or c.get("passed") is not True):
        result, state = "limit not met", "fail"
        out.faults.append(Fault(f"{what}{_fill(' at {probe}', c)} in {name}", f"{shown}, limit {limit}", key=side,
                                advice="Change the circuit, or correct the limit in the SPICE settings if it is wrong.",
                                places=[place] if place else [], parts=parts, pins=pins, nets=nets))
    else:
        result, state = ("ok", "ok") if ends else (BLIND, "warn") if value is None else ("measured", "")
    return Row([_say(c.get("probe")), what, shown, limit, result, _say(c.get("since"))], state, place, parts, nets)


def _amount(value, unit, digits=3, like=None):
    """A value of a circuit as kicad-spice writes it: "6.8 kHz", "-0.06 dB", "1.62 µV rms"."""
    if value is None:
        return NONE
    if unit in ("dB", "°"):
        return f"{value:z.{digits - 1}f} {unit}"
    return _human(value, unit.removesuffix(" rms"), digits, like) + (" rms" if unit.endswith(" rms") else "")


def _near(value, unit, limits):
    """The same, with as many digits as it takes to see on which side of its limits the value is."""
    for digits in range(3, 16):
        shown = round(value, digits - 1) if unit in ("dB", "°") else float(f"{value:.{digits}g}")
        if all((shown < x, shown > x) == (value < x, value > x) for x in limits):
            break
    return _amount(value, unit, digits)


# ---------------------------------------------------------------- what the settings say, and the record does not
# What they leave out or change: what was judged is then not all that the board or the schematic has
ASIDE = {"nets": "Only these nets were screened", "ignore": "These nets were not screened",
         "values": "Simulated with these values instead of those of the schematic",
         "fit": "Simulated as fitted, even if the schematic marks them DNP",
         "parasitic": "Simulated with layout parasitics in series, as they were at that run"}
THINGS = {"loops": ("loop", "coupling"), "rails": ("rail", "sense"), "thermal": ("heat",), "impedance": ("line",),
          "keepout": ("keepout",)}          # the tables that give a check of kicad-physics its things


def _given(given, out):
    """A table of the settings of a check, or of a circuit and each of its runs."""
    rows = []
    for run in (given, *(given.get("analysis") or [])) if isinstance(given, dict) else ():
        name = "" if run is given else _say(run.get("name") or run.get("type"))
        for key, value in run.items():
            if key in ("name", "type", "analysis", "checks", "probes"):
                continue
            aside = bool(value) and key in ASIDE
            rows.append({"what": f"{name}: {key}" if name else key, "value": _prose(_say(value)), "aside": aside})
            if aside:
                out.note([f"{ASIDE[key]}: {_say(value)}"], name)
    out.table("Its settings", (("Setting", "{what}"), ("Value", "{value}")), rows, (),
              lambda x: "warn" if x["aside"] else "")


def _unsaid(study, record, out):
    """What the settings ask for and the record does not name: the parts of a circuit whose model is open, and what
    was left out when kicad-physics was told to write the record of only a part, as with --rail 5V --out DIR."""
    named = [*(record.get("parts") or []), *(record.get("left_out") or [])]
    parts = [ref for ref in out.spots.chosen(study.given) if ref not in named]
    if parts:
        out.note([f"The record does not say what became of {listed(parts, 12)}, which its settings choose. The model of "
                  f"a part can leave it open, and that can be a guess."])
    done = [str(x.get("name")).strip() for things in record.values() if isinstance(things, list)
            for x in things if isinstance(x, dict)]
    for x in (x for table in THINGS.get(study.name, ()) for x in study.given.get(table) or []):
        if x.get("name") and str(x["name"]).strip() not in done:
            out.faults.append(Fault(_say(x["name"]), "never run, although it is set up", "error",
                                    text="The record has only a part of what is set up."))


# ---------------------------------------------------------------- the models of kicad-spice, for its checksum of them
KINDS = ("opamp", "short", "res", "cap", "ind", "open", "subckt")
PSPICE = re.compile(r"(?im)\bPARAMS:|\bVALUE\s*=\s*\{|\bT_ABS\s*=|\bLIMIT\s*\(|^\s*\.FUNC\b")


def _models(cfg, folder):
    """({name: its text}, {name: the file that is not here}, [why one cannot be used]) of the models that the settings of
    kicad-spice give, as its checksum counts them (models_hash in its study.py). If one cannot be used, kicad-spice stops."""
    tables, texts, away, lost, wrong = [], {}, {}, [], []
    for library in cfg.get("libraries") or []:
        path = folder / library / "models.toml"
        try:
            tables.append((tomllib.loads(_text(path, folder)).get("models") or {}, path.parent))
        except FileNotFoundError:
            tables.append((None, path.parent))
        except (*DAMAGED, OSError) as e:
            wrong.append(f"the library {library}: {_why(e)}")
    for models, base in [*tables, (cfg.get("models") or {}, folder)]:
        if models is None:                              # it may have a model of any name, also of one from before it
            lost.append(_last(base))
            away = dict.fromkeys([*texts, *away, None], f"from the library {' or '.join(lost)}")
            continue
        for name, spec in models.items():
            texts.pop(name, None)                       # a later one takes the place of an earlier one
            away.pop(name, None)
            try:
                texts[name] = _model(spec, base)
            except FileNotFoundError as e:
                away[name] = _last(e.filename)
            except (*DAMAGED, OSError) as e:
                wrong.append(f"the model {name}: {_why(e)}")
    return texts, away, wrong


def _model(spec, folder):
    """The text of one model and its parameters. A ValueError or an OSError where kicad-spice cannot use it either."""
    kind = spec.get("kind", "subckt")
    pins = spec.get("units") or ([spec["pins"]] if "pins" in spec else None)
    if kind not in KINDS:
        raise ValueError(f"its kind is {kind}, which is not one of {', '.join(KINDS)}")
    if pins is None and kind in ("opamp", "subckt"):
        raise ValueError("it gives no pins")
    params = sorted((k, v) for k, v in spec.items()
                    if k not in ("kind", "units", "pins", "file", "name", "spice", "dialect", "placeholder"))
    if kind != "subckt":
        units = [[str(p) for p in unit] for unit in pins or ([] if kind == "open" else [[1, 2]])]
        return f"{kind} {params} {units}{params}"
    if "spice" not in spec and "file" not in spec:
        raise ValueError("it has neither a file nor a text")
    text = spec["spice"].strip() + "\n" if "spice" in spec else _text(folder / spec["file"], folder, "replace")
    dialect = spec.get("dialect") or ("pspice" if PSPICE.search(text) else "spice")
    if dialect not in ("spice", "pspice"):
        raise ValueError(f"its dialect is {dialect}, which is not spice or pspice")
    if dialect == "pspice":
        text = _noiseless(text)
    names = [n.lower() for n in re.findall(r"^\s*\.subckt\s+(\S+)", text, re.I | re.M)]
    if (spec.get("name") or (names[0] if len(names) == 1 else "")).lower() not in names:
        raise ValueError("it does not say which .subckt of its file it is")
    return f"{text}{params}"


def _text(path, folder, errors="strict"):
    """The text of a file that is named in a file of this folder."""
    if foreign(path, folder):
        raise OSError(0, "it lies on another computer than the project", str(path))
    return read_text(path, errors)


def _noiseless(text):
    """kicad-spice gives resistors that make no noise the word ngspice needs for it, before it makes its checksum."""
    quiet = {m.lower() for m in re.findall(r"(?im)^\s*\.model\s+(\S+)\s+RES\b[^\n]*T_ABS\s*=\s*-273", text)}
    if not quiet:
        return text
    lines = re.compile(r"(?im)^(\s*R\S*\s+\S+\s+\S+\s+(" + "|".join(map(re.escape, quiet)) + r")\s+\S+[^\n]*?)\s*$")
    return lines.sub(lambda m: m[1] if "noisy" in m[1].lower() else m[1] + " noisy=0", text)


# ---------------------------------------------------------------- the studies of a project
def read(project, board=None, schematic=None):
    """The studies of a project as [Study], in the order of the tools' own lists. board and schematic are what pcb.read
    and schematic.read gave; the studies of one that is None are left out. A record that the settings do not ask for any
    more is left out as well and named in project.warnings, unless it is up to date and passed."""
    found = []
    for tool, studies_of, design in ((PHYSICS, _physics, board), (SPICE, _spice, schematic)):
        try:
            found += studies_of(project, design) if design else []
        except OSError as e:                # its settings, or the folder of its records, cannot be opened
            found.append(_unreadable(tool, _why(e), "Files"))
    return found


def settings(project):
    """The files with the settings of the studies of a project, as far as it has them."""
    physics = project.board and _physics_settings(project.board)
    spice = project.schematic and project.schematic.with_suffix(".spice.toml")
    return [p for p in (physics, spice) if p and p.is_file()]


def _physics_settings(board):
    """The settings of kicad-physics beside a board, also with their older name, or None."""
    return next((p for p in map(board.with_suffix, (".physics.toml", ".loops.toml")) if p.is_file()), None)


def _physics(project, board):
    folder, path = board.path.with_suffix(".physics"), _physics_settings(board.path)
    if not path and not folder.is_dir():
        return []
    cfg, broken = _settings(path)
    # kicad-physics reads [rails] as well as [[rail]], but no [loops]
    _misnamed(cfg, path, [x for some in THINGS.values() for x in some], CHECKS.keys() - {"loops"}, project)
    spots = Spots(board=board)
    wanted = {"selftest": True, "loops": cfg.get("loop"), "rails": cfg.get("rail") or cfg.get("sense"),
              "thermal": cfg.get("heat"), "returns": "returns" in cfg, "impedance": cfg.get("line"),
              "clearance": "clearance" in cfg, "keepout": cfg.get("keepout")}

    def inputs(record):
        was = _look(record, "board.sha256")
        return [("the board", was, was if was == board.sha256 else sha256(board.path, was)),
                _sidecar(record, path, "physics")], []

    studies = [_unreadable(PHYSICS, broken)] if broken else []
    for check, (title, reader) in CHECKS.items():
        if wanted[check] or (folder / check).is_dir():
            study = Study(PHYSICS, check, title, "missing", again=f'{PHYSICS} {check} "{board.path.name}"', given=cfg)
            _load(study, folder / check, reader, spots, inputs, board.path.name)
            _keep(study, wanted[check] or broken, studies, project)
    for record in sorted(folder.glob("*/summary.json")):
        name, of = record.parent.name, _check_of(record)
        if name not in CHECKS and of in CHECKS:
            project.warnings.append(f"the record {name} of {PHYSICS} is not in this review: it is a copy of a record "
                                    f"of the check {of}")
        elif name not in CHECKS:                            # one that a newer kicad-physics may add
            studies.append(Study(PHYSICS, name, name, "unreadable", record=record, sha256=sha256(record) if of else "",
                                 reason="This version of kicad-review does not know this check of kicad-physics."))
    return studies


def _check_of(record):
    """The check that a record of kicad-physics names; None if it cannot be read."""
    try:
        return str(json.loads(read_file(record))["check"])
    except (*DAMAGED, OSError):
        return None


def _spice(project, schematic):
    folder, path = schematic.path.with_suffix(".spice"), schematic.path.with_suffix(".spice.toml")
    for file in dict.fromkeys(sheet.file for sheet in schematic.sheets if sheet.file):
        own = (schematic.path.parent / file).with_suffix(".spice.toml")
        if own != path and own.is_file():
            project.warnings.append(f"{own.name} is not in this review, because it is about the sheet {file} alone: "
                                    f"`{SPICE} status {file}` says how its circuits are")
    if not path.is_file() and not folder.is_dir():
        return []
    cfg, broken = _settings(path)
    _misnamed(cfg, path, ("circuit", "libraries"), ("models",), project)
    spots = Spots(schematic=schematic)
    names, slugs, models, away, wrong = [], [], {}, {}, []
    try:
        models, away, wrong = _models(cfg, path.parent)
        names = [c.get("name") or "circuit" for c in cfg.get("circuit") or []]
        slugs = [_slug(name) for name in names]
    except DAMAGED as e:
        wrong.append(_why(e))
    if wrong and not broken:
        broken = f"{path.name} cannot be used: {'; '.join(dict.fromkeys(wrong))}"

    def inputs(record):
        names, was = sorted(set((record.get("models") or {}).values())), record.get("models_sha256")
        now = hashlib.sha256("".join(sorted(models.get(n, "gone") for n in names)).encode()).hexdigest()
        now = now if was and cfg else was                                   # without settings nobody knows
        files = {away.get(n, None if n in models else away.get(None)) for n in names if now != was} - {None}
        sheets = _look(record, "schematic.sha256")
        return [("a sheet", sheets, sheets if sheets in schematic.alike else schematic.sha256),
                _sidecar(record, path, "SPICE"), ("the SPICE models", was, was if files else now)], sorted(files)

    studies, again = [_unreadable(SPICE, broken)] if broken else [], f'{SPICE} run "{schematic.path.name}"'
    for n, (name, slug) in enumerate(zip(names, slugs)):
        # Circuits whose names are alike have one folder, and the last one that ran has its record in it
        others = [x for x in names[:n] if x != name] + names[n + 1:]
        alike = slugs[:n].count(slug)
        study = Study(SPICE, f"{slug}.{alike + 1}" if alike else slug, name, "missing")
        study.given = cfg["circuit"][n]
        study.again = f'{again} --circuit "{name}"' if study.given.get("name") else again
        _load(study, folder / slug, _circuit, spots, inputs, schematic.path.name, others)
        studies.append(study)
    for left in sorted(folder.glob("*")):
        if left.is_dir() and left.name not in slugs:
            study = Study(SPICE, left.name, left.name, "missing", again=again)
            _load(study, left, _circuit, spots, inputs, schematic.path.name)
            _keep(study, broken or not path.is_file(), studies, project)
    return studies


def _sidecar(record, path, what):
    """(what, its checksum when a record was made, its checksum now) of the file with the settings of a tool."""
    was = _look(record, "sidecar.sha256")
    return f"the {what} settings", was, sha256(path, was) if path and path.is_file() else None


def _slug(name):
    """The name of the folder of a circuit and of the picture of an analysis, as kicad-spice makes it."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "circuit"


def _settings(path):
    """(the settings in a file, "") or ({}, why they cannot be read). The tools are as strict."""
    if not path or not path.is_file():
        return {}, ""
    try:
        text = read_text(path)
        if text.startswith("\ufeff"):
            return {}, f"{path.name} starts with a byte order mark: save it as UTF-8 without one"
        return tomllib.loads(text), ""
    except (ValueError, RecursionError) as e:
        return {}, f"{path.name} cannot be read as TOML: {_why(e)}"


def _misnamed(cfg, path, lists, tables, project):
    """Name the tables of the settings that belong to no study. The two tools pass over them without a word."""
    for name, x in cfg.items():
        if isinstance(x, (list, dict)) and name not in (lists if isinstance(x, list) else tables):
            shown = f"[[{name}]]" if isinstance(x, list) else f"[{name}]"
            project.warnings.append(f"{path.name} has the table {shown}, which belongs to no study that is known here, so "
                                    f"nothing in it was looked at: is its name right?")


def _unreadable(tool, why, what="Settings"):
    return Study(tool, "settings", f"{what} of {tool}", "unreadable", reason=_end(why))


def _keep(study, wanted, studies, project):
    if wanted or study.state in ("passed", "measured") and not study.stale:
        studies.append(study)
    else:
        project.warnings.append(f"the record {study.name} of {study.tool} is not in this review: its settings do not "
                                f"ask for it any more, and it is out of date or did not pass")


def _expected(study):
    """Why there is a study although it has no record."""
    return "every board needs it" if (study.tool, study.name) == (PHYSICS, "selftest") else "it is set up"


def _load(study, folder, reader, spots, inputs, file, others=()):
    """Read the record in a folder into its study, which is "missing" before. inputs(record): [(what the record was made
    from, its checksum then, its checksum now), ...], the design first, and the files that are not here to be compared.
    file: the name of the design's file. others: the names of the other circuits: a record of one of them is not shown as
    this one's."""
    path = folder / "summary.json"
    never = f"{_expected(study).capitalize()}, and it was never run"
    if not folder.is_dir():
        study.reason = f"{never}."
        return
    try:
        data = read_file(path)
        record = json.loads(data.decode("utf-8"))
        made_from, study.away = inputs(record)
        changed = [(what, now) for what, was, now in made_from if was != now]
        study.models = {what: now for what, _, now in made_from}.get("the SPICE models") or ""
        of = str(_look(record, "board.file") or _look(record, "schematic.file") or file)
        if of.lower() != file.lower() and made_from[0][1] != made_from[0][2]:
            study.reason = f"{never}: the record in its folder was made from {of}."
            return
        if record.get("circuit") in others:
            study.reason = (f"{never}: the record in its folder is of another circuit with the name "
                            f"{_say(record['circuit'])}. Give one of the two another name.")
            return
        study.record, study.sha256 = path, hashlib.sha256(data).hexdigest()
        study.stale = [what for what, _ in changed]
        study.now = hashlib.sha256("".join(str(now) for _, now in changed).encode()).hexdigest()[:8]
        _judge(study, record, reader, spots)
    except FileNotFoundError:
        study.state, study.reason = "error", "Its last run did not finish: there is no summary.json in its folder."
    except (*DAMAGED, OSError) as e:
        study.record, study.state, study.stale = path, "unreadable", []
        study.reason = f"Its record cannot be read: {_end(_why(e))}"


def _judge(study, record, reader, spots):
    """Fill a study with what its record says, and say whether it passed."""
    check = study.name if study.tool == PHYSICS else "spice"
    if record.get("check", check) != check:
        raise ValueError(f"it is a record of the check {_say(record['check'])}")
    out = Reading(spots)
    reader(record, out)
    if not (out.tables or out.faults):
        raise ValueError("it holds no results")
    if not any("settings" in what for what in study.stale):
        _given(study.given.get(check) if study.tool == PHYSICS else study.given, out)
    if not study.stale:
        _unsaid(study, record, out)
        out.note([f"{_sentence(not_here(study))} {_away(study)}"] if study.away else [])
    for key, since in {**record, "selftest_since": _look(record, "selftest.since")}.items():
        if key.endswith("_since") and since:
            _since(since, out)
    out.facts("How it was solved", {"solver": _prose(record.get("solver"))}, (("Solver", "{solver}"),))
    if (_real(record.get("schema")) or 0) > SCHEMA:
        study.state, study.newer = "unreadable", f"schema {_say(record['schema'])}"
        study.reason = f"Its record is of a newer form ({study.newer}) than this version of kicad-review knows " \
                       f"(schema {SCHEMA}), so something in it may be missing here."
    elif out.faults:
        study.state = "error" if all(f.state == "error" for f in out.faults) else "failed"
        study.reason = _end(f"{out.faults[0].what}: {out.faults[0].why}" if len(out.faults) == 1 else
                            f"{len(out.faults)} results did not pass: {listed([f.what for f in out.faults])}")
    elif record.get("status") != "ok":
        study.state = "failed"
        study.reason = f"Its record has the result {_say(record.get('status'))} and does not say why."
    elif out.limited:
        study.state = "passed"
        out.note([f"No limit is set for {listed(out.free)}."] if out.free else [])
    else:
        study.state, study.reason = "measured", out.nothing
    study.made, study.version = str(record.get("generated") or ""), str(_look(record, "tool.version") or "")
    study.tables, study.faults, study.guessed = out.tables, out.faults, out.guessed
    study.notes = [f"{listed([*names])}: {note}" if any(names) else note for note, names in out.notes.items()]
    pictures = sorted(study.record.parent.glob("*.png"), key=lambda p: [
        int(x) if x.isdecimal() else x for x in re.split(r"(\d+)", p.name)])
    study.pictures = [(out.pictures.get(p.name) or p.stem.replace("_", " "), p) for p in pictures]


# ---------------------------------------------------------------- what is wrong with them
def not_here(study):
    """What cannot be compared with the record of a study, because it is not on this computer."""
    return f"its SPICE model {study.away[0]} is not here" if len(study.away) == 1 else \
        f"its SPICE models {listed(study.away)} are not here"


def _away(study):
    it = "it has" if len(study.away) == 1 else "they have"
    return f"Nobody can tell here whether {it} changed since. The sheets and the settings have not."


def findings(studies, parts):
    """The findings of the studies that read() gave. parts: the parts of the design, which a finding names by number."""
    numbers, out = {}, []
    for n, part in enumerate(parts):
        numbers.setdefault(part.ref, n)
    for s in studies:
        check = s.name if s.tool == PHYSICS else f"spice-{s.name}"
        for rule, group, name, severity, fault in _wrong(s, check):
            out.append(Finding(
                f"study-{check}-{_id(name)}", "study", rule, group, severity,
                f"{fault.what}: {fault.why}", fault.text, fault.advice, fault.places,
                [numbers[ref] for ref in fault.parts if ref in numbers],
                [(numbers[ref], pin) for ref, pin in fault.pins if ref in numbers], fault.nets, study=(s.tool, s.name)))
    return out


def _id(name):
    """A name as a part of the id of a finding. "/U7D-" and "/U7D" are two nets, so a sign at its end stays."""
    return re.sub(r"[^\w.+/~-]+", "-", re.sub(r"[()]", "", name).strip())


def _wrong(s, check):
    """(rule, group, name for the id, severity, Fault) of all that is wrong with a study."""
    update = "Use a newer kicad-review."
    run = f"Run: {s.again}" if s.again else update if s.record else "Correct the file."
    if s.state == "missing":
        yield "missing", "Study that was never run", "never-run", "high", Fault(
            s.title, f"never run, although {_expected(s)}", text=s.reason, advice=run)
    elif s.state == "unreadable":
        yield "unreadable", "Study that cannot be read", "unreadable", "high", Fault(
            s.title, f"its record is of a newer form ({s.newer})" if s.newer else "cannot be read", text=s.reason,
            advice=update if s.newer else run)
    elif s.state == "measured":
        yield "measured", "Study without a limit", "no-limits", "low", Fault(
            s.title, "measured only, nothing was judged", text=s.reason,
            advice="Set limits in its settings that can be judged, if it is to say whether the design is right.")
    elif s.state != "passed" and not s.faults:
        yield "error", "Study without a result", "error", "high", Fault(
            s.title, "did not finish" if s.state == "error" else "did not pass", text=s.reason, advice=run)
    if s.stale:
        yield "stale", "Study out of date", f"out-of-date-{s.now}", "high", Fault(
            s.title, f"out of date, since {' and '.join(s.stale)} changed", advice=run)
    elif s.away:
        yield "no-model", "Study with a SPICE model that is not here", f"not here {' '.join(s.away)}", "medium", Fault(
            s.title, f"{'passed, but ' if s.state == 'passed' else ''}{not_here(s)}", text=_away(s),
            advice="Review the design on a computer that has the file, or accept this.")
    if s.guessed:
        refs = ", ".join(s.guessed)
        yield "guessed", "Study with guessed models", f"guessed models of {refs}", "medium", Fault(
            s.title, f"{'passed with ' if s.state == 'passed' else ''}guessed models of {refs}",
            text=" ".join(f"{ref}: {_sentence(why)}" for ref, why in s.guessed.items()),
            advice="Get the maker's model of each part, and name it in the SPICE settings.", parts=list(s.guessed))
    for fault in s.faults:
        if fault.state == "open":
            fault = replace(fault, advice="Route the net on the board, or correct the pads in the physics settings.")
        elif fault.state == "error":
            fault = replace(fault, advice=f"Correct what it says, then run it again: {s.again}")
        yield check, s.title, f"{fault.what} {fault.key} {fault.state}", "high", fault
