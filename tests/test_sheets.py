"""The reader of the sheets on small schematics written by hand, in the formats of KiCad 9, 10 and 11. What it should
give was found out with KiCad itself, and tests/test_sheets_kicad.py compares the two."""
import base64
import datetime
import hashlib
import json
import math
import struct
import uuid
import zlib

import pytest

from kicad_review import schematic
from kicad_review.errors import ReviewError

FORMATS = {9: 20250114, 10: 20260306, 11: 20261130}
MARKS = "(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)"
PLAIN = "(stroke (width 0) (type default)) (fill (type none))"


def ident(name):
    """An id as KiCad makes them, always the same one for a name."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def way(boxes=""):
    """The path of ids to a sheet: "" is the root sheet, "A/B" the one of the box B on the sheet of the box A. With "/"
    in front, the first name is the one of another sheet at the top."""
    return "/" + "/".join(ident(name) for name in (boxes if boxes[:1] == "/" else f"root/{boxes}").split("/") if name)


def font(how="", hide=False, size=1.27, more=""):
    """How a text is written. how: its alignment."""
    return (f"(effects (font (size {size} {size}) {more}) {f'(justify {how})' if how else ''} "
            f"{'(hide yes)' if hide else ''})")


def field(name, text, x=0, y=0, angle=0, how="", hide=False, more=""):
    return f'(property "{name}" "{text}" (at {x} {y} {angle}) {more} {font(how, hide)})'


def pin(number, x=0, y=0, angle=0, kind="passive", name="", length=2.5, shape="line", more=""):
    """A pin of a library symbol. A wire joins it at x, y (up), and its angle leads from there to the body."""
    return (f'(pin {kind} {shape} (at {x} {y} {angle}) (length {length}) {more} (name "{name}" {font()}) '
            f'(number "{number}" {font()}))')


def lib(name, *units, head="", more="", ref="U"):
    """A library symbol. units: what all its units have, then what each of them has."""
    drawn = " ".join(f'(symbol "{name}_{i}_1" {unit})' for i, unit in enumerate(units))
    return (f'(symbol "lib:{name}" {head} (exclude_from_sim no) (in_bom yes) (on_board yes) {field("Reference", ref)} '
            f'{field("Value", name)} {drawn} {more})')


def power(name, kind="power_in", head="(power)"):
    """A power symbol of the library, or a power flag with the kind power_out."""
    return lib(name, "", pin(1, 0, 0, 90, kind, length=0), head=head, ref="#PWR")


def amplifier(out, minus, plus):
    return pin(out, 10, 0, 180, "output") + pin(minus, -10, 5, 0, "input", "-") + pin(plus, -10, -5, 0, "input", "+")


BODY = "(rectangle (start -1 2.5) (end 1 -2.5) (stroke (width 0.25) (type default)) (fill (type none)))"
R = lib("R", BODY, pin(1, 0, 5, 270) + pin(2, 0, -5, 90))                       # its pins are 5 mm above and below it
AMP = lib("AMP", "", amplifier(1, 2, 3), amplifier(7, 6, 5),
          pin(4, 0, -10, 90, "power_in", "V-") + pin(8, 0, 10, 270, "power_in", "V+"))
LIBS = R, AMP, VCC, FLAG = R, AMP, power("VCC"), power("FLAG", "power_out")


def symbol(ref, x, y, name="R", angle=0, value=None, unit=1, on=None, more="", marks=MARKS, fields="", id="",
           stored="", footprint=""):
    """A placed symbol. on: {a sheet as in way(): its reference there}; stored: what else is kept for every place."""
    uses = " ".join(f'(path "{way(boxes)}" (reference "{its}") (unit {unit}) {stored})'
                    for boxes, its in (on or {"": ref}).items())
    return (f'(symbol (lib_id "lib:{name}") (at {x} {y} {angle}) {more} (unit {unit}) {marks} '
            f'(uuid "{ident(id or f"{ref}.{unit}")}") {field("Reference", ref, x + 2, y - 1, how="left")} '
            f'{field("Value", name if value is None else value, x + 2, y + 1, how="left")} '
            f'{field("Footprint", footprint, x, y, hide=True)} {fields} (instances (project "top" {uses})))')


def box(name, file, x=100, y=50, pins="", on=("",), page="2", fields="", marks=MARKS, id="", stored=""):
    """The box of a sheet, 20 mm wide and high. on: the sheets that hold it, as in way()."""
    uses = " ".join(f'(path "{way(boxes)}" (page "{page}") {stored})' for boxes in on)
    return (f'(sheet (at {x} {y}) (size 20 20) {marks} (stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0)) '
            f'(uuid "{ident(id or name)}") {field("Sheetname", name, x, y - 1, how="left bottom")} '
            f'{field("Sheetfile", f"{file}.kicad_sch", x, y + 21, how="left top")} {fields} {pins} '
            f'(instances (project "top" {uses})))')


def wire(*places, kind="wire"):
    """A wire, or a bus, from place to place: one for each straight piece."""
    return "\n".join(f'({kind} (pts (xy {x} {y}) (xy {u} {v})) (stroke (width 0) (type default)) '
                     f'(uuid "{ident(f"{kind} {x} {y} {u} {v}")}"))' for (x, y), (u, v) in zip(places, places[1:]))


def bus(*places):
    return wire(*places, kind="bus")


def entry(x, y, dx=2.5, dy=2.5):
    """The slanted piece between a bus and a wire."""
    return (f'(bus_entry (at {x} {y}) (size {dx} {dy}) (stroke (width 0) (type default)) '
            f'(uuid "{ident(f"entry {x} {y} {dx} {dy}")}"))')


def junction(x, y):
    return f'(junction (at {x} {y}) (diameter 0) (color 0 0 0 0) (uuid "{ident(f"junction {x} {y}")}"))'


def cross(x, y):
    """The mark of a pin that is joined to nothing on purpose."""
    return f'(no_connect (at {x} {y}) (uuid "{ident(f"cross {x} {y}")}"))'


def label(text, x, y, kind="label", shape="input", angle=0, how="left", fields=""):
    return (f'({kind} "{text}" {f"(shape {shape})" if kind != "label" else ""} (at {x} {y} {angle}) {font(how)} '
            f'(uuid "{ident(f"{kind} {text} {x} {y}")}") {fields})')


def door(text, x, y, **how):
    """A hierarchical label, which leads to the pin of that name on the sheet's box."""
    return label(text, x, y, "hierarchical_label", **how)


def box_pin(name, x, y, angle=180, shape="input"):
    how = "left" if angle == 180 else "right"
    return f'(pin "{name}" {shape} (at {x} {y} {angle}) (uuid "{ident(f"pin {name} {x} {y}")}") {font(how)})'


def flag(kind, x, y, shape="round", angle=0):
    """A net class flag."""
    return label("", x, y, "netclass_flag", shape, angle, fields=field("Netclass", kind, x + 1, y, how="left"))


def note(text, x=20, y=20, how="left bottom", angle=0):
    return f'(text "{text}" (exclude_from_sim no) (at {x} {y} {angle}) {font(how)} (uuid "{ident(f"{text} {x} {y}")}"))'


def area(x, y, wide, high, marks=""):
    """A rule area. marks: what it says about the parts in it (KiCad 10 and 11)."""
    corners = [(x, y), (x + wide, y), (x + wide, y + high), (x, y + high), (x, y)]
    return (f'(rule_area {marks} (polyline (pts {" ".join(f"(xy {a} {b})" for a, b in corners)}) {PLAIN} '
            f'(uuid "{ident(f"area {x} {y}")}")))')


def sheet(*items, kicad=10, id="root", page="1", libs=LIBS, paper='"A4"', title="", head=""):
    """The text of a sheet file, as a version of KiCad saves it. page: "" for one that is not at the top."""
    pages = f'(sheet_instances (path "/" (page "{page}")))' if page else ""
    return (f'(kicad_sch (version {FORMATS.get(kicad, kicad)}) (generator "eeschema") (generator_version "9.0") '
            f'(uuid "{ident(id)}") (paper {paper}) (title_block {title}) (lib_symbols {" ".join(libs)}) {head}\n'
            + "\n".join(items) + f"\n{pages})\n")


def write(folder, *items, below={}, settings={}, **how):
    """Write a project: the root sheet top.kicad_sch with these items and the files below it, {name: items or text}."""
    files = {"top": sheet(*items, **how)}
    for name, its in below.items():
        files[name] = its if isinstance(its, str) else sheet(*its, **{**how, "id": name, "page": ""})
    for name, text in files.items():
        file = folder / f"{name}.kicad_sch"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    (folder / "top.kicad_pro").write_text(json.dumps(settings), encoding="utf-8")
    return folder / "top.kicad_sch"


