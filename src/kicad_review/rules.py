"""KiCad's own checks as findings: the reports of its design rules (DRC) and of its electrical rules (ERC).

KiCad names the items of a violation by their ids, so each of them is found again on the board or on a sheet. That gives
the part, the pin, the net and the layer, and a better place. In a report `pos` is only where an item starts, so a pad
that is too close to the edge of the board is reported at a corner of the board. The place of a finding is where the
real shapes of its items come closest.

What a reader of these reports must know (KiCad 9, 10 and 11):

- KiCad 9 writes the places of ERC 100 times too small.
- KiCad 9 and 10 list the ERC violations of all sheets under the root sheet, and those of a file that is used several
  times only once. KiCad 11 lists each under its own sheet.
- KiCad 11 says where a DRC violation is, with a `pos` and a `layer` of its own. The layer has the board's name for it.
- For a violation inside a zone (a narrow neck, an island) KiCad 9 and 10 only give a corner of the whole zone.
- KiCad 9 does not list the rules that are switched off.
- KiCad stops after 199 violations of one kind (after 499 missing connections or clearances) and does not say so.
- If the value of a part differs, KiCad 9 and 10 give its reference and the board's value in place of the two values.
- A part that is missing on the board is only named in the text: the violation has no item.
- KiCad writes its words in the language of its windows. The keys stay English, and names stand in the same brackets.
- What has no id in its file, such as the board itself, gets a new one each time a report is made. So do the teardrops of
  a board that KiCad 10 or 11 has saved, because these make them anew.
- Of the pads, vias and tracks that end at one point a missing connection names any, each time another one (KiCad 9, 10).
- A report that was made without --schematic-parity looks like one that found no difference.
- A report that was made without --all-track-errors names only the first error of each track, and does not say so.
- KiCad leaves out a sheet file that it cannot read, for example because a newer KiCad has saved it. It lists the sheet
  as if nothing were wrong on it, and calls the parts that are drawn there "extra footprints" of the board.
"""
import datetime
import hashlib
import heapq
import itertools
import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from . import curves
from .copied.kicad_physics.board import in_polygon
from .copied.kicad_physics.sexpr import findall, parse
from .errors import ReviewError
from .findings import part_place, pin_place, side_layer, unique_ids
from .model import Finding, Place
from .project import read_file, read_text
from .schematic import ELEVEN, TEN, _setting
from .text import joins_nothing, many, readable, short, unescape

REPORTS = {     # kind: (its name, the key that only its reports have, how to make one)
    "drc": ("DRC", "violations", "kicad-cli pcb drc --format json --severity-all --schematic-parity --all-track-errors "
                                 "-o drc.json"),
    "erc": ("ERC", "sheets", "kicad-cli sch erc --format json --severity-all -o erc.json"),
}
UNITS = {"mm": 1.0, "in": 25.4, "mils": 0.0254}
# What a report holds, as KiCad 9, 10 and 11 write it: the keys of a table with their kinds, "?" for a key that may be
# left out, and a list with what each of its entries is.
PLACE = {"x": float, "y": float}
ENTRIES = [{"type": str, "severity": str, "description": str, "excluded?": bool, "comment?": str, "pos?": PLACE,
            "layer?": str, "items": [{"uuid?": str, "description?": str, "pos?": PLACE}]}]
HEAD = {"source": str, "kicad_version": str, "coordinate_units": str, "included_severities": [str],
        "ignored_checks?": [{"key": str, "description?": str}]}
CONTENT = {"drc": {**HEAD, "violations": ENTRIES, "unconnected_items": ENTRIES, "schematic_parity": ENTRIES},
           "erc": {**HEAD, "sheets": [{"path": str, "uuid_path": str, "violations": ENTRIES}]}}
NEWEST = {"9.0": TEN, "10.0": ELEVEN}   # the newest sheet file that a KiCad can read
LIMIT, LIMITS = 199, {"clearance": 499, "unconnected_items": 499}       # KiCad stops after so many of one kind
AHEAD = 300                     # seconds: the clocks of two computers may differ by so much
CLOSE = 1.0                     # mm: two items that are further apart get a place each
SAME = 1e-6                     # mm: so far apart is not apart
ENDS = "pad", "via", "track"    # what has an end that others are joined to, the one that says most first

# KiCad's name for each kind of violation, as in its settings. A kind that is not here is named by its key.
NAMES = dict(line.split(" ", 1) for line in """
shorting_items Items shorting two nets
tracks_crossing Tracks crossing
clearance Clearance violation
creepage Creepage violation
via_dangling Via is not connected or connected on only one layer
track_dangling Track has unconnected end
starved_thermal Thermal relief connection to zone incomplete
copper_edge_clearance Board edge clearance violation
copper_outside_board Copper outside board outline
hole_clearance Hole clearance violation
hole_to_hole Drilled hole too close to other hole
holes_co_located Drilled holes co-located
drill_out_of_range Hole size out of range
microvia_drill_out_of_range Microvia hole size out of range
hole_aspect_ratio Hole too deep for its diameter
missing_courtyard Footprint has no courtyard defined
malformed_courtyard Footprint has malformed courtyard
invalid_outline Board has malformed outline
solder_mask_bridge Solder mask aperture bridges items with different nets
connection_width Copper connection too narrow
track_on_post_machined_layer Track connected to post-machined or backdrilled layer
track_not_centered_on_via Track endpoint not centered on via
footprint_symbol_mismatch Footprint attributes don't match symbol
footprint_symbol_field_mismatch Footprint field does not match symbol field
footprint_filters_mismatch Footprint doesn't match symbol's footprint filters
footprint_type_mismatch Footprint component type doesn't match footprint pads
footprint_scaled_with_pads Footprint with pads is scaled
net_conflict Pad net doesn't match schematic
unconnected_items Missing connection between items
length_out_of_range Track length out of range
skew_out_of_range Skew between tracks out of range
too_many_vias Too many or too few vias on a connection
diff_pair_gap_out_of_range Differential pair gap out of range
diff_pair_uncoupled_length_too_long Differential uncoupled length too long
silk_overlap Silkscreen clearance
silk_over_copper Silkscreen clipped by solder mask
silk_edge_clearance Silkscreen clipped by board edge
text_height Text height out of range
text_thickness Text thickness out of range
line_width Line width out of range
nonmirrored_text_on_back_layer Non-mirrored text on back layer
text_on_edge_cuts Text or graphic on Edge.Cuts layer
zones_intersect Copper zones intersect
isolated_copper Isolated copper fill
footprint Footprint is not valid
padstack Padstack is questionable
padstack_invalid Padstack is not valid
pth_inside_courtyard PTH inside courtyard
npth_inside_courtyard NPTH inside courtyard
item_on_disabled_layer Item on a disabled copper layer
unresolved_variable Unresolved text variable
lib_footprint_issues Footprint not found in libraries
lib_footprint_mismatch Footprint doesn't match copy in library
through_hole_pad_without_hole Through hole pad has no hole
generic_warning Warning
generic_error Error
pin_not_driven Input pin not driven by any Output pins
power_pin_not_driven Input Power pin not driven by any Output Power pins
no_connect_connected A pin with a "no connection" flag is connected
no_connect_dangling Unconnected "no connection" flag
label_dangling Label not connected
global_label_dangling Global label not connected anywhere else in the schematic
isolated_pin_label Label connected to only one pin
single_global_label Global label only appears once in the schematic
same_local_global_label Local and global labels have same name
same_local_global_power Local and global power symbols have same name
wire_dangling Wires not connected to anything
endpoint_off_grid Symbol pin or wire end off connection grid
four_way_junction Four connection points are joined together
label_multiple_wires Label connects more than one wire
duplicate_reference Duplicate reference designators
pin_to_pin Conflict problem between pins
unit_value_mismatch Units of same symbol have different values
different_unit_footprint Different footprint assigned in another unit of the symbol
different_unit_net Different net assigned to a shared pin in another unit of the symbol
duplicate_sheet_names Duplicate sheet names within a given sheet
hier_label_mismatch Mismatch between hierarchical labels and sheet pins
multiple_net_names More than one name given to this bus or net
bus_definition_conflict Conflict between bus alias definitions across schematic sheets
bus_to_bus_conflict Buses are graphically connected but share no bus members
bus_to_net_conflict Invalid connection between bus and net items
net_not_bus_member Net is graphically connected to a bus but not a bus member
ground_pin_not_ground Ground pin not connected to ground net
unannotated Symbol is not annotated
simulation_model_issue SPICE model issue
similar_labels Labels are similar
similar_power Power pins are similar
similar_label_and_power Power pin and label are similar
lib_symbol_issues Library symbol issue
lib_symbol_mismatch Symbol doesn't match copy in library
footprint_link_issues Footprint link issue
footprint_filter Assigned footprint doesn't match footprint filters
extra_units Symbol has more units than are defined
missing_unit Symbol has units that are not placed
missing_input_pin Symbol has input pins that are not placed
missing_bidi_pin Symbol has bidirectional pins that are not placed
missing_power_pin Symbol has power input pins that are not placed
duplicate_pins Duplicate pins with different nets
wired_implicit_power Wired hidden power input pin also connects globally by name
""".strip().splitlines())