@pytest.fixture
def read(tmp_path):
    """read(wire(...), ...) gives the schematic whose root sheet has these items, as the reader sees it. major: which KiCad
    is in use."""
    def make(*items, settings={}, major=0, **how):
        root = write(tmp_path, *items, settings=settings, **how)
        return schematic.read(root, settings.get("text_variables", {}), settings, major)
    return make


def words(sheet, *layers):
    """What is written on a sheet, on some layers."""
    return [t.text for t in sheet.texts if t.layer in layers]


def drawn(sheet, layer):
    """The lines of a layer, with rounded places."""
    return [[(round(x, 3) + 0.0, round(y, 3) + 0.0) for x, y in d.points] for d in sheet.drawings if d.layer == layer]


def around(points):
    """The box (x0, y0, x1, y1) round some places."""
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


# ---------------------------------------------------------------- files
@pytest.mark.parametrize("data, why", [
    (None, "it is not there"), (b"", "it is damaged or no schematic"), (b"\xff\xfe(", "it is not text"),
    (b"(kicad_pcb (version 20250114))", "it is damaged or no schematic"),
    (b"(kicad_sch (version 2025", "it is damaged or no schematic"), (b"%PDF-1.4", "it is damaged or no schematic")])
def test_a_file_that_is_no_schematic_is_refused_in_one_line(tmp_path, data, why):
    root = tmp_path / "top.kicad_sch"
    if data is not None:
        root.write_bytes(data)
    with pytest.raises(ReviewError) as e:
        schematic.read(root)
    assert str(e.value) == f"the sheet file top.kicad_sch cannot be read: {why}"


def test_a_schematic_of_kicad_5_is_refused_with_advice(tmp_path):
    with pytest.raises(ReviewError) as e:
        schematic.read(tmp_path / "old.sch")
    assert str(e.value) == "old.sch is no .kicad_sch file: open the schematic in KiCad 6 or newer and save it"


def test_a_file_whose_sheets_cannot_be_told_is_refused_in_one_line(tmp_path):
    root = write(tmp_path, box("A", "a").replace("(at 100 50)", "(at x y)"), below={"a": []})
    with pytest.raises(ReviewError) as e:
        schematic.read(root)
    assert str(e.value) == "top.kicad_sch or a sheet below it is damaged: open them in KiCad and save them again"


def test_a_missing_sheet_file_is_named_and_its_box_stays(read):
    plan = read(box("Lost", "lost"), box("Here", "here", 150), below={"here": []})
    assert plan.missing == ["lost.kicad_sch"]
    assert plan.notes == ["the sheet file lost.kicad_sch cannot be read: it is not there"]
    assert [(b.name, b.file, b.sheet) for b in plan.sheets[0].boxes] == [("Lost", "lost.kicad_sch", -1),
                                                                         ("Here", "here.kicad_sch", 1)]


def test_a_sheet_whose_name_no_file_can_have_is_missing(read):
    plan = read(box("Long", "x" * 5000), box("Zero", "\0", 150))
    assert len(plan.missing) == 2 and all("cannot be read: " in note for note in plan.notes)


def test_a_sheet_on_another_computer_is_not_opened(read, monkeypatch):
    monkeypatch.setattr(schematic, "foreign", lambda path, folder: path.name == "away.kicad_sch")
    plan = read(box("Away", "away"), below={"away": []})
    assert plan.notes == ["the sheet file away.kicad_sch cannot be read: it lies on another computer than the project"]


@pytest.mark.parametrize("limit, most", [("MOST", 50), ("BIGGEST", 50_000)])
def test_sheets_that_are_used_too_often_are_refused(read, monkeypatch, limit, most):
    """A few files that each open the next one twice would make millions of sheets, and large ones would fill the memory."""
    monkeypatch.setattr(schematic, limit, most)
    below = {f"s{n}": [box("A", f"s{n + 1}"), box("B", f"s{n + 1}", 150)] for n in range(5)}
    with pytest.raises(ReviewError, match="^the schematic has more than .*, and s[1-5].kicad_sch is one of those"):
        read(box("A", "s0"), below={**below, "s5": []})


def test_a_damaged_sheet_below_the_root_does_not_stop_the_others(read):
    plan = read(box("Bad", "bad"), box("Good", "good", 150), below={"bad": "(kicad_sch (", "good": []})
    assert plan.missing == ["bad.kicad_sch"] and [s.path for s in plan.sheets] == ["/", "/Good/"]
    assert plan.notes == ["the sheet file bad.kicad_sch cannot be read: it is damaged or no schematic"]


def test_a_sheet_that_contains_itself_does_not_loop(read):
    plan = read(box("A", "a"), below={"a": [box("B", "b", on=["A"])], "b": [box("A", "a", on=["A/B"], id="again")]})
    assert [s.path for s in plan.sheets] == ["/", "/A/", "/A/B/"]
    assert [b.sheet for b in plan.sheets[2].boxes] == [-1] and plan.missing == []
    assert plan.notes == ["the sheet /A/B/A/ opens a sheet that it is on: a.kicad_sch"]


def test_what_cannot_be_read_is_counted_and_the_rest_is_there(read):
    plan = read(wire((0, 0), (10, 0)), "(wire)", "(wire (pts (xy 1)))", "(hologram (at 1 2))",
                symbol("R1", 50, 50, value="@{2*5}k"))
    assert len(plan.sheets[0].wires) == 1
    assert plan.notes == ["top.kicad_sch: 2 items of the kind wire could not be read and are not shown",
                          "top.kicad_sch: 1 item of the kind hologram could not be read and is not shown",
                          "Fields that KiCad calculates, @{...}, are shown as they are written (1)"]


def test_sheet_files_are_looked_for_from_the_sheet_that_names_them(read):
    plan = read(box("Power", "power/main"), box("Again", r"${DIR}\\rail", 150, page="4"),
                below={"power/main": [box("Rail", "rail", on=["Power"], page="3")], "power/rail": []},
                settings={"text_variables": {"DIR": "power"}})                  # and on Windows people write "\"
    assert plan.missing == [] and list(plan.files) == [f"{name}.kicad_sch" for name in ("top", "power/main",
                                                                                         "power/rail")]
    assert [s.file for s in plan.sheets] == ["top.kicad_sch", "power/main.kicad_sch", "power/rail.kicad_sch",
                                             "power/rail.kicad_sch"]
    assert [b.file for s in plan.sheets for b in s.boxes] == ["power/main.kicad_sch", "power/rail.kicad_sch",
                                                              "power/rail.kicad_sch"]


def test_the_checksum_is_the_one_that_kicad_spice_writes(read, tmp_path):
    plan = read(box("B", "b"), box("A", "a", 150), below={"a": [], "b": []})
    one = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in tmp_path.glob("*.kicad_sch")}
    whole = "".join(f"{name}\0{one[name]}\n" for name in ("a.kicad_sch", "b.kicad_sch", "top.kicad_sch"))
    assert plan.files == one and plan.sha256 == hashlib.sha256(whole.encode()).hexdigest()


# ---------------------------------------------------------------- the tree of sheets
def test_a_sheet_used_twice_gives_two_with_references_of_their_own(read):
    plan = read(box("CH1", "ch", page="3"), box("CH2", "ch", 150, page="2"),
                below={"ch": [symbol("R1", 50, 50, on={"CH1": "R1", "CH2": "R11"})]})
    assert [(s.name, s.path, s.ids, s.page, s.up) for s in plan.sheets] == [
        ("top", "/", way(), "1", -1), ("CH2", "/CH2/", way("CH2"), "2", 0), ("CH1", "/CH1/", way("CH1"), "3", 0)]
    assert [s.symbols[0].ref for s in plan.sheets[1:]] == ["R11", "R1"]
    assert [b.sheet for b in plan.sheets[0].boxes] == [2, 1]


def test_a_sheet_below_a_sheet_that_is_used_twice_is_there_twice_too(read):
    plan = read(box("A", "mid"), box("B", "mid", 150, page="4"),
                below={"mid": [box("In", "low", on=["A", "B"], page="3")],
                       "low": [symbol("R1", 50, 50, on={"A/In": "R1", "B/In": "R2"})]})
    assert [(s.path, s.ids, s.up, [y.ref for y in s.symbols]) for s in plan.sheets] == [
        ("/", way(), -1, []), ("/A/", way("A"), 0, []), ("/A/In/", way("A/In"), 1, ["R1"]),
        ("/B/", way("B"), 0, []), ("/B/In/", way("B/In"), 3, ["R2"])]