# What is wrong with a and b, for the title of a finding. Any other kind: its name, then its items.
TITLES = {
    "shorting_items": "{a} is shorted to {b}",
    "tracks_crossing": "{a} crosses {b}",
    "clearance": "{a} too close to {b}",
    "creepage": "{a} too close to {b} along the surface",
    "copper_edge_clearance": "{a} too close to {b}",
    "hole_clearance": "copper too close to a hole, {a} and {b}",
    "hole_to_hole": "{a} and {b} are drilled too close to each other",
    "holes_co_located": "{a} and {b} are drilled in the same place",
    "courtyards_overlap": "{a} and {b} overlap",
    "solder_mask_bridge": "{a} and {b} in one opening of the solder mask",
    "silk_overlap": "{a} too close to {b}",
    "silk_over_copper": "{a} cut by the mask opening of {b}",
    "silk_edge_clearance": "{a} cut by {b}",
    "unconnected_items": "{net}: no connection from {a} to {b}",
    "track_dangling": "{a} has a loose end",
    "via_dangling": "{a} joins nothing, or only on one layer",
    "starved_thermal": "{a} has too few spokes to {b}",
    "pin_not_connected": "{a} is not connected",
    "pin_not_driven": "{net} has an input that nothing drives: {a}",
    "power_pin_not_driven": "{net} has power inputs, but no power output",
    "wire_dangling": "{a} joins nothing",
    "unconnected_wire_endpoint": "{a} has a loose end",
    "label_dangling": "{a} joins nothing",
}
ADVICE = {"power_pin_not_driven": "If the power comes from a connector or a battery, put a PWR_FLAG on the net to tell "
                                  "KiCad so.",
          "pin_not_driven": "If this is a resistor, a capacitor or a connector, its symbol has the wrong type of pin: "
                            "make the pin passive in the symbol editor."}
HOLES = {"hole_clearance", "hole_to_hole", "holes_co_located", "drill_out_of_range", "microvia_drill_out_of_range"}
UPDATE = "If the schematic is right, run Tools > Update PCB from Schematic in KiCad's board editor."
NO_PAD = "The footprint may be the wrong one. Choose one with a pad for this pin, then run Tools > Update PCB from " \
         "Schematic in KiCad's board editor."
ONLY_THERE = "Draw it in the schematic too. If it is meant to be on the board alone, tick \"Not in schematic\" in the " \
             "properties of its footprint."
LOOSE_WIRES = {"unconnected_wire_endpoint", "wire_dangling"}
SPOTS = {"connection_width", "isolated_copper", "copper_sliver"}        # of a zone, which may have several of them
BY_NAME = {"items_not_allowed", "assertion_failure"}    # KiCad's text names the rule or area that does not allow it
MEASURED = {"courtyards_overlap", "copper_edge_clearance", "solder_mask_bridge"}       # here, if KiCad gives no value
USUALLY_OFF = set("""
missing_courtyard track_not_centered_on_via tuning_profile_track_geometries footprint_filters_mismatch
footprint_type_mismatch pth_inside_courtyard npth_inside_courtyard
single_global_label four_way_junction simulation_model_issue footprint_filter
""".split())                    # in every new project
ON_SINCE_10 = {"pth_inside_courtyard", "npth_inside_courtyard"}     # in every new project of KiCad 10 and 11
# The Pin Conflicts Map of a new project: may two kinds of pins be joined? 0: yes, 1: a warning, 2: an error.
PINS = ("input", "output", "bidirectional", "tri-state", "passive", "free", "unspecified", "power input", "power output",
        "open collector", "open emitter", "unconnected")
PIN_MAP = ("000000100002", "020100102222", "000000101012", "010000112112", "000000100002", "000000000002",
           "111110111112", "000100100002", "021200102222", "020100102002", "021100102002", "222222222222")
# What no board can do without. A project that switches one of these rules off would pass whatever it finds.
VITAL = {"unconnected_items": "missing connections", "missing_footprint": "parts that are not on the board",
         "net_conflict": "pads on another net than in the schematic", "shorting_items": "short circuits",
         "tracks_crossing": "tracks that cross", "clearance": "copper that is too close to other copper"}
ALWAYS_HIGH = {"unconnected_items", "shorting_items", "tracks_crossing", "missing_footprint"}   # even if only a warning
# The kinds of violations that a constraint of a custom rule leads to, where KiCad gives them another name.
ABOUT = {"hole_size": "drill_out_of_range microvia_drill_out_of_range", "edge_clearance": "copper_edge_clearance",
         "courtyard_clearance": "courtyards_overlap", "silk_clearance": "silk_overlap silk_over_copper silk_edge_clearance",
         "physical_clearance": "clearance", "physical_hole_clearance": "hole_clearance", "disallow": "items_not_allowed",
         "assertion": "assertion_failure", "length": "length_out_of_range", "skew": "skew_out_of_range",
         "via_count": "too_many_vias", "text_thickness": "text_thickness line_width"}
LIBRARY = {"lib_footprint_issues", "lib_footprint_mismatch", "lib_symbol_issues", "lib_symbol_mismatch",
           "footprint_link_issues"}
WITH_PATHS = LIBRARY | {"simulation_model_issue"}       # KiCad's text names a file of the computer


# ---------------------------------------------------------------- a report
def load(path, kind):
    """The report of a file that KiCad wrote. kind: "drc" or "erc". A ReviewError if it is not one."""
    path, (name, key, command) = Path(path), REPORTS[kind]
    again = f"make one with `{command} {'board.kicad_pcb' if kind == 'drc' else 'schematic.kicad_sch'}`"
    try:
        data = read_file(path)
    except OSError as e:
        raise ReviewError(f"the {name} report {path} cannot be read: {e.strerror}") from None
    if re.search(rb"Drc report|ERC report", data[:200]):
        raise ReviewError(f"{path.name} is a report as text, and only JSON can be read: {again}")
    try:
        report = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise ReviewError(f"{path.name} is damaged or not a report of KiCad's {name}: {again}") from None
    other, (other_name, other_key, _) = next((k, v) for k, v in REPORTS.items() if k != kind)
    if isinstance(report, dict) and key not in report and other_key in report:
        raise ReviewError(f"{path.name} is a report of KiCad's {other_name}, not of its {name}: give it with --{other}")
    whole = _holds(report, CONTENT[kind]) and re.match(r"\d+\.\d", report["kicad_version"])
    if not whole or report.get("sheets") == []:
        raise ReviewError(f"{path.name} is damaged or not a report of KiCad's {name}: {again}")
    if int(report["kicad_version"].split(".")[0]) < 9:
        raise ReviewError(f"{path.name} is of KiCad {report['kicad_version']}, which is too old: make one with KiCad "
                          f"9, 10 or 11")
    if report["coordinate_units"] not in UNITS:
        raise ReviewError(f"{path.name} gives its places in {report['coordinate_units']!r}, which is not known: "
                          f"make it with --units mm")
    return report


def _holds(x, content):
    """Is a value of a report what CONTENT says?"""
    if isinstance(content, list):
        return isinstance(x, list) and all(_holds(one, content[0]) for one in x)
    if isinstance(content, dict):
        keys = {key.strip("?"): kind for key, kind in content.items()}
        return isinstance(x, dict) and all(_holds(x[key], kind) if key in x else f"{key}?" in content
                                           for key, kind in keys.items())
    return type(x) in (int, float) and abs(x) < 1e6 if content is float else isinstance(x, content)


def items(report, kind):
    """All entries of a report as KiCad wrote them."""
    if kind == "erc":
        return [v for sheet in report["sheets"] for v in sheet["violations"]]
    return [*report["violations"], *report["unconnected_items"], *report["schematic_parity"]]


def fits(report, file, kind, also=()):
    """"" if a report is of a file as it is now and leaves nothing out, else why not. The settings of the project count
    too: its limits and severities. also: other files that the report depends on, such as the sheets below and the
    board's own rules. A ReviewError if it is the report of another file."""
    name, source = REPORTS[kind][0], report["source"].replace("\\", "/").rsplit("/", 1)[-1]
    if source.casefold() != file.name.casefold():
        raise ReviewError(f"the {name} report is of {source or 'an unknown file'}, not of {file.name}")
    if not {"error", "warning"} <= {*report["included_severities"]}:
        return "it leaves out errors or warnings: make it with --severity-all"
    try:
        times = _times(report)
        moment, said = min(times), f"{datetime.datetime.fromtimestamp(min(times)):%Y-%m-%d %H:%M}"
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return "it does not say when it was made"
    if moment > time.time() + AHEAD:
        return f"it is from {said}, which is still to come: was it made in another time zone?"
    if min(times[:2]) > moment + AHEAD:         # whatever its clock time means
        return f"it says {report['date'][:16].replace('T', ' ')}, which is later than its file: was it made in another " \
               "time zone?"
    made = f"it is from {said}" if len(times) == 1 else \
        f"it may be from {said}, as KiCad does not write its time zone"
    for f in (file, file.with_suffix(".kicad_pro"), *also):
        changed = f.stat().st_mtime if f.is_file() else 0
        if int(changed) > moment:
            return f"{made}, and {f.name} was changed after that, " \
                   f"{datetime.datetime.fromtimestamp(changed):%Y-%m-%d %H:%M}"
    return ""


def _times(report):
    """When a report was made, in seconds: one time if that is sure, else three that are possible: what its clock time
    means here, what it means in UTC, and the time of its file. KiCad 10 and 11 do not write their time zone. It is the
    one here or, in KiCad's own container, UTC. A file that is as KiCad wrote it tells which: its time (report["written"])
    is that of the report. That of a copy is later, and a file out of a ZIP file has one in whole seconds, which can be
    hours off."""
    made, written = datetime.datetime.fromisoformat(report["date"]), report.get("written")
    if made.tzinfo or not written:
        return [made.timestamp()]
    both = [made.timestamp(), made.replace(tzinfo=datetime.timezone.utc).timestamp()]
    return [x for x in both if written % 1 and abs(written - x) < 5][:1] or [*both, written]


def summary(report, kind):
    """The report in a few words: "2 errors, 14 warnings, 3 excluded in KiCad". Board against schematic has its own line."""
    some = items({**report, "schematic_parity": []}, kind)
    left = ["warning" if v["severity"] == "warning" else "error" for v in some if not v.get("excluded")]
    counts = [(left.count(s), s) for s in ("error", "warning")]
    text = ", ".join(many(n, s) for n, s in counts if n) or "no violations"
    if len(left) < len(some):
        text += f", {len(some) - len(left)} excluded in KiCad"
    if "exclusion" not in report["included_severities"]:
        text += "; what was excluded in KiCad is not in it"
    cut = _cut_short(report) if kind == "drc" else {}
    if cut:
        text += f"; KiCad stopped counting, so there may be more of: {', '.join(map(_group, cut))}"
    return text


def _cut_short(report):
    """{kind: how many are listed} of the violations of which KiCad has not listed all. It counts in several threads, so
    there can be one or two more than its limit."""
    some = Counter(v["type"] for v in items(report, "drc"))
    return {rule: n for rule, n in some.items() if n >= LIMITS.get(rule, LIMIT)}


def switched_off(report, settings=None, kind="drc", usual=False):
    """The names of the rules that were not checked because this project has switched them off or, if `usual`, because
    they are off in every new project."""
    always = USUALLY_OFF if report.get("kicad_version", "9").startswith("9") else USUALLY_OFF - ON_SINCE_10
    return [name for rule, name in _off(report, settings, kind).items() if (rule in always) == usual]


def not_looked_for(report, settings=None, own_rules=None):
    """The findings for what no board can do without and this project has switched off. own_rules: its .kicad_dru."""
    some = [(f"DRC-off-{rule}", f"KiCad does not look for {VITAL[rule]}: this project has switched that off",
             f'Board Setup > Violation Severity has "{name}" on Ignore',
             "Set it to Error and check again. If it is off on purpose, accept this finding with the reason.")
            for rule, name in _off(report, settings, "drc").items() if rule in VITAL]
    return [Finding(name, "drc", "off", "Important rule that is switched off", "high", *words)
            for name, *words in [*some, *_may_touch(report, settings, own_rules)]]


def _may_touch(report, settings, own_rules):
    """(id, title, text, advice) of each custom rule and each net class that lets two nets touch: where their clearance
    is 0, or a rule ignores or excludes it, neither short circuits nor tracks that cross are an error of KiCad's."""
    some = custom(own_rules)
    if some is None:
        yield ("DRC-off-custom_rules", f"{own_rules.name} cannot be read, so nobody knows what its rules switch off",
               "It is damaged: its brackets do not match.",
               "Board Setup > Custom Rules, Check Rule Syntax says where the mistake is. Repair it and check again.")
    for name, said in some or []:
        limit = said.get("constraint clearance")                            # "min 0.2mm"
        if limit is None or not lets_pass(said, report) and not re.search(r"\bmin (-|[0.]+(?![\d.]))", limit):
            continue
        where = f" where {said['condition']}" if "condition" in said else ""
        yield (_id("drc", "off-clearance", [], f"{name} {said}"),
               f'KiCad lets short circuits pass{where}: the custom rule "{name}" allows them',
               f"{own_rules.name} says: {'; '.join(map(': '.join, said.items()))}",
               "An antenna or a net tie may need such a rule. If its condition fits nothing else, accept this finding with "
               "the reason. Otherwise give the rule a clearance above 0 and the severity error.")
    version = int(report["kicad_version"].split(".")[0])
    least = _setting(settings, "board", "design_settings", "rules", "min_clearance")
    if version == 9 or isinstance(least, (int, float)) and least > 0:       # KiCad 9 takes 0.2 mm for a class with 0
        return
    classes = _setting(settings, "net_settings", "classes")
    for c in classes if isinstance(classes, list) else []:
        name, clearance = _setting(c, "name"), _setting(c, "clearance")
        if clearance is None and name == "Default" and version == 10:       # KiCad 11 takes 0.2 mm then
            clearance = 0
        if isinstance(clearance, (int, float)) and clearance <= 0:
            yield (_id("drc", "off-clearance", [], f"net class {name}"),
                   f"KiCad does not look for short circuits between nets of the class {name}: its clearance is 0",
                   "The minimum clearance of the board is 0 too.",
                   "Give the class a clearance in Board Setup > Net Classes, or the board a minimum clearance in Board "
                   "Setup > Constraints, and check again. If it is so on purpose, accept this finding with the reason.")


def custom(file):
    """[(name, {"constraint clearance": "min 0.2mm", "condition": "...", ...})] of the rules in a .kicad_dru, None if it
    cannot be read."""
    text = re.sub(r"^\s*#.*", "", read_text(file, "replace"), flags=re.M) if file else ""

    def clause(x):
        n = 2 if x[0] == "constraint" else 1
        return flat(x[:n]), flat(x[n:])

    try:
        some = [rule for rule in findall(parse(f"({text})"), "rule") if any(isinstance(x, list) for x in rule[2:])]
        return [(flat(name), dict(clause(x) for x in parts if isinstance(x, list) and x)) for _, name, *parts in some]
    except (ValueError, RecursionError):
        return None


def lets_pass(said, report):
    """Does a custom rule let everything pass that it is about? What one with the severity exclusion finds counts as
    accepted in KiCad 10 and 11, and as an error in KiCad 9."""
    return said.get("severity") == "ignore" or \
        said.get("severity") == "exclusion" and not report["kicad_version"].startswith("9.")


def may_be_joined(settings):
    """The kinds of pins that this project lets be joined and a new one does not, the worst first: "output with output"."""
    rows = _setting(settings, "erc", "pin_map")
    if not _holds(rows, [[int]]):
        return []
    some = [(-int(usual), a, b) for a, (row, its) in enumerate(zip(rows, PIN_MAP))
            for b, (now, usual) in enumerate(zip(row[:a + 1], its)) if not now and usual != "0"]
    return [f"{PINS[b]} with {PINS[a]}" for _, a, b in sorted(some)]


def flat(x):
    """The words of an item in a file, whatever is in it."""
    return x if isinstance(x, str) else " ".join(map(flat, x))