def test_sheets_are_in_the_order_of_their_page_numbers(read):
    pages = {"Ten": "10", "Two": "2", "Text ten": "A10", "Text nine": "A9", "None": ""}
    plan = read(*(box(name, "a", 25 * i, page=page) for i, (name, page) in enumerate(pages.items())), below={"a": []})
    assert [s.name for s in plan.sheets] == ["top", "Two", "Ten", "None", "Text nine", "Text ten"]


@pytest.mark.parametrize("kicad, pages", [(9, ["top 1", "A 2", "B 2", "C 3"]), (10, ["top 1", "A 2", "C 3", "B 4"])])
def test_a_page_number_that_two_sheets_have_stays_with_the_first_since_kicad_10(read, kicad, pages):
    plan = read(box("A", "a", 0, page="2"), box("B", "a", 30, page="2"), box("C", "a", 60, page="3"), below={"a": []},
                kicad=kicad)
    assert [f"{s.name} {s.page}" for s in plan.sheets] == pages


@pytest.mark.parametrize("kicad, texts", [(9, ["2/4", "/4", "/4"]), (10, ["2/4", "3/4", "4/4"])])
def test_a_sheet_without_a_page_number_has_one_in_the_title_block_and_since_kicad_10_in_its_texts(read, kicad, texts):
    bare = box("A", "a", 0).rpartition("(instances")[0] + ")"                   # B has one, but for another place
    plan = read(bare, box("B", "a", 30, on=["elsewhere"], page="2"), box("C", "a", 60, page="2"),
                below={"a": [note("${#}/${##}")]}, kicad=kicad)
    assert [f"{s.name} {s.page}" for s in plan.sheets] == ["top 1", "C 2", "A 3", "B 4"]
    assert [t for s in plan.sheets[1:] for t in words(s, "note")] == texts


@pytest.mark.parametrize("major, places", [(0, ["1 ", "2 A", "2 B"]), (9, ["1 ", "2 A", "2 B"]),
                                           (10, ["1 Root", "2 A", "3 B"]), (11, ["1 Root", "2 A", "3 B"])])
def test_a_file_of_kicad_9_is_as_the_kicad_has_it_that_is_in_use(read, major, places):
    place = note("${#} ${SHEETNAME}")
    plan = read(place, box("A", "a"), box("B", "a", 150), below={"a": [place]}, kicad=9, major=major)
    assert [words(s, "note") for s in plan.sheets] == [[place] for place in places]


def test_a_page_number_has_no_blanks_and_is_not_empty(read):
    plan = read(box("A", "a", page=""), box("B", "a", 30, page=" 1 2"), below={"a": [note("${#}/${##}")]})
    assert [(s.name, s.page, words(s, "note")) for s in plan.sheets[1:]] == [("B", "12", ["12/3"]), ("A", "#", ["#/3"])]


def test_the_name_of_a_sheet_can_hold_variables(read):
    below = {"a": [box("Low ${RAIL}", "b", on=["CH${N}"], page="3"), note("${SHEETPATH} ${SHEETNAME}")], "b": []}
    plan = read(box("CH${N}", "a", fields=field("RAIL", "5V")), below=below, settings={"text_variables": {"N": "7"}})
    assert [(s.name, s.path) for s in plan.sheets] == [("top", "/"), ("CH7", "/CH7/"), ("Low 5V", "/CH7/Low 5V/")]
    assert plan.sheets[0].boxes[0].name == "CH7" and words(plan.sheets[0], "title") == ["CH7", "File: a.kicad_sch"]
    assert words(plan.sheets[1], "note") == ["/CH7/ CH7"]


def test_a_project_can_have_several_sheets_at_the_top(read):
    tops = [{"filename": f"{file}.kicad_sch", "uuid": ident(id), "name": name}
            for file, id, name in (("top", "root", "Main"), ("second", "two", "Power supply"))]
    second = sheet(symbol("R2", 50, 50, on={"/two": "R2"}), box("A", "a", on=["/two"], page="3"), id="own", page="2")
    plan = read(symbol("R1", 50, 50), below={"second": second, "a": [symbol("R3", 50, 50, on={"/two/A": "R3"})]},
                settings={"schematic": {"top_level_sheets": tops}})
    assert [(s.name, s.path, s.ids, s.up, s.page, s.symbols[0].ref) for s in plan.sheets] == [
        ("Main", "/Main/", way(), -1, "1", "R1"), ("Power supply", "/Power supply/", way("/two"), -1, "2", "R2"),
        ("A", "/Power supply/A/", way("/two/A"), 1, "3", "R3")]


def test_sheets_at_the_top_that_have_one_page_number_are_in_kicad_s_order(read):
    tops = [{"filename": f"{file}.kicad_sch", "uuid": ident(id), "name": file} for file, id in (
        ("third", "third"), ("second", "second"), ("top", "root"))]
    below = {name: sheet(box("A", "a", on=[f"/{name}"], page="2"), id=f"own {name}") for name in ("second", "third")}
    plan = read(box("B", "a"), below={**below, "a": []}, settings={"schematic": {"top_level_sheets": tops}})
    assert [(s.path, s.page) for s in plan.sheets] == [("/top/", "1"), ("/top/B/", "2"), ("/second/", "3"),
                                                       ("/third/", "4"), ("/second/A/", "5"), ("/third/A/", "6")]


@pytest.mark.parametrize("name, path", [("${N} A ", "/7 A/"), ("A{slash}B", "/A/B/"), ("", "//")])
def test_the_name_of_a_sheet_at_the_top_is_filled_in_too(read, name, path):
    tops = [{"filename": f"{file}.kicad_sch", "uuid": ident(file), "name": its} for file, its in (("top", name),
                                                                                                  ("second", "Two"))]
    plan = read(below={"second": []}, settings={"schematic": {"top_level_sheets": tops}, "text_variables": {"N": "7"}})
    assert {s.path for s in plan.sheets} == {path, "/Two/"}


def test_one_sheet_in_the_list_of_top_sheets_is_the_root(read):
    tops = [{"filename": "top.kicad_sch", "uuid": ident("root"), "name": "top"}]
    plan = read(settings={"schematic": {"top_level_sheets": tops}})
    assert [(s.name, s.path) for s in plan.sheets] == [("top", "/")]


@pytest.mark.parametrize("uses, ref", [
    ([("other", "/x", "U7"), ("top", "/y", "U3")], "U3"), ([("other", "/x", "U8"), ("more", "/y", "U9")], "U8"),
    ([("other", way(), "U4"), ("top", way(), "U5"), ("top", "/y", "U6")], "U5")])
def test_a_symbol_has_the_last_reference_for_its_place_else_the_first_of_the_project_else_any(read, uses, ref):
    kept = " ".join(f'(project "{name}" (path "{path}" (reference "{its}") (unit 2)))' for name, path, its in uses)
    plan = read(symbol("U?", 50, 50, "AMP").rpartition("(instances")[0] + f"(instances {kept}))")
    assert [(s.ref, s.unit) for s in plan.sheets[0].symbols] == [(ref, 2)]


def saved_by_kicad_6():
    """A project, for write(). Its root file holds the page of every sheet and what every symbol is on each of them."""
    def bare(text):
        return text.rpartition("(instances")[0] + ")"

    def at(*names):
        return "/" + "/".join(map(ident, names))

    pages = "".join(f'(path "{place}" (page "{page}"))' for place, page in ((at(), 1), (at("A"), 3), (at("B"), 2)))
    parts = "".join(f'(path "{place}" (reference "{ref}") (unit {unit}) (value "{value}") (footprint "{footprint}"))'
                    for place, ref, unit, value, footprint in (
                        (at("A", "R1.1"), "R1", 1, "1k", "lib:A"), (at("B", "R1.1"), "R2", 1, "2k", ""),
                        (at("A", "U1.1"), "U1", 1, "LM358", ""), (at("B", "U1.1"), "U1", 2, "LM358", ""),
                        (at("R8.1"), "R8", 1, "10k", ""), (at("R9.1"), "R9", 1, "10k", "lib:R"),
                        (at("#PWR1.1"), "#PWR1", 1, "+5V", ""), (at("#PWR2.1"), "#PWR2", 1, "+12V", "")))
    boxes = [bare(box(name, "ch", x)).replace("Sheetname", "Sheet name").replace("Sheetfile", "Sheet file")
             for name, x in (("A", 100), ("B", 150))]
    rails = [lib(name, "", pin(1, 0, 0, 90, "power_in", name="+3V3", length=0, more=hide), head="(power)", ref="#PWR")
             for name, hide in (("HIDDEN", "hide"), ("SEEN", ""))]
    return {"items": [*boxes, bare(symbol("#PWR1", 50, 45, "HIDDEN", value="+5V")), bare(symbol("R8", 50, 50)),
                      bare(symbol("#PWR2", 70, 45, "SEEN", value="+12V")), bare(symbol("R9", 70, 50)),
                      f"(sheet_instances {pages}) (symbol_instances {parts})"],
            "below": {"ch": [bare(symbol("R1", 50, 50)), bare(symbol("U1", 90, 50, "AMP"))]},
            "libs": (*LIBS, *rails), "kicad": 20211123, "page": ""}