def _off(report, settings, kind):
    """{rule: its name} of the rules that are switched off. KiCad 9 does not list them in its reports: then they come
    from the project's settings (the .kicad_pro as a dict)."""
    if "ignored_checks" in report:
        return {x["key"]: x.get("description") or _group(x["key"]) for x in report["ignored_checks"]}
    keys = ("board", "design_settings") if kind == "drc" else ("erc",)
    severities = _setting(settings, *keys, "rule_severities")
    return {rule: _group(rule) for rule, severity in severities.items() if severity == "ignore"} \
        if isinstance(severities, dict) else {}


def _group(rule):
    return NAMES.get(rule) or rule.replace("_", " ").replace("-", " ").capitalize()


# ---------------------------------------------------------------- what DRC and ERC have in common
@dataclass
class _Item:
    """An item of a violation: the object of the board or the sheet with its id, else only KiCad's words and place."""
    text: str = ""          # KiCad's words
    x: float = 0.0          # KiCad's place, mm
    y: float = 0.0
    kind: str = ""          # footprint, pad, track, via, zone, drawn, drawing or text; symbol, power (a power symbol or
                            # its pin), pin, wire, label or box
    thing: object = None
    part: int = -1          # the number of the part it belongs to
    ref: str = ""           # what that is called
    layer: str = ""         # the name the board gives to its layer
    sheet: int = -1
    uuid: str = ""          # its id in the file, "" if none lasts. Of a pin: that of its symbol, its number, name and type
    dnp: bool = False       # a part, or a pin of one on a sheet, that is not fitted

    @property
    def net(self):
        return getattr(self.thing, "net", "")


def _id(source, rule, found, more=""):
    """The id of a finding, made from its rule, the ids of its items and what else tells it from others, such as its
    severity: who accepted a warning has not accepted an error, and who accepted that two parts are in the same place
    because one of them is not fitted has not accepted it for two that are. What has no id in the file, such as the board
    itself, gets a new one from KiCad on every run: its net or its name, and its place, stand for it."""
    its = sorted((i.uuid or f"{i.net or i.text} {i.x:.1f} {i.y:.1f}") + " not fitted" * i.dnp for i in found)
    seed = "\n".join([rule, *its, more]).encode("utf-8", "replace")
    return f"{source.upper()}-{rule}-{hashlib.sha256(seed).hexdigest()[:8]}"


def _finding(v, source, found, places, unit, more=""):
    # a track that lies in a zone of another net is a short circuit too: KiCad calls it a clearance of 0
    short = v["type"] in ALWAYS_HIGH or v["type"] == "clearance" and ": 0 mm" in _values(v["description"], unit)
    severity = "medium" if v["severity"] == "warning" and not short else "high"
    f = Finding(_id(source, v["type"], found, f"{severity} {more}{_told(v)}"), source, v["type"], _group(v["type"]),
                severity, _title(v, found, unit),
                ". ".join([_plain(v), *(i.get("description", "") for i in v["items"])]), places=places)
    f.parts = list(dict.fromkeys(i.part for i in found if i.part >= 0))
    f.pins = list(dict.fromkeys((i.part, i.thing.number) for i in found
                                if i.kind in ("pad", "pin") and i.part >= 0 and i.thing.number))
    f.nets = list(dict.fromkeys(i.net for i in found if i.net))
    f.advice = ADVICE.get(v["type"], "")
    if v["type"] in LIBRARY:
        f.advice = "KiCad compares with the libraries of the computer that made the report. That one of them is not " \
                   "there or is newer says nothing about the project itself."
        if v["type"].endswith("mismatch"):
            f.advice += " It does not say what differs, so a decision also holds when that changes."
    if v.get("excluded"):
        f.status = "accepted"
        f.decision = {"decision": "accept", "reason": v.get("comment") or "no reason given", "by": "excluded in KiCad",
                      "date": "", "said": ""}
    return f


def tell_apart(findings):
    """Give those with the same id, such as two narrow necks of one zone or two parts with one reference, an id of their
    own. Their places and the numbers in their texts go into it, and not only a count: a decision about one of them must
    not go over to another one when it is gone."""
    same = Counter(f.id for f in findings)
    for f in findings:
        if same[f.id] > 1 or f.rule in SPOTS:
            spot = [(p.sheet, p.layer, round(p.x, 1), round(p.y, 1)) for p in f.places], re.findall(r"\d+", f.text)
            digits = hashlib.sha256(f"{f.id} {spot}".encode()).hexdigest()[:8]
            f.id = f"{re.sub('-[0-9a-f]{8}$', '', f.id)}-{digits}"
    unique_ids(findings)


def _told(v):
    """What only KiCad's text says and the id of a finding needs: the rule or area that does not allow an item, the units
    of a part that are not placed, or the text of an error that somebody has drawn. KiCad's own words are left out: they
    are in the language of its windows."""
    if v["type"].startswith("generic"):
        return v["description"]
    return "".join(re.findall(r"'.*'" if v["type"] in BY_NAME else r"\[ .* \]", v["description"]))


def _plain(v):
    """KiCad's words for a violation without the folders of the computer that made the report."""
    text = v["description"].rstrip(".")
    return re.sub(r"(?<![\w}])([A-Za-z]:)?[/\\].*[/\\]", "", text) if v["type"] in WITH_PATHS else text


def _title(v, found, unit):
    """What is wrong and where: "Track of GND too close to pad 3 of U5 (SDA): 0.12 mm, needs 0.2 mm"."""
    nets = {i.net for i in found if i.net}
    say = _say(nets)

    def named(i):
        """With what its name alone does not say: the net of a pad that is too close to another net, and that a part is
        not fitted. A decision ends when that changes."""
        name = _name(i, say)
        tell = len(nets) > 1 and i.kind in ("pad", "zone", "drawn") and not joins_nothing(i.net)
        return called(name, say(i.net) if tell and not name.endswith(f" of {say(i.net)}") else "", i.dnp)

    names = [named(i) for i in found if i.text != "PCB"]                    # so KiCad calls the whole board
    values, said = _values(v["description"], unit), _plain(v).split("\n")[0]
    title, net = TITLES.get(v["type"], ""), next((short(i.net) for i in found if not joins_nothing(i.net)), "")
    if title and len(names) >= (2 if "{b}" in title else 1) and (net or "{net}" not in title):
        words = title.format(a=names[0], b=names[-1], net=net)
    else:
        words = (said.split(" (")[0] if values else said) + (f": {' and '.join(names[:3])}" if names else "")
    if not title.startswith("{net}"):                   # the name of a net stays as it is
        words = words[:1].upper() + words[1:]
    return words + values


def _say(nets):
    """How to write these nets: /CH1/OUT and /CH2/OUT must not both be "OUT"."""
    return short if len({*map(short, nets)}) == len(nets) else readable


def _values(text, unit):
    """": 0.12 mm, needs 0.2 mm" from "(netclass 'Default' clearance 0.2000 mm; actual 0.1200 mm)", "" without that. The
    limit comes first in every language."""
    number = r"(-?\d+(?:[.,]\d+)?(?:e[+-]?\d+)?)(?: ?([a-zµ°%]+))?"
    m = re.search(rf"{number} ?[;；؛] ?(?:[^\s\d<]+ ){{0,2}}(?:< ?0|{number})", text)
    if not m:
        return ""

    def show(value, name):
        value *= unit if name in UNITS else 1
        return f"{value:.4f}".rstrip("0").rstrip(".") + (f" {'mm' if name in UNITS else name}" if name else "")

    limit, found = float(m[1].replace(",", ".")), float((m[3] or "-1").replace(",", "."))
    return (f": {show(found, m[4]) if m[3] else 'less than 0'}, "
            f"{'at most' if found > limit else 'needs'} {show(limit, m[2])}")


def _drawn(pin):
    """What the symbol says as the number of a pin: "[4,5]" for a stack, "1" if a pin map of KiCad 11 makes that pad A1.
    The electrical check of KiCad calls it so too."""
    return getattr(pin, "drawn", "") or pin.number