def test_a_project_of_kicad_6_is_as_newer_versions_open_it(read):
    its = saved_by_kicad_6()
    plan = read(*its.pop("items"), **its)
    assert [(s.path, s.page) for s in plan.sheets] == [("/", "1"), ("/B/", "2"), ("/A/", "3")]
    assert [(y.ref, y.unit, y.value, y.footprint) for s in plan.sheets for y in s.symbols] == [
        ("#PWR1", 1, "+3V3", ""), ("R8", 1, "10k", ""),                         # its hidden pin named the net
        ("#PWR2", 1, "+12V", ""), ("R9", 1, "10k", "lib:R"),
        ("R2", 1, "2k", "lib:A"), ("U1", 2, "LM358", ""), ("R1", 1, "2k", "lib:A"), ("U1", 1, "LM358", "")]


@pytest.mark.parametrize("version, values", [(20230121, ["+3V3", "74HC00", "FLAG"]),
                                             (20230221, ["+5V", "74HC00", "FLAG"])])
def test_up_to_kicad_7_a_power_symbol_named_its_net_with_its_hidden_pin(read, version, values):
    libs = [lib(name, "", pin(1, name="+3V3", kind=kind, more="hide"), head=head) for name, kind, head in (
        ("RAIL", "power_in", "(power)"), ("74HC00", "power_in", ""), ("FLAG", "power_out", "(power)"))]
    s = read(symbol("#PWR1", 50, 50, "RAIL", value="+5V"), symbol("U1", 70, 50, "74HC00"),
             symbol("#FLG1", 90, 50, "FLAG"), libs=libs, kicad=version).sheets[0]
    assert [y.value for y in s.symbols] == values


@pytest.mark.parametrize("kicad, used, refs", [
    (11, True, ["R1_A", "R1_B", "U2_A", "U2_A", "R?"]), (11, False, ["R1", "R1", "U2", "U2", "R?"]),
    (10, True, ["R1_A", "R1", "U2", "U2_B", "R?"])])                            # KiCad 10 takes what is stored
def test_a_sheet_of_kicad_11_can_end_its_references_with_a_suffix(read, kicad, used, refs):
    suffixes = [field("Reference Suffix", text, hide=True) for text in ("_${Own}", "_B")]
    plan = read(box("A", "a", fields=suffixes[0] + field("Own", "A")), box("B", "b", 150, page="3", fields=suffixes[1]),
                below={"a": [symbol("R1_A", 50, 50, on={"A": "R1_A"}), symbol("U2", 90, 50, "AMP", on={"A": "U2"}),
                             symbol("R?", 50, 90, on={"A": "R?"})],
                       "b": [symbol("R1", 50, 50, on={"B": "R1"}),
                             symbol("U2_B", 90, 50, "AMP", unit=2, on={"B": "U2_B"})]},
                kicad=kicad, settings={"schematic": {"annotation": {"reused_sheet_suffixes": used}}})
    first, second = (s.symbols for s in plan.sheets[1:])
    assert [first[0].ref, second[0].ref, first[1].ref, second[1].ref, first[2].ref] == refs


@pytest.mark.parametrize("paper, size", [
    ('"A3"', (420, 297)), ('"A4" portrait', (210, 297)), ('"User" 300.5 100', (300.5, 100)), ('"B"', (431.8, 279.4))])
def test_a_page_has_the_size_that_the_file_says(read, paper, size):
    s = read(paper=paper).sheets[0]
    assert (s.width, s.height) == size


def test_the_title_block_is_filled_in_from_the_project_alone(read):
    plan = read(title='(title "${NAME} ${SHEETNAME} ${name}") (rev "${REVISION}") (date "2026-12-31") '
                      '(company "${PROJECTNAME}") (comment 1 "one") (comment 3 "${COMMENT1}")',
                settings={"text_variables": {"NAME": "Mixer", "REVISION": "B", "PROJECTNAME": "not this"}})
    s = plan.sheets[0]
    assert (s.title, s.rev, s.date, s.company) == ("Mixer Root ${name}", "B", "2026-12-31", "top")
    assert s.comments == ["one", "", "one"]


# ---------------------------------------------------------------- symbols
def test_only_the_placed_unit_of_a_part_is_drawn(read):
    s = read(symbol("U1", 50, 50, "AMP", unit=2)).sheets[0]
    (part,) = s.symbols
    assert (part.ref, part.unit, part.units, part.lib) == ("U1", 2, 3, "lib:AMP")
    assert [(p.number, p.name, p.type, p.x, p.y) for p in part.pins] == [
        ("7", "", "output", 60, 50), ("6", "-", "input", 40, 45), ("5", "+", "input", 40, 55)]
    assert words(s, "ref") == ["U1B"] and words(s, "pin") == ["7", "-", "6", "+", "5"]


def test_the_project_says_how_units_are_written(read):
    settings = {"schematic": {"subpart_first_id": ord("1"), "subpart_id_separator": ord(".")}}
    assert words(read(symbol("U1", 50, 50, "AMP", unit=2), settings=settings).sheets[0], "ref") == ["U1.2"]
    assert [schematic.unit_letter(n, {}) for n in (1, 26, 27, 52, 53)] == ["A", "Z", "AA", "AZ", "BA"]


def test_only_the_placed_body_style_is_drawn(read):
    gate = lib("GATE", BODY, pin(1, -5, 0), more=f'(symbol "GATE_1_2" {pin(1, -8, 0)}) (symbol "GATE_0_2" {BODY})')
    s = read(symbol("U1", 50, 50, "GATE"), symbol("U2", 90, 50, "GATE", more="(body_style 2)"), libs=[gate]).sheets[0]
    assert [[p.x for p in part.pins] for part in s.symbols] == [[45], [82]]


def test_a_symbol_with_a_drawing_of_its_own_on_the_sheet_gets_that(read):
    own = lib("R_1", "", pin(1, 0, 9, 270)).replace("lib:R_1", "R_1")
    s = read(symbol("R1", 50, 50, more='(lib_name "R_1")'), symbol("R2", 90, 50), libs=[R, own]).sheets[0]
    assert [[p.y for p in part.pins] for part in s.symbols] == [[41], [45, 55]]


def test_a_library_symbol_that_extends_another_one_has_its_drawing(read):
    child = '(symbol "lib:CHILD" (extends "R") (property "Reference" "R") (property "Value" "CHILD"))'
    (part,) = read(symbol("R1", 50, 50, "CHILD"), libs=[R, child]).sheets[0].symbols
    assert part.lib == "lib:CHILD" and [p.number for p in part.pins] == ["1", "2"]


def test_a_symbol_without_a_drawing_is_shown_as_a_box_and_said(read):
    plan = read(symbol("X1", 50, 50, "GONE"))
    (part,) = plan.sheets[0].symbols
    assert part.ref == "X1" and part.pins == [] and drawn(plan.sheets[0], "symbol") == [
        [(48.73, 48.73), (51.27, 48.73), (51.27, 51.27), (48.73, 51.27)]]
    assert plan.notes == ["/: the drawing of X1 (lib:GONE) is missing in top.kicad_sch, so its pins are not known"]


@pytest.mark.parametrize("angle, mirror, place", [
    (0, "", (3, -5)), (90, "", (-5, -3)), (180, "", (-3, 5)), (270, "", (5, 3)), (0, "x", (3, 5)), (0, "y", (-3, -5)),
    (90, "x", (-5, 3)), (90, "y", (5, -3))])
def test_a_symbol_is_turned_and_then_mirrored(read, angle, mirror, place):
    odd = lib("ODD", "", pin(1, 3, 5, 270))
    more = f"(mirror {mirror})" if mirror else ""
    (part,) = read(symbol("U1", 50, 50, "ODD", angle, more=more), libs=[odd]).sheets[0].symbols
    assert (part.pins[0].x - 50, part.pins[0].y - 50) == place


@pytest.mark.parametrize("number, pins", [
    ("[1,2,5-7]", "1 2 5 6 7"), ("[A1-A3]", "A1 A2 A3"), ("[B2]", "B2"), ("[1,,A 2]", "1 A_2"), ("1-3", "1-3"),
    ("[3-1]", "[3-1]"), ("[1,2-A3]", "[1,2-A3]"), ("[]", "[]"), ("[1-99999999]", "[1-99999999]")])
def test_pins_that_share_one_place_are_a_pin_each(read, number, pins):
    (part,) = read(symbol("U1", 50, 50, "STACK"), libs=[lib("STACK", "", pin(number, 0, 5))]).sheets[0].symbols
    assert [(p.number, p.x, p.y) for p in part.pins] == [(n, 50, 45) for n in pins.split(" ")]