def _name(i, say=short):
    """An item in plain words: "pad 3 of U5", "track of GND", "the edge of the board". say: how to write a net."""
    x, of, net = i.thing, f" of {i.ref}" if i.ref else "", f" of {say(i.net)}" if i.net else ""
    if i.kind == "pad":
        return f"pad {x.number}{of}" if x.number else f"{'a hole' if x.kind == 'hole' else 'a pad'}{of}"
    if i.kind == "pin":
        return f"pin {_drawn(x)}{f' ({readable(x.name)})' if x.name not in ('', '~', x.number) else ''}{of}"
    if i.kind == "power":
        return f"the power symbol {i.ref}"
    if i.kind in ("footprint", "symbol"):
        return i.ref or f"a part without a reference ({x.value})"
    if i.kind in ("track", "via"):
        return i.kind + (net or " without a net")
    if i.kind == "zone":
        return "teardrop" + net if x.teardrop else f"zone {x.name}" if x.name else "zone" + net if net else "rule area"
    if i.kind == "drawn":
        return "drawn copper" + (of or net)
    if i.kind == "drawing":
        return "the edge of the board" if x.layer == "Edge.Cuts" else f"drawing{of} on {i.layer}"
    if i.kind == "text":
        return f"the reference{of}" if x.text == i.ref else f'text "{" ".join(x.text.split())[:40]}"{of}'
    if i.kind == "wire":
        return ("bus" if x.bus else "wire") + net
    if i.kind == "label":
        return f"{'sheet pin' if x.kind == 'pin' else 'label'} {readable(x.text)}"
    return f"sheet {readable(x.name)}" if i.kind == "box" else \
        re.sub(r"(, length| on | \[).*", "", " ".join(i.text.split()))


# ---------------------------------------------------------------- DRC
def drc(report, board, parts, schematic=None, own_rules=None):
    """The findings of a DRC report: its violations, the connections that are missing, and what differs between the
    board and the schematic (source "parity"). The schematic is only needed to show the latter on its sheets. Where
    KiCad stopped counting errors there is one more: nobody can sign off what it has not listed. A ReviewError if the
    report is of another board with the same name: then none of its items is on this one."""
    know = _Board(board, parts, UNITS[report["coordinate_units"]])
    named = {i["uuid"] for v in items(report, "drc") for i in v["items"] if i.get("uuid")}
    if len(named) > 4 and not named & {*know.by_id} and all(x.uuid for _, x in board.items()):
        raise ReviewError(f"the DRC report is of another board that is called {board.path.name} as well")
    out = [_violation(know, v) for v in [*report["violations"], *report["unconnected_items"]]]
    differ = [_parity(know, v, schematic) for v in report["schematic_parity"]]
    missing = {(f.title, f.status) for f in differ if f.rule == "missing_footprint"}
    # a part with another reference on the board is one that is missing and one too many for KiCad
    out += [f for f in differ if f.rule != "extra_footprint" or (f.title, f.status) not in missing]
    tell_apart(out)
    mixed = _mixed(own_rules)
    for rule in _cut_short(report):
        f = next((f for f in out if f.rule == rule and (f.severity == "high" or rule in VITAL or rule in mixed)), None)
        if f:
            out.append(Finding(f"{f.source.upper()}-{rule}-more", f.source, rule, f.group, "high",
                               f"{f.group}: KiCad stops after {LIMITS.get(rule, LIMIT)} of them, so there may be more", "",
                               "Repair those that are listed and check again. If they are right as they are, change "
                               "this rule or its severity in Board Setup. Whoever accepts this accepts what is not "
                               "listed."))
    return out


def _mixed(own_rules):
    """The kinds of violations to which a custom rule gives a severity of its own. Of them some can be errors and others
    warnings, so there may be errors behind the last warning that KiCad lists."""
    return {kind for _, said in custom(own_rules) or [] if said.get("severity") in ("error", "warning")
            for about, _, name in (clause.partition(" ") for clause in said) if about == "constraint"
            for kind in ABOUT.get(name, name).split()}


class _Board:
    """The items of the board by their ids, with their layers and shapes."""

    def __init__(self, board, parts, unit):
        self.board, self.parts, self.unit, self._shapes = board, parts, unit, {}
        self.titles = {x.name: x.title for x in board.layers}
        self.names = {title: name for name, title in self.titles.items()} | {name: name for name in self.titles}
        part_of = {p.footprint: n for n, p in enumerate(parts) if p.footprint >= 0}
        times = Counter(fp.ref for fp in board.footprints)
        number = {fp.ref: n for n, fp in enumerate(board.footprints) if times[fp.ref] == 1}
        self.by_id = {x.uuid: _Item(kind=kind, thing=x, uuid="" if getattr(x, "teardrop", False) else x.uuid)
                      for kind, x in board.items()}
        for n, fp in enumerate(board.footprints):
            part = part_of.get(n, -1)
            for x in (fp, *fp.pads, *fp.drawings, *fp.texts, *(board.zones[z] for z in fp.zones)):
                self.by_id[x.uuid] = replace(self.by_id[x.uuid], thing=x, part=part, ref=fp.ref,
                                             dnp=x is fp and part >= 0 and parts[part].dnp)
        for x in board.drawn:
            if x.ref in number:
                self.by_id[x.uuid] = replace(self.by_id[x.uuid], part=part_of.get(number[x.ref], -1), ref=x.ref)
        self.by_id.pop("", None)
        self.joining = {}                               # {net: its tracks, vias and pads}
        for kind, x in board.items():
            if kind in ENDS:
                self.joining.setdefault(x.net, []).append(_Item(kind=kind, thing=x, uuid=x.uuid))

    def items(self, v):
        """The items of a violation. A zone and the edge of the board come last: what is too close to them says more."""
        def rank(i):
            return 2 if i.kind == "drawing" and i.thing.layer == "Edge.Cuts" else int(i.kind == "zone")

        out = []
        for i in v["items"]:
            text, at = i.get("description", ""), i.get("pos") or {}
            x, y = at.get("x", 0) * self.unit, at.get("y", 0) * self.unit
            its = self.by_id.get(i.get("uuid")) or self._teardrop(text, x, y)
            layer = getattr(its.thing, "layer", "")
            out.append(replace(its, text=text, x=x, y=y, layer=self.titles.get(layer, layer)))
        if v["type"] == "unconnected_items" and len(out) == 2:
            out = self._ends(*out)
        return sorted(out, key=rank)

    def _teardrop(self, text, x, y):
        """The teardrop that KiCad has made anew here: that of the same net and layer at this place. If there is none, an
        item that is not known."""
        def gap(z):
            return min(math.dist(p, (x, y)) for p in z.outline)

        some = [z for z in self.board.zones if z.teardrop and z.outline and f"[{unescape(z.net)}]" in text and
                any(self.titles.get(layer, layer) in text for layer in z.layers) and gap(z) < CLOSE]
        return _Item(kind="zone", thing=min(some, key=gap)) if some else _Item()

    def _ends(self, a, b):
        """The same two ends of a missing connection, whichever KiCad names: of all that end at the same point the pad, else
        the via, else the track with the first id."""
        def points(i):
            x = i.thing
            return [x.points[0], x.points[-1]] if i.kind == "track" else [(x.x, x.y) if i.kind in ENDS else (i.x, i.y)]

        def order(i):
            return (*ENDS, i.kind).index(i.kind), i.uuid, i.x, i.y

        def first(i, at):
            some = [x for x in self.joining.get(i.net, ()) if i.kind in ENDS and x.uuid and
                    min(math.dist(at, p) for p in points(x)) < .001 and self.shared(x, i)]
            return self.by_id[min(some, key=order).uuid] if some else i

        p, q = min(itertools.product(points(a), points(b)), key=lambda both: (round(math.dist(*both), 4), both))
        return sorted((first(a, p), first(b, q)), key=order)

    def layers(self, i):
        """The layers an item is on, a zone those where something is poured."""
        x, copper = i.thing, self.board.copper
        if i.kind == "via":
            return copper[copper.index(x.top):copper.index(x.bottom) + 1] if {x.top, x.bottom} <= {*copper} else copper
        if i.kind == "footprint":
            return [side_layer(self.board, x.side)]
        if i.kind == "zone" and x.fills:
            return list(dict.fromkeys(layer for layer, _ in x.fills))
        return list(x.layers) if i.kind in ("pad", "zone") else [x.layer] if x else []

    def layer(self, i):
        """The one layer an item is on, "" if there are more."""
        some = self.layers(i)
        return some[0] if len(some) == 1 else ""

    def shared(self, a, b):
        """The layers that two items are both on."""
        return [x for x in self.layers(a) if x in self.layers(b)]

    def shapes(self, i, layer, hole=False):
        key = id(i.thing), layer if i.kind == "zone" else "", hole
        if key not in self._shapes:
            self._shapes[key] = shapes(i.kind, i.thing, layer, hole) or [Shape([(i.x, i.y)])]
        return self._shapes[key]