@pytest.mark.parametrize("angle, own, numbers, braces", [
    (0, 0, [("1", 1, -2.83), ("2-4", 1, -1.18)], (-1.95, -3.68, 3.95, -1.18)),
    (90, 0, [("1", -2.83, -1), ("2-4", -1.18, -1)], (-3.68, -3.95, -1.18, 1.95)),
    (180, 0, [("1", -1, 1.18), ("2-4", -1, 2.83)], (-3.95, 0.33, 1.95, 2.83)),
    (270, 0, [("1", 1.18, 1), ("2-4", 2.83, 1)], (0.33, -1.95, 2.83, 3.95)),
    (0, 180, [("1", -1, -2.83), ("2-4", -1, -1.18)], (-3.95, -3.68, 1.95, -1.18))])     # it turns with the symbol
def test_the_numbers_of_a_stack_that_is_longer_than_its_pin_are_between_braces(read, angle, own, numbers, braces):
    stack = lib("STACK", "", pin("[1,2-4]", angle=own, length=2))
    s = read(symbol("U1", 50, 50, "STACK", angle), libs=[stack]).sheets[0]
    assert [(t.text, round(t.x - 50, 2), round(t.y - 50, 2)) for t in s.texts if t.layer == "pin"] == numbers
    line, left, right = drawn(s, "symbol")
    assert [round(v - 50, 2) for v in around(left + right)] == list(braces)
    assert s.symbols[0].box == around(line)                                     # which they do not make larger


@pytest.mark.parametrize("length, numbers, lines", [(5, ["[1,2]"], 1), (4.9, ["1", "2"], 3)])
def test_the_numbers_of_a_stack_that_is_shorter_than_its_pin_are_one_text(read, length, numbers, lines):
    s = read(symbol("U1", 50, 50, "STACK"), libs=[lib("STACK", "", pin("[1,2]", length=length))]).sheets[0]
    assert words(s, "pin") == numbers and len(drawn(s, "symbol")) == lines


@pytest.mark.parametrize("number, places", [
    (1, [("IN", -0.36, "bottom"), ("1", 0.36, "top")]),
    ("[1,2]", [("IN", -0.36, "bottom"), ("1", 1.18, "middle"), ("2", 2.83, "middle")])])
def test_a_number_is_under_the_line_if_the_name_is_on_it(read, number, places):
    ic = lib("IC", "", pin(number, name="IN"), head="(pin_names (offset 0))")
    s = read(symbol("U1", 50, 50, "IC"), libs=[ic]).sheets[0]
    assert [(t.text, round(t.y - 50, 2), t.level) for t in s.texts if t.layer == "pin"] == places


@pytest.mark.parametrize("shape, lines, foot", [
    ("line", [], 5), ("clock", [[(5, -1), (7, 0), (5, 1)]], 5), ("input_low", [[(3, 0), (3, -2), (5, 0)]], 5),
    ("clock_low", [[(5, -1), (7, 0), (5, 1)], [(3, 0), (3, -2), (5, 0)]], 5), ("output_low", [[(5, -2), (3, 0)]], 5),
    ("edge_clock_high", [[(5, -1), (3, 0), (5, 1)]], 3), ("non_logic", [[(6, 1), (4, -1)], [(6, -1), (4, 1)]], 5)])
def test_pins_have_the_shapes_that_kicad_draws(read, shape, lines, foot):
    size = 0.635                                                                # 25 mil
    s = read(symbol("U1", 50, 50, "IC"), libs=[lib("IC", "", pin(1, shape=shape, length=5 * size))]).sheets[0]
    seen = [[(round((x - 50) / size, 2), round((y - 50) / size, 2)) for x, y in line] for line in drawn(s, "symbol")]
    assert seen == [*lines, [(foot, 0), (0, 0)]]


def test_an_inverted_pin_has_a_ring(read):
    s = read(symbol("U1", 50, 50, "IC"), libs=[lib("IC", "", pin(1, shape="inverted", length=5))]).sheets[0]
    ring, line = drawn(s, "symbol")
    assert line == [(53.73, 50), (50, 50)]
    assert all(math.dist(p, (54.365, 50)) == pytest.approx(0.635, abs=0.001) for p in ring) and ring[0] == ring[-1]


def test_a_pin_has_the_function_that_was_chosen_for_it(read):
    cpu = lib("CPU", "", pin(1, name="PA0", kind="bidirectional", more='(alternate "MOSI" output inverted)')
              + pin(2, 5, name="PA1", more='(alternate "MISO" input line)'))
    chosen = f'(pin "1" (uuid "{ident("p")}") (alternate "MOSI"))'
    (part,) = read(symbol("U1", 50, 50, "CPU", more=chosen), libs=[cpu]).sheets[0].symbols
    assert [(p.name, p.type) for p in part.pins] == [("MOSI", "output"), ("PA1", "passive")]


def test_a_hidden_pin_is_known_and_not_drawn(read):
    ic = lib("IC", "", pin(1, 0, 5, name="A") + pin(2, 9, 0, kind="power_in", name="GND", more="(hide yes)"))
    s = read(symbol("U1", 50, 50, "IC"), libs=[ic]).sheets[0]
    assert [(p.number, p.hidden) for p in s.symbols[0].pins] == [("1", False), ("2", True)]
    assert words(s, "pin") == ["A", "1"] and len(drawn(s, "symbol")) == 1


def test_names_and_numbers_of_pins_can_be_hidden(read):
    libs = [lib(f"L{i}", "", pin(1, -5, 0, name="IN"), head=head)
            for i, head in enumerate(("(pin_names (hide yes))", "(pin_numbers (hide yes))", "(pin_names (offset 0))"))]
    for i, seen in enumerate((["1"], ["IN"], ["IN", "1"])):
        assert words(read(symbol("U1", 50, 50, f"L{i}"), libs=libs).sheets[0], "pin") == seen


def test_the_four_marks_of_a_part(read):
    """Not fitted, not in the parts list, not on the board and, from KiCad 10 on, not in the placement file."""
    marks = ["(in_bom yes) (on_board yes) (dnp yes)", "(in_bom no) (on_board yes) (dnp no)",
             "(in_bom yes) (on_board no) (dnp no)", "(in_bom yes) (on_board yes) (in_pos_files no) (dnp no)"]
    s = read(*(symbol(f"R{i}", 50 * i, 50, marks=text) for i, text in enumerate(marks))).sheets[0]
    assert [[p.dnp, p.nobom, p.offboard, p.nopos] for p in s.symbols] == [[i == k for k in range(4)] for i in range(4)]
    assert drawn(s, "dnp") == [[(-1, 45), (1, 55)], [(1, 45), (-1, 55)]]        # only R0 is crossed out


def test_what_is_said_of_a_box_holds_for_all_sheets_below_it(read):
    plan = read(box("A", "a", marks="(in_bom no) (on_board yes) (dnp yes)"),
                below={"a": [box("B", "b", on=["A"], page="3")], "b": [symbol("R1", 50, 50, on={"A/B": "R1"})]})
    (part,) = plan.sheets[2].symbols
    assert (part.dnp, part.nobom, part.offboard) == (True, True, False)


def test_a_rule_area_can_say_that_what_touches_it_is_not_fitted(read):
    off = "(in_bom yes) (on_board yes) (dnp yes)"
    ghost = lib("GHOST", BODY, pin(1, 0, 5, 270) + pin(2, 20, 0, 180, more="(hide yes)"))
    seen, hidden = (field("Note", "", 100, 100, hide=hide) for hide in (False, True))
    s = read(area(40, 40, 11, 5.5, off), area(95, 95, 10, 10, off), symbol("R1", 50, 50), symbol("R2", 50, 60),
             symbol("R3", 200, 50, fields=seen), symbol("R4", 200, 100, fields=hidden),
             symbol("R5", 80, 100, "GHOST"), libs=[*LIBS, ghost]).sheets[0]
    # a pin of R1 is in the first area. The second holds a field of R3 without a text, a hidden one and a hidden pin
    assert [p.ref for p in s.symbols if p.dnp] == ["R1", "R3"]
    assert len(drawn(s, "rule area")) == 2


@pytest.mark.parametrize("kicad, major, off", [(10, 0, False), (11, 0, True), (10, 10, False), (10, 11, True),
                                               (11, 10, True)])         # which KiCad 10 cannot open
def test_a_rule_area_holds_for_the_box_of_a_sheet_only_in_kicad_11(read, kicad, major, off):
    plan = read(area(95, 45, 10, 10, "(in_bom yes) (on_board yes) (dnp yes)"), box("A", "a"),
                below={"a": [symbol("R1", 50, 50, on={"A": "R1"})]}, kicad=kicad, major=major)
    assert plan.sheets[1].symbols[0].dnp == off


def test_power_symbols_are_no_parts_and_can_hold_for_one_sheet(read):
    s = read(symbol("#PWR1", 9, 9, "VCC", value="+5V"), symbol("#PWR2", 20, 9, "LOCAL"), symbol("R1", 50, 50),
             libs=[VCC, power("LOCAL", head="(power local)"), R]).sheets[0]
    assert [(p.value, p.power) for p in s.symbols] == [("+5V", True), ("LOCAL", "local"), ("R", False)]


@pytest.mark.parametrize("kicad, name", [(9, ""), (10, "~")])
def test_a_tilde_was_an_empty_text_until_kicad_10(read, kicad, name):
    ic = lib("IC", "", pin(1, 0, 5, name="~"))
    (part,) = read(symbol("U1", 50, 50, "IC", fields=field("Datasheet", "~")), libs=[ic], kicad=kicad).sheets[0].symbols
    assert (part.pins[0].name, part.datasheet) == (name, name)


def test_the_fields_that_every_symbol_has_are_kept_apart_from_the_others(read):
    fields = "".join(field(name, name.lower()) for name in ("Datasheet", "Description", "MPN", "Tolerance", "ki_fp"))
    (part,) = read(symbol("R1", 50, 50, value="10k", fields=fields)).sheets[0].symbols
    assert (part.value, part.datasheet, part.description) == ("10k", "datasheet", "description")
    assert part.fields == {"MPN": "mpn", "Tolerance": "tolerance"}


@pytest.mark.parametrize("kicad, major, value, path", [(9, 0, " 10 k ", "/A /"), (9, 9, " 10 k ", "/A /"),
                                                       (10, 0, "10 k", "/A/"), (9, 10, "10 k", "/A/")])
def test_the_fields_that_every_symbol_and_box_has_lose_the_blanks_at_their_ends_since_kicad_10(read, kicad, major, value,
                                                                                               path):
    plan = read(symbol("R1", 50, 50, value=" 10 k ", fields=field("MPN", " X ")), box("A ", " a"), below={"a": []},
                kicad=kicad, major=major)
    (part,) = plan.sheets[0].symbols
    assert (part.value, part.fields, plan.sheets[1].path) == (value, {"MPN": " X "}, path)


# ---------------------------------------------------------------- design variants
def test_a_symbol_says_what_the_design_variants_change(read):
    lite = '(variant (name "Lite") (dnp yes) (in_bom no) (field (name "Value") (value "1k")) ' \
           '(field (name "MPN") (value "X-${Rate}")))'
    same = '(variant (name "Lite") (dnp no) (in_bom yes) (on_board yes) (field (name "Value") (value "R")))'
    settings = {"schematic": {"variants": [{"name": "Lite", "description": "Without the radio"}, {"name": "Full"}]}}
    plan = read(symbol("R1", 50, 50, stored=lite, fields=field("MPN", "X-0") + field("Rate", "9")),
                symbol("R2", 90, 50, stored=same), settings=settings)
    first, second = plan.sheets[0].symbols
    assert plan.variants == {"Lite": "Without the radio", "Full": ""}
    assert first.variants == {"Lite": {"dnp": True, "nobom": True, "value": "1k", "fields": {"MPN": "X-9"}}}
    assert (first.value, first.dnp, first.nobom, first.fields["MPN"]) == ("R", False, False, "X-0")
    assert second.variants == {}


def test_the_variables_in_the_fields_are_filled_in_anew_for_every_variant(read):
    lite = '(variant (name "Lite") (dnp yes) (field (name "MPN") (value "M2")) (field (name "Gone") (value "x")))'
    fields = field("MPN", "M1") + field("Same", "${Rate}") + field("Note", "${VALUE}|${DNP}|${VARIANT}")
    (part,) = read(symbol("R1", 50, 50, value="${MPN}", stored=lite, fields=fields)).sheets[0].symbols
    assert (part.value, part.fields) == ("M1", {"MPN": "M1", "Same": "${Rate}", "Note": "M1||"})
    assert part.variants == {"Lite": {"dnp": True, "value": "M2", "fields": {"MPN": "M2", "Note": "M2|DNP|Lite"}}}


def test_a_variant_of_a_sheet_s_box_holds_for_all_below_it_but_says_nothing_about_the_board(read):
    plan = read(box("A", "a", stored='(variant (name "Lite") (dnp yes) (on_board no))'),
                below={"a": [symbol("R1", 50, 50, on={"A": "R1"}),
                             symbol("R2", 90, 50, on={"A": "R2"}, stored='(variant (name "Lite") (on_board no))')]})
    assert [s.variants for s in plan.sheets[1].symbols] == [{"Lite": {"dnp": True}},
                                                            {"Lite": {"dnp": True, "offboard": True}}]
    assert plan.variants == {"Lite": ""}


def test_early_files_of_kicad_10_hold_in_bom_of_a_variant_the_wrong_way_round(read):
    text = symbol("R1", 50, 50, stored='(variant (name "Lite") (in_bom yes))')
    assert read(text, kicad=20260101).sheets[0].symbols[0].variants == {"Lite": {"nobom": True}}
    assert read(text, kicad=20260306).sheets[0].symbols[0].variants == {}


# ---------------------------------------------------------------- text variables
def test_a_variable_stands_for_the_nearest_thing_that_has_the_name(read):
    names = ("OWN", "BOX", "UP", "TITLE", "PRO")
    asks = "|".join(f"${{{name}}}" for name in (*names, "NOBODY"))
    given = {name: "project" for name in names}
    plan = read(box("A", "a", fields=field("UP", "up") + field("BOX", "far")),
                below={"a": [box("B", "b", on=["A"], page="3", fields=field("BOX", "box ${UP}"))],
                       "b": sheet(symbol("R1", 50, 50, on={"A/B": "R1"}, value=asks, fields=field("Own", "mine")),
                                  note(asks), id="b", title='(title "Below")')},
                settings={"text_variables": given})
    assert plan.sheets[2].symbols[0].value == "mine|box up|up|Below|project|${NOBODY}"
    assert words(plan.sheets[2], "note") == ["project|box up|up|Below|project|${NOBODY}"]


def test_the_place_of_a_sheet_can_be_asked_for(read):
    asks = note("${SHEETNAME} ${SHEETPATH} ${#}/${##} ${SHEETFILE} ${FILENAME} ${PROJECTNAME} ${CURRENT_DATE}")
    plan = read(asks, box("A", "a"), below={"a": [asks]})
    today = datetime.date.today().isoformat()
    assert words(plan.sheets[0], "note") == [f"Root / 1/2 top.kicad_sch top.kicad_sch top {today}"]
    assert words(plan.sheets[1], "note") == [f"A /A/ 2/2 a.kicad_sch top.kicad_sch top {today}"]
    assert words(read(note("the ${SHEETNAME}"), kicad=9).sheets[0], "note") == ["the "]
    nameless = read(box("", "a"), below={"a": [note("the ${SHEETNAME}")]})
    assert words(nameless.sheets[1], "note") == ["the "]


def test_a_symbol_knows_its_own_names(read):
    asks = "${REFERENCE} ${SHORT_REFERENCE} ${UNIT} ${VALUE} ${FOOTPRINT_LIBRARY} ${FOOTPRINT_NAME} ${SYMBOL_NAME} " \
           "${DNP}${EXCLUDE_FROM_BOM}"
    s = read(symbol("U1", 50, 50, "AMP", unit=2, marks="(in_bom no) (on_board yes) (dnp yes)",
                    fields=field("Asks", asks)).replace('"Footprint" ""', '"Footprint" "SO:SOIC-8"')).sheets[0]
    assert s.symbols[0].fields == {"Asks": "U1B U1 B AMP SO SOIC-8 AMP DNPExcluded from BOM"}
    alone = symbol("R1", 50, 50, fields=field("Asks", "${FOOTPRINT_LIBRARY}|${FOOTPRINT_NAME}"))
    alone = alone.replace('"Footprint" ""', '"Footprint" "SOIC-8"')             # a footprint without its library
    assert read(alone).sheets[0].symbols[0].fields == {"Asks": "SOIC-8|"}


@pytest.mark.parametrize("who", ["R1", ident("R1.1"), f"{way()}/{ident('R1.1')}"])
def test_a_text_can_ask_for_a_field_of_a_part_by_its_reference_or_its_id(read, who):
    plan = read(symbol("R1", 50, 50, value="${Rate} k", fields=field("Rate", "10")),
                note(f"${{{who}:VALUE}} ${{{who}:Rate}}", 20, 20), note("${R9:VALUE} ${R1:Nothing}", 20, 40),
                settings={"text_variables": {"Rate": "wrong"}})
    assert words(plan.sheets[0], "note") == ["10 k 10", "${R9:VALUE} ${R1:Nothing}"] and plan.notes == []