def _violation(know, v):
    found = know.items(v)
    near = _tightest(know, v, *found[:2]) if len(found) > 1 and found[0].thing and found[1].thing else None
    f = _finding(v, "drc", found, _drc_places(know, v, found, near), know.unit)
    if v["type"] in MEASURED and near and not _values(v["description"], know.unit):
        f.title += _size(*found[:2], near[0])
    if not f.places:
        f.advice = "This report does not say where it is. KiCad's own DRC window shows it."
    return f


def _tightest(know, v, a, b):
    """(gap, point, point, layer) where two items come closest. Only a zone has another shape on each of its layers."""
    hole, layers = v["type"] in HOLES, know.shared(a, b) or know.layers(a if a.kind == "zone" else b) or [""]
    return min((*nearest(know.shapes(a, x, hole), know.shapes(b, x, hole)), x) for x in layers)


def _size(a, b, gap):
    """How bad it is, as a number for the title: without one a decision would still hold when it has become worse."""
    if a.kind == b.kind == "footprint" and a.thing.body and b.thing.body:
        apart = math.dist(curves.middle(a.thing.body), curves.middle(b.thing.body))     # one can move inside the other
        a, b = curves.box(a.thing.body), curves.box(b.thing.body)
        wide, high = (min(a[k + 2], b[k + 2]) - max(a[k], b[k]) for k in (0, 1))
        return f" by at most {round(wide, 2):g} x {round(high, 2):g} mm, their middles are {round(apart, 2):g} mm apart"
    return f": {max(round(gap, 2), 0):g} mm apart"


def _drc_places(know, v, found, near):
    """Where a violation is. KiCad 11 says so itself. Before that: where its two items come closest, or the middle of a
    single one. Items that are far apart, as those of a missing connection, get a place each."""
    at = v.get("pos")
    if at and v["type"] != "unconnected_items":
        layer = know.names.get(v.get("layer")) or next((know.layer(i) for i in found if know.layer(i)), "")
        return [Place(at["x"] * know.unit, at["y"] * know.unit, layer)]
    if not near:
        return [Place(*_middle(know, i, v["type"]), know.layer(i)) for i in found[:1] if i.kind != "zone"]
    (gap, p, q, layer), (a, b) = near, found[:2]
    if gap > CLOSE:
        return [Place(*p, know.layer(a)), Place(*q, know.layer(b))]
    if "zone" not in (a.kind, b.kind):
        both = know.shared(a, b)
        layer = both[0] if len(both) == 1 else know.layer(a)
    return [Place((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, layer)]


def _middle(know, i, rule=""):
    """The place of a single item: the loose end of a track, the middle of anything else if it is known."""
    x = i.thing
    if i.kind == "track" and rule == "track_dangling":
        return max((x.points[0], x.points[-1]), key=lambda end: _loose(know, end, x))
    if i.kind == "track":
        return curves.middle(x.points)
    if i.kind == "footprint" and x.body:
        return curves.middle(x.body)
    return (x.x, x.y) if i.kind in ("pad", "via") else (i.x, i.y)


def _loose(know, end, track):
    """How far the end of a track is from any other track, via or pad of its net."""
    others = [shape for i in know.joining[track.net] if i.thing is not track and track.layer in know.layers(i)
              for shape in know.shapes(i, track.layer)]
    return nearest([Shape([end])], others)[0] if others else 0


# ---------------------------------------------------------------- the board against the schematic
def _parity(know, v, schematic):
    """What differs between the board and the schematic."""
    found, text = know.items(v), v["description"].translate({0xFF08: "(", 0xFF09: ")"}).rstrip(".")
    if v["type"] == "missing_footprint":
        ref, value = _in_brackets(text)
        found = [_Item(called(ref, value), ref=ref, part=next((n for n, p in enumerate(know.parts) if p.ref == ref), -1))]
    f = _finding(v, "parity", found, [], know.unit)
    if not found:
        return f
    f.advice = UPDATE
    more = _explain(f, found[0], text, know, schematic)
    f.id = _id("parity", f.rule, found, f"{f.severity} {more}")
    f.places = [Place(*_middle(know, i), know.layer(i)) for i in found if i.thing]
    part = know.parts[found[0].part] if found[0].part >= 0 else None
    if part and schematic:
        pin = f.pins and pin_place(part, f.pins[0][1], None, schematic)
        f.places += [p for p in [pin or part_place(part, None, schematic)] if p]
    return f


def _explain(f, i, text, know, schematic):
    """Say in plain words what differs, and return what the id needs next to the items. What makes it another circuit
    blocks a release, whatever severity the project gives it: a part that is not on the board, one on two nets that is
    not in the schematic, a pin without a pad, a pad on another net than its pin. So does a sheet that KiCad has left
    out. KiCad writes in the language of its windows, so what blocks is found by the names in the text and not by its
    words. A text that is not understood stays as it is, and blocks if it may be one."""
    part = know.parts[i.part] if i.part >= 0 else None
    fp = know.board.footprints[part.footprint] if part and part.footprint >= 0 else None
    there = [(schematic.sheets[s], schematic.sheets[s].symbols[n])
             for s, n in (part.symbols if part and schematic else [])]
    if f.rule == "net_conflict":
        return _other_net(f, i, text) if i.kind == "pad" else _no_pad(f, i, text, part)
    if f.rule in ("missing_footprint", "extra_footprint") and fp and part.symbols and fp.ref != part.ref:
        f.title = renamed(part.ref, fp.ref)
    elif f.rule == "missing_footprint" and i.ref:
        f.title = f"{i.text} is in the schematic, but not on the board"
    elif f.rule == "extra_footprint" and not there:
        f.nets = sorted(nets_of(getattr(i.thing, "pads", ())))
        f.title = f"{called(i.ref, i.thing.value) if i.thing else _name(i)} is on the board, but not in the schematic" \
                  f"{joins(f.nets)}"
        f.advice = ONLY_THERE
        if len(f.nets) > 1 and not (schematic and schematic.missing):
            f.severity = "high"
    elif f.rule == "extra_footprint" and all(symbol.offboard for _, symbol in there):
        f.title = f"{i.ref} is on the board, but its symbol says that it is not meant to be"
    elif f.rule == "extra_footprint":
        f.severity = "high"
        f.title = f"KiCad does not find {i.ref} in the schematic, but it is on the sheet {there[0][0].path}"
        f.advice = "KiCad leaves out a sheet file that it cannot read and does not say so. Then nothing on that " \
                   "sheet was checked. Open the schematic in this KiCad to see what is wrong with it."
    elif f.rule == "duplicate_footprints":
        f.title = f"More than one part on the board is called {_name(i)}"
    elif f.rule == "footprint_symbol_mismatch" and i.thing:
        here, symbol = i.thing, there[0][1] if there else None
        differ = re.search(r"'([^']*)' settings differ$", text)
        if symbol and here.lib and here.lib in text:
            f.title = f"{_name(i)} has the footprint {here.lib} on the board, but {symbol.footprint or 'none'} in " \
                      f"the schematic"
        elif symbol and "(" in text and here.value != symbol.value:         # KiCad 9 and 10 give the wrong two values
            f.title = f"{_name(i)} has the value {here.value} on the board, but {symbol.value} in the schematic"
        elif differ:
            f.title = f"{_name(i)}: '{differ[1]}' is not set the same on the board and in the schematic"
    elif f.rule == "footprint_symbol_field_mismatch":
        field = re.match(r"(?:Field|Missing symbol field) '(.*?)'", text)
        if field:
            f.title = f"{_name(i)}: the field {field[1]} is not the same on the board and in the schematic"
    if f.rule == "missing_footprint":
        return " ".join(symbol.uuid for _, symbol in there)
    return f.title.replace(_name(i), "", 1)             # without the reference, which may get another number


def _other_net(f, i, text):
    """A pad on another net than its pin, or without a pin: then KiCad writes no brackets."""
    net = _in_brackets(text.partition(f"({i.net})")[2] if i.net else text)[1]
    if net and joins_nothing(net) and joins_nothing(i.net):
        f.title = f"Pin {i.thing.number} of {i.ref} is joined to nothing, on the board as in the schematic, but its " \
                  "net has another name there"
    elif "(" in text:
        f.severity = "high"
        if net:
            f.title = pin_differs(i.ref, i.thing.number, net, i.net)
    else:
        f.title = f"P{_name(i)[1:]} has no pin in the schematic"
    f.nets += [net] if net and net not in f.nets else []
    return f"{i.net} {net}"


def _no_pad(f, i, text, part):
    """A pin without a pad on the board."""
    pin, net = _in_brackets(text)
    if part and not net:                # KiCad does not name a net that joins nothing, and the pin is one of the words
        words = {*re.split(r"[^!-~]+", text)} - {p.number for p in getattr(i.thing, "pads", ())}
        pin = next((number for number, *_ in part.pins if number in words), "")
    if pin or net:
        f.title = pin_differs(i.ref, pin, net)
        f.pins = [(i.part, pin)] if part and pin else []
    if not joins_nothing(net):
        f.severity, f.nets, f.advice = "high", [net], NO_PAD
    return f"{pin} {net}"


def _in_brackets(text):
    """(the word before the first bracket, what is in the brackets) of "Missing footprint R1 (100k)": ("R1", "100k").
    KiCad writes its names there in every language."""
    m = re.search(r"([^\s(]*) ?\((.*)\)", text)
    return (m[1], m[2].strip()) if m else ("", "")


def called(name, value="", dnp=False):
    """A part with its value, because another part may get its reference later, and that it is not fitted."""
    more = [value] * (value not in ("", "~", name)) + ["not fitted"] * dnp
    return (name or "A part without a reference") + (f" ({', '.join(more)})" if more else "")


def renamed(ref, there):
    """What to say of a part that the board gives another reference than the schematic."""
    return f"{ref} of the schematic {f'is called {there}' if there else 'has no reference'} on the board"


def joins(nets):
    """What else to say of a part that only the board has: with two nets or more it makes another circuit."""
    return "" if len(nets) < 2 else ", and joins " + (" and ".join(map(_say(nets), nets)) if len(nets) == 2 else
                                                      many(len(nets), "net"))


def nets_of(pads):
    """The nets that these pads join. A part with two or more is a part of the circuit, a test point is not."""
    return {p.net for p in pads if not joins_nothing(p.net)}


def pin_differs(ref, number, there, here=None):
    """What to say about a pin that is on the net `there` in the schematic, but `here` on the board. None: it has no
    pad."""
    def joined(net):
        say = readable if here and short(there) == short(here) else short
        return "joined to nothing" if joins_nothing(net) else f"on {say(net)}"

    pin = f"Pin {number} of {ref}" if number else f"A pin of {ref} without a number"
    if here is None:
        return f"{pin} has no pad on the board. In the schematic it is {joined(there)}"
    return f"{pin} is {joined(there)} in the schematic, but {joined(here)} on the board"


# ---------------------------------------------------------------- ERC
def erc(report, schematic, parts):
    """The findings of an ERC report. What KiCad 9 or 10 found in a file that several sheets use is about all of them:
    it is one finding, with a place on each. A ReviewError if the report is of another schematic with the same name."""
    ours, listed = {s.ids for s in schematic.sheets}, {s["uuid_path"] for s in report["sheets"]}
    if listed and "/" not in ours and not ours & listed:            # "/": a file so old that its root sheet has no id
        raise ReviewError(f"the ERC report is of another schematic that is called {schematic.path.name} as well")
    know = _Sheets(report, schematic, parts)
    out = [_erc_violation(know, v, sheet) for sheet in report["sheets"] for v in sheet["violations"]]
    tell_apart(out)
    return _too_new(report["kicad_version"], schematic) + out


def _too_new(version, schematic):
    """The sheet files that this KiCad has left out, because a newer one has saved them."""
    out, newest = [], NEWEST.get(re.match(r"\d+\.\d+", version)[0], math.inf)
    for file in schematic.files:
        path = schematic.path.parent / file
        head = re.search(rb"\(version (\d+)\)", read_file(path)[:200]) if path.is_file() else None
        if head and int(head[1]) > newest:
            out.append(Finding(_id("erc", "sheet_left_out", [_Item(uuid=file)]), "erc", "sheet_left_out",
                               "Sheet that KiCad has left out", "high",
                               f"KiCad {version} cannot read {file}: a newer KiCad has saved it",
                               "KiCad does not say so. Nothing on this sheet was checked or compared with the board.",
                               "Check with the newer KiCad: its kicad-cli can be named with --kicad-cli.",
                               [Place(s.width / 2, s.height / 2, sheet=n) for n, s in enumerate(schematic.sheets)
                                if s.file == file]))
    return out


class _Sheets:
    """The items of all sheets by their ids, and the pins by their places: a report gives a pin an id of its own."""

    def __init__(self, report, schematic, parts):
        old = re.match(r"\d\.", str(report.get("kicad_version", "")))
        self.unit = UNITS[report["coordinate_units"]]
        self.sheets, self.scale = schematic.sheets, self.unit * (100 if old else 1)
        part_of = {tuple(s): n for n, p in enumerate(parts) for s in p.symbols}
        self.by_id, self.pins, self.named = {}, {}, Counter()       # named: how often a loose wire was named so far
        for n, sheet in enumerate(schematic.sheets):
            for k, x in enumerate(sheet.symbols):
                kind, pin = ("power", "power") if x.power else ("symbol", "pin")
                part = part_of.get((n, k), -1)
                about = {"part": part, "ref": x.value if x.power else x.ref, "sheet": n,
                         "dnp": part >= 0 and parts[part].dnp}
                self._add(_Item(kind=kind, thing=x, **about))
                for p in x.pins:
                    here = self.pins.setdefault((n, round(p.x, 1), round(p.y, 1)), [])
                    its = f"{x.uuid} {p.number} {p.name.strip('~')} {p.type}"
                    here.append((x, _Item(kind=pin, thing=p, uuid=its, **about)))
            for kind, some in (("wire", sheet.wires), ("label", sheet.labels), ("box", sheet.boxes),
                               ("label", [pin for b in sheet.boxes for pin in b.pins]),
                               ("mark", sheet.drawings), ("mark", sheet.texts)):
                for x in some:
                    self._add(_Item(kind=kind, thing=x, sheet=n))

    def _add(self, i):
        i.uuid = i.thing.uuid
        there = self.by_id.setdefault(i.uuid, [])
        if i.uuid and all(other.sheet != i.sheet for other in there):
            there.append(i)

    def uses(self, item, listed):
        """An item on each sheet that has it, or only on those the report lists it under if they do."""
        at, text = item.get("pos") or {}, item.get("description", "")
        x, y = at.get("x", 0) * self.scale, at.get("y", 0) * self.scale
        found = self.by_id.get(item.get("uuid"), []) or self._pin(x, y, text, listed)
        found = [i for i in found if i.sheet in listed] or found
        return [replace(i, text=text, x=x, y=y) for i in found] or [_Item(text, x, y, sheet=n) for n in listed[:1]]

    def _pin(self, x, y, text, listed):
        """The pin at a place. KiCad 9 and 10 do not say on which sheet: then what they call the pin must decide."""
        cells = {(round(x + dx, 1), round(y + dy, 1)) for dx in (-.04, .04) for dy in (-.04, .04)}
        near = [(symbol, i) for n in range(len(self.sheets)) for c in cells for symbol, i in self.pins.get((n, *c), [])
                if math.hypot(i.thing.x - x, i.thing.y - y) < .03]

        def said(word):
            return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text)

        sure = [(symbol, i) for symbol, i in near if said(symbol.ref) and said(_drawn(i.thing))] or \
               [(symbol, i) for symbol, i in near if i.sheet in listed]
        same = {(symbol.uuid, i.thing.number) for symbol, i in sure}
        return [i for symbol, i in near if (symbol.uuid, i.thing.number) in same]


def _erc_violation(know, v, sheet):
    listed = [n for n, s in enumerate(know.sheets) if s.ids == sheet.get("uuid_path")] or \
             [n for n, s in enumerate(know.sheets) if s.path == sheet.get("path")]
    uses = [some for some in (know.uses(i, listed) for i in v["items"]) if some]
    first, every = [some[0] for some in uses], [i for some in uses for i in some]
    places = [Place(*_on_sheet(know, i, v["type"]), sheet=i.sheet) for i in every]
    where = know.sheets[first[0].sheet].ids if first else sheet.get("path", "")
    net = first[0].net if first else ""
    if v["type"] == "power_pin_not_driven" and not (joins_nothing(net) or net.startswith("Net-(")):
        # it is about the net: KiCad names any pin of it, and another one when something else changes
        first, where = [replace(first[0], uuid=net, dnp=False)], ""
    f = _finding(v, "erc", first, places, know.unit, where)
    f.parts = list(dict.fromkeys(i.part for i in every if i.part >= 0))
    f.pins = list(dict.fromkeys((i.part, i.thing.number) for i in every if i.kind == "pin" and i.part >= 0))
    f.nets = list(dict.fromkeys(i.net for i in every if i.net))
    more = len({i.sheet for i in every} - {i.sheet for i in first})
    if more:
        f.title += f", and the same on {more} more sheet{'s' if more > 1 else ''}"
    return f