def test_a_text_can_ask_for_a_field_of_a_sheet_s_box(read):
    plan = read(box("CH", "ch", fields=field("Gain", "20 dB")), note(f"${{{ident('CH')}:Gain}}"), below={"ch": []})
    assert words(plan.sheets[0], "note") == ["20 dB"]


def test_names_that_stand_for_themselves_do_not_loop(read):
    plan = read(symbol("R1", 50, 50, value="${VALUE}", fields=field("A", "${B}") + field("B", "${A}")),
                note("${TITLE}"), title='(title "a ${TITLE}")', settings={"text_variables": {"X": "${X}"}})
    assert plan.notes == [] and words(plan.sheets[0], "note") == ["${TITLE}"]


def test_a_global_label_names_the_other_sheets_that_have_it(read):
    refs = field("Intersheetrefs", "${INTERSHEET_REFS}", 30, 10, hide=True)
    here, there = (label("CLK", 10, 10, "global_label", fields=refs) for _ in range(2))
    settings = {"schematic": {"drawing": {"intersheets_ref_show": True, "intersheets_ref_own_page": False,
                                          "intersheets_ref_prefix": "[", "intersheets_ref_suffix": "]"}}}
    boxes = [box(name, "a", 30 * i, page=str(i + 2)) for i, name in enumerate("ABC")]
    assert [words(s, "field") for s in read(here, *boxes, below={"a": [there]}, settings=settings).sheets] == [
        ["[2,3,4]"], ["[1,3,4]"], ["[1,2,4]"], ["[1,2,3]"]]
    settings["schematic"]["drawing"].update(intersheets_ref_own_page=True, intersheets_ref_short=True)
    assert words(read(here, *boxes, below={"a": [there]}, settings=settings).sheets[0], "field") == ["[1..4]"]
    settings["schematic"]["drawing"].update(intersheets_ref_show=False)
    assert words(read(here, *boxes, below={"a": [there]}, settings=settings).sheets[0], "field") == []


# ---------------------------------------------------------------- wires and labels
def test_wires_are_cut_at_the_junctions_on_them(read):
    s = read(wire((0, 0), (30, 0)), wire((10, -5), (10, 5)), wire((40, 0), (40, 9)), junction(10, 0), junction(20, 0),
             junction(30, 0)).sheets[0]
    assert [(w.x1, w.y1, w.x2, w.y2) for w in s.wires] == [
        (0, 0, 10, 0), (10, 0, 20, 0), (20, 0, 30, 0), (10, -5, 10, 0), (10, 0, 10, 5), (40, 0, 40, 9)]
    assert len({w.uuid for w in s.wires}) == 3 and len(drawn(s, "junction")) == 3


def test_a_bus_entry_is_a_wire_and_a_bus_is_none(read):
    s = read(bus((0, 0), (30, 0)), entry(10, 0, 2.5, -2.5), wire((12.5, -2.5), (12.5, -9))).sheets[0]
    assert [(w.x1, w.y1, w.x2, w.y2, w.bus) for w in s.wires] == [
        (0, 0, 30, 0, True), (10, 0, 12.5, -2.5, False), (12.5, -2.5, 12.5, -9, False)]


def test_a_label_runs_the_way_that_its_alignment_says(read):
    turns = [(0, "left"), (90, "left"), (180, "right"), (270, "right")]
    s = read(*(label(f"LONG{i}", 100, 100, angle=angle, how=how) for i, (angle, how) in enumerate(turns))).sheets[0]
    assert [x.angle for x in s.labels] == [0, 90, 180, 270]
    middles = [((x.box[0] + x.box[2]) / 2 - 100, (x.box[1] + x.box[3]) / 2 - 100) for x in s.labels]
    assert ["right" if x > 2 else "up" if y < -2 else "left" if x < -2 else "down" if y > 2 else "" for x, y in middles
            ] == ["right", "up", "left", "down"]
    assert [(t.angle, t.align) for t in s.texts] == [(0, "left"), (90, "left"), (0, "right"), (90, "right")]


def test_labels_have_the_outlines_that_kicad_draws(read):
    s = read(label("A", 0, 0, "global_label", "passive"), door("B", 50, 0, shape="input"),
             box("CH", "ch", pins=box_pin("C", 100, 60, 180, "input")), below={"ch": []}).sheets[0]
    assert [x.kind for x in s.labels] == ["global", "sheet"] and [x.kind for x in s.boxes[0].pins] == ["pin"]
    globe, arrow, inwards = drawn(s, "label")
    assert len(globe) == 6 and (globe[0][1], globe[3][1]) == (1.27, -1.27)      # 1.27 mm text and its margin
    assert arrow == [(50, 0), (50.635, 0.635), (51.27, 0.635), (51.27, -0.635), (50.635, -0.635)]
    assert inwards == [(101.27, 60), (100.635, 60.635), (100, 60.635), (100, 59.365), (100.635, 59.365)]


def test_a_bus_label_names_what_its_alias_stands_for(read):
    text = '(bus_alias "I2C" (members "SDA" "SCL"))'
    s = read(label("{I2C}", 0, 0), label("M{I2C WP}", 0, 9), label("{SPI}", 0, 18), label("~{I2C}", 0, 27), head=text,
             settings={"schematic": {"bus_aliases": {"SPI": ["SCK"]}}}).sheets[0]
    assert [x.text for x in s.labels] == ["{SDA SCL}", "M{SDA SCL WP}", "{SCK}", "~{I2C}"]
    assert words(s, "label")[:2] == ["{I2C}", "M{I2C WP}"]                      # it is drawn as it is written


def test_a_net_class_flag_says_its_class(read):
    s = read(flag("HV ${N}", 10, 10), settings={"text_variables": {"N": "2"}}).sheets[0]
    assert [(x.kind, x.text) for x in s.labels] == [("class", "HV 2")] and words(s, "class") == ["HV 2"]
    stem, ring = drawn(s, "class")
    assert stem[0] == (10, 10) and all(6.9 < y < 8.1 for _, y in ring)


def test_the_box_of_a_sheet_has_its_names_and_pins(read):
    s = read(box("CH{slash}1", "ch", pins=box_pin("OUT", 120, 60, 0) + box_pin("IN{slash}A", 100, 60)),
             below={"ch": []}).sheets[0]
    (one,) = s.boxes
    assert (one.name, one.box, one.uuid) == ("CH/1", (100, 50, 120, 70), ident("CH{slash}1"))
    assert [(p.text, p.x, p.y, p.angle) for p in one.pins] == [("OUT", 120, 60, 180), ("IN{slash}A", 100, 60, 0)]
    assert words(s, "title") == ["CH/1", "File: ch.kicad_sch"] and words(s, "label") == ["OUT", "IN/A"]


# ---------------------------------------------------------------- texts and drawings
def test_a_text_has_its_size_angle_and_alignment(read):
    s = read(note("one\\ntwo ~{EN}", 20, 50, "right top", 90), "(text \"gone\" (at 1 1 0) (effects (hide yes)))",
             f'(text "big" (at 9 9 0) {font("", size=3, more="(bold yes) (italic yes)")})').sheets[0]
    one, two, big = s.texts
    assert (one.text, two.text, one.angle, one.align, one.level) == ("one", "two ~EN", 90, "right", "top")
    assert (one.x, two.x) == (20, pytest.approx(20 + 1.61 * 1.27))              # lines of a text that stands go right
    assert (big.size, big.bold, big.italic, one.bold) == (3, True, True, False)


@pytest.mark.parametrize("angle, mirror, text", [
    (0, "", (0, "left")), (90, "", (90, "left")), (180, "", (0, "right")), (270, "", (90, "right")),
    (0, "y", (0, "right")), (0, "x", (0, "left"))])
def test_a_field_of_a_turned_symbol_stays_readable(read, angle, mirror, text):
    more = f"(mirror {mirror})" if mirror else ""
    s = read(symbol("R1", 50, 50, angle=angle, more=more)).sheets[0]
    assert {(t.angle, t.align) for t in s.texts if t.layer in ("ref", "value")} == {text}


@pytest.mark.parametrize("angle, mirror, lies, stands", [
    (0, "", (0, "left", "top"), (90, "left", "top")), (90, "", (90, "left", "top"), (0, "right", "top")),
    (180, "", (0, "right", "top"), (90, "right", "top")), (270, "", (90, "right", "top"), (0, "left", "top")),
    (0, "x", (0, "left", "bottom"), (90, "right", "top")), (90, "x", (90, "right", "top"), (0, "right", "bottom")),
    (0, "y", (0, "right", "top"), (90, "left", "bottom")), (90, "y", (90, "left", "top"), (0, "left", "bottom"))])