def _on_sheet(know, i, rule):
    """The place of an item on its sheet. KiCad gives the first end of a wire, whichever end is loose, and names a wire
    with two loose ends twice."""
    x = i.thing
    if i.kind == "wire":
        ends = (x.x1, x.y1), (x.x2, x.y2)
        if rule not in LOOSE_WIRES:
            return curves.middle(ends)
        know.named[rule, i.sheet, x.uuid] += 1
        ends = sorted(ends, key=lambda e: _free(know.sheets[i.sheet], e, x))
        return ends[-1 if know.named[rule, i.sheet, x.uuid] == 1 else 0]
    if i.kind in ("symbol", "box") and x.box:
        return curves.middle([x.box[:2], x.box[2:]])
    return (x.x, x.y) if i.kind in ("symbol", "power", "pin", "label") else (i.x, i.y)


def _free(sheet, end, wire):
    """How far the end of a wire is from anything else on its sheet, and how far from what it could be joined to: in the
    middle of another wire nothing is joined without a dot."""
    others = [w for w in sheet.wires if w is not wire]
    joins = [(p.x, p.y) for some in (sheet.labels, *(x.pins for x in (*sheet.symbols, *sheet.boxes))) for p in some]
    joins += [p for w in others for p in ((w.x1, w.y1), (w.x2, w.y2))]
    middles = [foot(end, (w.x1, w.y1), (w.x2, w.y2)) for w in others]
    return [round(min((math.dist(end, p) for p in some), default=0), 3) for some in (joins + middles, joins)]


# ---------------------------------------------------------------- shapes, and where two of them come closest
class Shape:
    """What a distance is measured from: a line through some points with a radius round it, or an area inside them."""

    def __init__(self, points, radius=0.0, filled=False):
        self.points = [*points, points[0]] if filled else points
        self.radius, self.filled, self._boxes = radius, filled, {}

    def box(self, first=0, last=None):
        """The box round the points from `first` to `last`, without the radius."""
        last = len(self.points) - 1 if last is None else last
        if (first, last) not in self._boxes:
            self._boxes[first, last] = curves.box(self.points[first:last + 1])
        return self._boxes[first, last]


def shapes(kind, x, layer="", hole=False):
    """The shapes of something on the board: of a zone what is poured on a layer, else its outline. hole: of a pad or
    via only its hole."""
    if kind == "via":
        return [Shape([(x.x, x.y)], (x.drill if hole else x.size) / 2)]
    if kind == "pad" and x.hole and (hole or not x.copper):
        return [_shape(curves.slot(*x.hole))]
    if kind == "track":
        return [Shape(curves.arc(*x.points) if len(x.points) == 3 else x.points, x.width / 2)]
    if kind == "zone":
        return [Shape(points, 0, True) for on, points in x.fills if on == layer] or [Shape(x.outline, 0, True)]
    if kind == "footprint":
        return [Shape(x.body, 0, True)] if x.body else []
    if kind == "drawing":                               # the edge of the board is the middle of its line, whatever its width
        return [Shape([*x.points, x.points[0]] if x.closed and not x.filled else x.points,
                      0 if x.layer == "Edge.Cuts" else x.width / 2, x.filled)]
    if kind == "text":
        return [Shape(_text_area(x), 0, True)]
    return [_shape(s) for s in (x.copper if kind == "pad" else x.shapes)]


def _shape(s):
    """One of the shapes that model.Pad.copper describes."""
    make = {"circle": lambda x, y, r: Shape([(x, y)], r), "poly": lambda points: Shape(points, 0, True),
            "oval": lambda x1, y1, x2, y2, width: Shape([(x1, y1), (x2, y2)], width / 2)}
    return make[s[0]](*s[1:])


def _text_area(t):
    """About the area of a text: KiCad's letters are nearly as wide as they are high."""
    lines = t.text.split("\n")
    w, h = max(map(len, lines)) * t.size * .9, (1.6 * len(lines) - .6) * t.size
    x0, y0 = {"left": 0, "right": -w}.get(t.align, -w / 2), {"top": 0, "bottom": -h}.get(t.level, -h / 2)
    c, s, flip = math.cos(math.radians(t.angle)), math.sin(math.radians(t.angle)), -1 if t.mirror else 1
    return [(t.x + flip * u * c + v * s, t.y - flip * u * s + v * c)
            for u, v in ((x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h))]


def nearest(some, others):
    """(gap, point, point): how far the nearest two of some shapes and some others are apart, less than 0 if they
    overlap, and the points on their edges there. It halves the lines again and again and looks at the closest halves
    first, so the outline of a poured zone with its thousands of points is quick too. Where two edges run side by side
    many points are as close: then it is those in the middle."""
    best, ties, heap, count = math.inf, [], [], itertools.count()

    def look(a, i, j, b, k, m):
        low = apart(a.box(i, j), b.box(k, m)) - a.radius - b.radius
        if low < best + SAME:
            heapq.heappush(heap, (low, next(count), a, i, j, b, k, m))

    for a, b in itertools.product(some, others):
        look(a, 0, len(a.points) - 1, b, 0, len(b.points) - 1)
    while heap and heap[0][0] < best + SAME:
        _, _, a, i, j, b, k, m = heapq.heappop(heap)
        if j - i > 1 and j - i >= m - k:
            look(a, i, (i + j) // 2, b, k, m)
            look(a, (i + j) // 2, j, b, k, m)
        elif m - k > 1:
            look(a, i, j, b, k, (k + m) // 2)
            look(a, i, j, b, (k + m) // 2, m)
        else:
            gap, p, q = _between(a, a.points[i], a.points[j], b, b.points[k], b.points[m])
            if gap < best - SAME:
                ties = []
            if gap < best + SAME and len(ties) < 100:
                ties.append((gap, p, q))
            best = min(best, gap)
    if best > 0:                                        # no edge touches another: one may lie inside the other
        for outer, inner in [*itertools.product(some, others), *itertools.product(others, some)]:
            at = inner.points[0]
            if outer.filled and not apart(outer.box(), (*at, *at)) and in_polygon(outer.points, *at):
                return -math.inf, curves.middle(inner.points), curves.middle(inner.points)
    at = [sum(p[k] for _, p, _ in ties) / len(ties) for k in (0, 1)]
    return min(ties, key=lambda x: math.dist(x[1], at))


def _between(a, p, q, b, r, s):
    """The same for the line from p to q of the shape a, and the one from r to s of the shape b."""
    u, v = _crossing(p, q, r, s) or _closest(p, q, r, s)
    d = math.dist(u, v)
    f, g = (a.radius / d, b.radius / d) if d else (0, 0)
    return (d - a.radius - b.radius, (u[0] + (v[0] - u[0]) * f, u[1] + (v[1] - u[1]) * f),
            (v[0] - (v[0] - u[0]) * g, v[1] - (v[1] - u[1]) * g))


def _crossing(p, q, r, s):
    """The point, twice, where the lines from p to q and from r to s cross. None if they do not."""
    dx, dy, ex, ey = q[0] - p[0], q[1] - p[1], s[0] - r[0], s[1] - r[1]
    cross = dx * ey - dy * ex
    if not cross:
        return None
    f = ((r[0] - p[0]) * ey - (r[1] - p[1]) * ex) / cross
    g = ((r[0] - p[0]) * dy - (r[1] - p[1]) * dx) / cross
    return ((p[0] + f * dx, p[1] + f * dy),) * 2 if 0 <= f <= 1 and 0 <= g <= 1 else None


def _closest(p, q, r, s):
    """The points of two lines that do not cross where they are closest. One of them is an end. If the lines run side by
    side, the middle of the stretch."""
    pairs = [(p, foot(p, r, s)), (q, foot(q, r, s)), (foot(r, p, q), r), (foot(s, p, q), s)]
    d = min(math.dist(*x) for x in pairs)
    same = [x for x in pairs if math.dist(*x) < d + SAME]
    return tuple(tuple(sum(x[i][k] for x in same) / len(same) for k in (0, 1)) for i in (0, 1))


def foot(p, a, b):
    """The point of the line from a to b that is nearest to p."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    f = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy or 1)
    f = min(1, max(0, f))
    return a[0] + f * dx, a[1] + f * dy


def apart(a, b):
    """How far two boxes are apart, 0 if they touch."""
    return math.hypot(max(0, a[0] - b[2], b[0] - a[2]), max(0, a[1] - b[3], b[1] - a[3]))