def test_a_text_of_a_library_symbol_stays_readable_too(read, angle, mirror, lies, stands):
    texts = "".join(f'(text "{name}" (at 2 3 {tenths}) {font("left top")})'
                    for name, tenths in (("lies", 0), ("stands", 900)))
    s = read(symbol("U1", 50, 50, "T", angle, more=f"(mirror {mirror})" if mirror else ""),
             libs=[lib("T", texts, pin(1, 0, 5, 270))]).sheets[0]
    assert [(t.angle, t.align, t.level) for t in s.texts if t.layer == "symbol"] == [lies, stands]


def test_hidden_fields_are_known_and_not_drawn(read):
    s = read(symbol("R1", 50, 50, fields=field("MPN", "X-1", hide=True) + field("Rate", "1%", more="(show_name yes)")
                    + '(property "New" "n" (at 0 0 0) (hide yes) (effects (font (size 1 1))))')).sheets[0]
    assert s.symbols[0].fields == {"MPN": "X-1", "Rate": "1%", "New": "n"} and words(s, "field") == ["Rate: 1%"]


def test_a_text_box_breaks_its_lines_to_fit(read):
    text = "Some words that are too long for one line"
    s = read(f'(text_box "{text}" (at 10 10 0) (size 20 20) (margins 1 2 1 1) {PLAIN} {font("left top")})').sheets[0]
    assert [t.text for t in s.texts] == ["Some words that", "are too long for", "one line"]
    assert (s.texts[0].x, s.texts[0].y) == (11, 12) and drawn(s, "note") == [[(10, 10), (30, 10), (30, 30), (10, 30)]]


@pytest.mark.parametrize("how, angle, place", [
    ("left top", 0, (11, 12)), ("right bottom", 0, (27, 26)), ("", 0, (20, 20)),
    ("left top", 90, (11, 26)), ("right bottom", 90, (27, 12))])
def test_a_text_stands_where_its_box_says(read, how, angle, place):
    s = read(f'(text_box "A" (at 10 10 {angle}) (size 20 20) (margins 1 2 3 4) {PLAIN} {font(how)})').sheets[0]
    assert [(t.x, t.y, t.angle) for t in s.texts] == [(*place, angle)]


def test_a_table_has_its_texts_and_lines(read):
    def cell(text, x, y, span="1 1"):
        return f'(table_cell "{text}" (at {x} {y} 0) (size 10 5) (margins 1 1 1 1) (span {span}) {font("left top")})'

    cells = cell("A", 0, 0) + cell("B", 10, 0) + cell("C", 0, 5) + cell("covered", 10, 5, "0 0")
    s = read(f"(table (column_count 2) (border (external yes) (header yes)) (separators (rows no) (cols no)) "
             f"(cells {cells}))").sheets[0]
    assert words(s, "note") == ["A", "B", "C"]
    assert drawn(s, "note") == [[(10, 0), (10, 5)], [(0, 5), (10, 5)], [(10, 5), (20, 5)],      # under the header
                                [(0, 0), (20, 0), (20, 10), (0, 10)]]


def test_shapes_are_drawn_and_filled(read):
    filled = "(stroke (width 0.5) (type solid)) (fill (type outline))"
    s = read(f"(polyline (pts (xy 0 0) (xy 5 5)) {PLAIN})", f"(rectangle (start 0 0) (end 4 2) {filled})",
             f"(circle (center 50 50) (radius 10) {PLAIN})", f"(arc (start 0 10) (mid 7.071 7.071) (end 10 0) {PLAIN})",
             f"(bezier (pts (xy 0 0) (xy 0 9) (xy 9 9) (xy 9 0)) {PLAIN})",
             f"(ellipse (center 0 0) (major_radius 9) (minor_radius 3) (rotation_angle 90) {PLAIN})").sheets[0]
    line, rectangle, circle, arc, curve, ellipse = s.drawings
    assert (line.points, line.width, line.closed) == ([(0, 0), (5, 5)], pytest.approx(0.1524), False)
    assert (len(rectangle.points), rectangle.closed, rectangle.filled, rectangle.width) == (4, True, True, 0.5)
    assert circle.closed and all(math.dist(p, (50, 50)) == pytest.approx(10) for p in circle.points)
    assert not arc.closed and all(math.dist(p, (0, 0)) == pytest.approx(10, abs=1e-3) for p in arc.points)
    assert (arc.points[0], arc.points[-1]) == ((0, 10), (10, 0)) and max(y for _, y in curve.points) == 6.75
    assert max(x for x, _ in ellipse.points) == pytest.approx(3, abs=0.02)
    assert max(y for _, y in ellipse.points) == pytest.approx(9)


def test_a_rectangle_can_have_round_corners(read):
    (one,) = read(f"(rectangle (start 0 0) (end 4 2) (radius 0.5) {PLAIN})").sheets[0].drawings
    middles = [(0.5 if x < 2 else 3.5, 0.5 if y < 1 else 1.5) for x, y in one.points]
    assert one.closed and len(set(middles)) == 4
    assert all(math.dist(p, q) == pytest.approx(0.5) for p, q in zip(one.points, middles))


def test_a_line_that_the_file_switches_off_is_not_drawn(read):
    off = "(stroke (width -0.0001) (type default))"
    s = read(f"(rectangle (start 0 0) (end 4 2) {off} (fill (type none)))",
             f"(rectangle (start 0 0) (end 4 2) {off} (fill (type color) (color 9 9 9 1)))").sheets[0]
    assert [(d.filled, d.width) for d in s.drawings] == [(False, pytest.approx(0.1524))]        # a coloured area


def png(wide, high, dots=0):
    """The bytes of a PNG file. dots: for a metre."""
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 0, 0, 0, 0))
            + (chunk(b"pHYs", struct.pack(">IIB", dots, dots, 1)) if dots else b"")
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\x80" * wide) * high)) + chunk(b"IEND", b""))


def jpeg(wide, high, dots=0):
    """The head of a JPEG file. dots: for an inch."""
    return (b"\xff\xd8\xff\xe0" + struct.pack(">H5sHBHHBB", 16, b"JFIF\0", 257, dots > 0, dots or 1, dots or 1, 0, 0)
            + b"\xff\xdb\0\x04\0\0\xff\xc0" + struct.pack(">HBHH", 11, 8, high, wide) + b"\x01\x01\x11\0")


def image(data, x=50, y=50, scale=1):
    return f'(image (at {x} {y}) (scale {scale}) (uuid "{ident("image")}") (data "{base64.b64encode(data).decode()}"))'


@pytest.mark.parametrize("data, scale, size", [
    (png(300, 150), 1, (25.4, 12.7)), (png(300, 150), 0.5, (12.7, 6.35)),       # KiCad takes 300 dots for an inch
    (png(150, 75, 5906), 1, (25.4, 12.7)), (jpeg(100, 50, 100), 1, (25.4, 12.7)), (jpeg(300, 150), 1, (25.4, 12.7)),
    (png(99, 99, 3937), 1, (25.4, 25.4))])      # 100 dots for an inch, but KiCad counts them for a centimetre: 39
def test_a_picture_has_the_size_that_kicad_gives_it(read, data, scale, size):
    ((x, y, wide, high, link),) = read(image(data, 50, 50, scale)).sheets[0].images
    assert (wide, high) == pytest.approx(size) and (x + wide / 2, y + high / 2) == pytest.approx((50, 50))
    assert base64.b64decode(link.partition("base64,")[2]) == data


def test_a_picture_of_another_kind_is_said(read):
    assert read(image(b"GIF89a")).notes == [
        "top.kicad_sch: 1 item of the kind image could not be read and is not shown"]


# ---------------------------------------------------------------- places
@pytest.mark.parametrize("box, answer", [
    ((4, 4, 5, 5), True), ((-1, 4, 11, 5), True), ((-5, -5, 20, 20), True), ((10, 10, 12, 12), True),
    ((10.001, 10.001, 12, 12), False), ((8, 1, 9, 2), False), ((5, 5, 5, 5), True), ((-3, 9, 1, 13), True),
    ((5, 4, 6, 5), True), ((5.001, 4, 6, 5), False)])               # a corner on the slope, and one beside it
def test_a_box_touches_an_outline_if_they_share_a_place(box, answer):
    assert schematic.touches([(0, 0), (10, 10), (0, 10)], box) == answer


def test_references_are_sorted_as_people_count():
    assert sorted(["R10", "R2", "C1", "R1A", "R1"], key=schematic.natural) == ["C1", "R1", "R1A", "R2", "R10"]
