"""KiCad's reports as findings, with small made-up boards, sheets and reports. test_rules_kicad.py has real ones."""
import datetime
import itertools
import json
import math
import os
import random
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_review import model as m
from kicad_review import rules
from kicad_review.errors import ReviewError
from kicad_review.schematic import Pin

LAYERS = [m.Layer("F.Cu", "Top", "copper", "front"), m.Layer("In1.Cu", "In1.Cu", "copper", "inner"),
          m.Layer("B.Cu", "B.Cu", "copper", "back"), m.Layer("F.SilkS", "F.Silkscreen", "silk", "front"),
          m.Layer("Edge.Cuts", "Edge.Cuts", "edge")]


def square(x, y, half=.5):
    return ("poly", [(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)])


def pad(number, x, y, net, layers=("F.Cu",), **more):
    return m.Pad(number, net, x=x, y=y, layers=layers, copper=[square(x, y)], uuid=f"pad-{number}-{x}-{y}", **more)


@pytest.fixture
def board():
    """40 x 30 mm. U5 has three pads and a plated pin, H1 is a bare hole, C1 lies on the back."""
    b = m.Board(Path("motor.kicad_pcb"), layers=LAYERS)
    b.footprints = [
        m.Footprint("U5", "MCU", x=10, y=10, uuid="u5", body=[(8, 8), (14, 8), (14, 12), (8, 12)], pads=[
            pad("1", 9, 10, "VCC"), pad("2", 11, 10, "GND"), pad("3", 13, 10, "/CPU/~{RST}"),
            m.Pad("4", "GND", x=13, y=12, kind="through", layers=("F.Cu", "In1.Cu", "B.Cu"),
                  copper=[("circle", 13, 12, .8)], hole=(13, 12, 1.0, 1.0, 0), uuid="pad-4")]),
        m.Footprint("H1", x=30, y=25, uuid="h1", pads=[
            m.Pad("", kind="hole", x=30, y=25, hole=(30, 25, 4, 2, 0), uuid="pad-h1")]),
        m.Footprint("C1", "100n", "Cap:C_0402", x=20, y=20, side="back", uuid="c1",
                    body=[(18, 19), (22, 19), (22, 21), (18, 21)],
                    pads=[pad("1", 19, 20, "VCC", ("B.Cu",)), pad("2", 21, 20, "unconnected-(C1-Pad2)", ("B.Cu",))],
                    texts=[m.Text("F.SilkS", "C1", 20, 18, uuid="ref-c1")])]
    b.tracks = [
        m.Track("GND", "F.Cu", .2, [(0, 5), (40, 5)], "long"),                       # runs along y = 5
        m.Track("VCC", "F.Cu", .2, [(20, 5.3), (30, 5.3)], "beside"),                # beside it from x = 20 to 30
        m.Track("VCC", "F.Cu", .2, [(20, 15), (25, 5.5), (30, 15)], "arc"),          # an arc with its top at (25, 5.5)
        m.Track("GND", "F.Cu", .2, [(11, 10), (11, 20)], "loose")]                   # from pad 2 of U5 into nothing
    b.vias = [m.Via("GND", 35, 20, .8, .4, "F.Cu", "B.Cu", uuid="via-1"),
              m.Via("GND", 35.7, 20, .8, .4, "F.Cu", "B.Cu", uuid="via-2")]
    b.zones = [m.Zone("GND", "", ("F.Cu", "B.Cu"), [(0, 0), (40, 0), (40, 30), (0, 30)], uuid="zone", filled=True,
                      fills=[("B.Cu", [(15, 15), (25, 15), (25, 25), (19.7, 25), (19.7, 19.4), (15, 19.4)])])]
    b.drawings = [m.Drawing("Edge.Cuts", [(0, 0), (0, 30)], uuid="edge"),
                  m.Drawing("F.SilkS", [(5, 5), (5, 8)], width=.1, uuid="line")]
    return b


@pytest.fixture
def parts(board):
    """In another order than the footprints, and with R9, which is not on the board."""
    pins = [[(p.number, p.name, p.net, p.type) for p in fp.pads] for fp in board.footprints]
    return [m.Part("C1", "100n", footprint=2, symbols=[(1, 0)], pins=pins[2]),
            m.Part("U5", "MCU", footprint=0, symbols=[(0, 0)], pins=pins[0]), m.Part("H1", footprint=1),
            m.Part("R9", "10k", symbols=[(1, 1)], pins=[("1", "", "GND", "passive")])]


def item(uuid="", text="Something [GND] on F.Cu", x=0.0, y=0.0):
    return {"uuid": uuid, "description": text, "pos": {"x": x, "y": y}}


def entry(rule, *uuids, text="Some rule", severity="error", **more):
    return {"type": rule, "severity": severity, "description": text,
            "items": [u if isinstance(u, dict) else item(u) for u in uuids], **more}


def report(*violations, missing=(), parity=(), **more):
    return {"source": "motor.kicad_pcb", "date": "2026-12-31T12:00:00", "kicad_version": "10.0.9",
            "coordinate_units": "mm", "included_severities": ["error", "exclusion", "warning"],
            "violations": [*violations], "unconnected_items": [*missing], "schematic_parity": [*parity], **more}


def erc_report(*violations, path="/", ids="/r", **more):
    about = {k: v for k, v in report().items() if k not in ("violations", "unconnected_items", "schematic_parity")}
    return {**about, "source": "motor.kicad_sch",
            "sheets": [{"path": path, "uuid_path": ids, "violations": list(violations)}], **more}


def one(board, parts, *uuids, rule="clearance", schematic=None, **more):
    f, = rules.drc(report(entry(rule, *uuids, **more)), board, parts, schematic)
    return f


def places(f):
    return [(round(p.x, 3), round(p.y, 3), p.layer) for p in f.places]


# ---------------------------------------------------------------- a report from a file
def file(tmp_path, content):
    path = tmp_path / "report.json"
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def refusal(path, kind="drc"):
    with pytest.raises(ReviewError) as e:
        rules.load(path, kind)
    assert "\n" not in str(e.value)
    return str(e.value)


def test_a_report_is_read(tmp_path):
    assert rules.load(file(tmp_path, json.dumps(report())), "drc") == report()
    assert rules.load(file(tmp_path, b"\xef\xbb\xbf" + json.dumps(report()).encode()), "drc") == report()


def test_a_report_that_is_not_there_is_refused(tmp_path):
    assert "none.json cannot be read: " in refusal(tmp_path / "none.json")


def test_a_report_as_text_is_refused_and_the_right_command_is_named(tmp_path):
    said = refusal(file(tmp_path, "** Drc report for motor.kicad_pcb **\n** Created on 2026-12-31 **\n"))
    assert "is a report as text" in said
    assert "kicad-cli pcb drc --format json --severity-all --schematic-parity --all-track-errors -o drc.json" in said
    said = refusal(file(tmp_path, "ERC report (2026-12-31, Encoding UTF8)\n"), "erc")
    assert "kicad-cli sch erc --format json" in said


@pytest.mark.parametrize("content", [
    "", "[]", "{}", "3", '{"violations": 3}', json.dumps(report(entry("a", "b")))[:200], "[" * 200000,
    '{"violations": "Größe"}'.encode("latin-1"), json.dumps(report()).encode("utf-16")])
def test_what_is_no_report_is_refused(tmp_path, content):
    assert "is damaged or not a report of KiCad's DRC: make one with" in refusal(file(tmp_path, content))


GONE = object()


@pytest.mark.parametrize("path, value", [
    *(((key,), GONE) for key in ("source", "kicad_version", "coordinate_units", "included_severities", "violations",
                                 "unconnected_items", "schematic_parity")),
    (("violations",), None), (("unconnected_items",), {}), (("kicad_version",), "new"), (("coordinate_units",), ["mm"]),
    (("included_severities",), "error"), (("ignored_checks",), [{}]), (("violations", 0), 1),
    (("violations", 0, "severity"), GONE), (("violations", 0, "description"), None), (("violations", 0, "items"), GONE),
    (("violations", 0, "items", 0), "b"), (("violations", 0, "items", 0, "uuid"), []),
    (("violations", 0, "items", 0, "pos"), []), (("violations", 0, "items", 0, "pos", "x"), "1"),
    (("violations", 0, "items", 0, "pos", "x"), math.nan), (("violations", 0, "pos"), {"x": 1})])
def test_a_report_with_something_missing_or_wrong_in_it_is_refused(tmp_path, path, value):
    """Not read as if nothing had been found."""
    whole = here = report(entry("a", "b"))
    for key in path[:-1]:
        here = here[key]
    if value is GONE:
        del here[path[-1]]
    else:
        here[path[-1]] = value
    assert "is damaged or not a report of KiCad's DRC" in refusal(file(tmp_path, json.dumps(whole)))


def test_an_electrical_report_without_a_sheet_is_refused(tmp_path):
    assert rules.load(file(tmp_path, json.dumps(erc_report())), "erc") == erc_report()
    for sheets in ([], [{"path": "/", "uuid_path": "/r"}], [{"violations": []}], {}):
        assert "not a report of KiCad's ERC" in refusal(file(tmp_path, json.dumps(erc_report(sheets=sheets))), "erc")


def test_a_report_of_the_other_kind_is_refused(tmp_path):
    assert "is a report of KiCad's ERC, not of its DRC: give it with --erc" in refusal(file(tmp_path, '{"sheets": []}'))
    assert "give it with --drc" in refusal(file(tmp_path, json.dumps(report())), "erc")


def test_a_report_of_an_older_kicad_is_refused(tmp_path):
    path = file(tmp_path, json.dumps(report(kicad_version="8.0.9")))
    assert refusal(path) == "report.json is of KiCad 8.0.9, which is too old: make one with KiCad 9, 10 or 11"


def test_units_that_are_not_known_are_refused(tmp_path):
    assert "'furlong', which is not known" in refusal(file(tmp_path, json.dumps(report(coordinate_units="furlong"))))


# ---------------------------------------------------------------- is it of this board as it is now?
@pytest.fixture
def saved(tmp_path):
    """A board that was saved at 12:00:00.7 on this computer."""
    path = tmp_path / "motor.kicad_pcb"
    path.write_text("", encoding="utf-8")
    os.utime(path, (0, datetime.datetime(2026, 12, 31, 12).timestamp() + .7))
    return path


def test_a_report_made_after_the_board_was_saved_fits(saved):
    assert rules.fits(report(), saved, "drc") == "", "in the same second"
    assert rules.fits(report(source="C:\\work\\Motor.kicad_pcb"), saved, "drc") == ""


def test_an_older_report_does_not_fit(saved):
    said = rules.fits(report(date="2026-12-31T11:59:59"), saved, "drc")
    assert said == "it is from 2026-12-31 11:59, and motor.kicad_pcb was changed after that, 2026-12-31 12:00"


def test_a_date_with_a_zone_is_understood(saved):
    moment = datetime.datetime(2026, 12, 31, 12).astimezone(datetime.timezone(datetime.timedelta(hours=5)))
    assert rules.fits(report(date=moment.strftime("%Y-%m-%dT%H:%M:%S%z")), saved, "drc") == ""
    earlier = moment - datetime.timedelta(minutes=1)
    assert rules.fits(report(date=earlier.strftime("%Y-%m-%dT%H:%M:%S%z")), saved, "drc") != ""


def test_a_change_of_another_file_it_depends_on_counts(saved, tmp_path):
    own_rules = tmp_path / "motor.kicad_dru"
    own_rules.write_text("", encoding="utf-8")
    assert "motor.kicad_dru was changed after that" in rules.fits(report(), saved, "drc", [own_rules])
    (tmp_path / "motor.kicad_pro").write_text("{}", encoding="utf-8")         # it holds the limits and the severities
    assert "motor.kicad_pro was changed after that" in rules.fits(report(), saved, "drc")


def test_a_report_without_a_date_or_without_warnings_does_not_fit(saved):
    for date in ("", "yesterday", None, "9999-12-31T23:59:59"):
        assert "does not say when" in (said := rules.fits(report(date=date), saved, "drc")) or "still to come" in said
    assert "leaves out errors or warnings" in rules.fits(report(included_severities=["error"]), saved, "drc")
    assert rules.fits(report(included_severities=["error", "warning"]), saved, "drc") == ""


def test_a_report_from_the_future_does_not_fit(saved, monkeypatch):
    """KiCad 10 and 11 do not write their time zone, so one from further east may seem newer than the board is."""
    now = datetime.datetime(2026, 12, 31, 12).timestamp()
    monkeypatch.setattr(rules.time, "time", lambda: now)
    assert "2026-12-31 14:00, which is still to come" in rules.fits(report(date="2026-12-31T14:00:00"), saved, "drc")
    assert rules.fits(report(date="2026-12-31T12:01:00"), saved, "drc") == "", "no two clocks are quite the same"


def test_a_report_of_another_board_is_refused(saved):
    with pytest.raises(ReviewError, match="the DRC report is of pump.kicad_pcb, not of motor.kicad_pcb"):
        rules.fits(report(source="pump.kicad_pcb"), saved, "drc")


def test_the_report_of_another_board_with_the_same_name_is_refused(board, parts):
    others = [entry("clearance", f"other-{i}", f"other-{i + 1}", severity="warning") for i in range(4)]
    with pytest.raises(ReviewError, match="the DRC report is of another board that is called motor.kicad_pcb as well"):
        rules.drc(report(*others), board, parts)
    assert len(rules.drc(report(*others[:3]), board, parts)) == 3, "too few to be sure"
    assert len(rules.drc(report(*others, entry("clearance", "long")), board, parts)) == 5
    board.tracks[0].uuid = ""                                   # KiCad makes up an id for what has none
    assert len(rules.drc(report(*others), board, parts)) == 4


# ---------------------------------------------------------------- ids and severity
def test_an_id_stays_while_the_numbers_and_the_order_change(board, parts):
    a = one(board, parts, "long", "beside", text="Clearance violation (clearance 0.2 mm; actual 0.1 mm)")
    b = one(board, parts, "beside", "long", text="Clearance violation (clearance 0.2 mm; actual 0.15 mm)")
    assert a.id == b.id and a.id.startswith("DRC-clearance-") and len(a.id) == len("DRC-clearance-") + 8
    assert a.id != one(board, parts, "long", "arc").id
    assert a.id[-8:] != one(board, parts, "long", "beside", rule="creepage").id[-8:]


@pytest.mark.parametrize("rule, items", [("connection_width", ["zone"]), ("clearance", ["zone", "via-1"])])
def test_equal_violations_are_told_apart(board, parts, rule, items):
    some = rules.drc(report(*[entry(rule, *items)] * 3), board, parts)
    assert [f.id.count("-") for f in some] == [2, 3, 3] and len({f.id for f in some}) == 3


def test_a_decision_about_one_neck_of_a_zone_never_goes_over_to_another(board, parts):
    def ids(*places):
        necks = [entry("connection_width", "zone", pos={"x": x, "y": 4}, layer="B.Cu") for x in places]
        return {f.places[0].x: f.id for f in rules.drc(report(*necks), board, parts)}
    all_three = ids(4, 12, 30)
    assert len(set(all_three.values())) == 3 and ids(30, 4, 12) == all_three, "whatever the order of KiCad's list"
    assert ids(12, 30) == {12: all_three[12], 30: all_three[30]} and ids(30) == {30: all_three[30]}

    def widths(*actual):                                    # KiCad 9 and 10 only say how narrow it is
        necks = [entry("connection_width", "zone", text=f"Too narrow (needs 0.3 mm; actual {x} mm)") for x in actual]
        return [f.id for f in rules.drc(report(*necks), board, parts)]
    assert widths(.1, .2)[1] == widths(.2)[0] != widths(.1)[0]


def test_a_decision_about_a_via_on_one_layer_does_not_go_over_to_another_layer(board, parts):
    def ids(*layers):
        close = [entry("clearance", "zone", "via-1", pos={"x": 35, "y": 20}, layer=x) for x in layers]
        return [f.id for f in rules.drc(report(*close), board, parts)]
    both = ids("Top", "B.Cu")
    assert len({*both, *ids("Top")}) == 3 and ids("B.Cu", "Top") == both[::-1]


def test_what_has_no_id_in_the_file_gives_the_same_finding_on_every_run(board, parts, schematic):
    """KiCad makes up an id for it each time it reads the file: for the board itself, for the pins of some sheets."""
    def outline(name, x=0):
        return one(board, parts, item(name, "PCB", x), rule="invalid_outline").id
    assert outline("made-up-1") == outline("made-up-2") != outline("made-up-1", 5)
    assert one(board, parts, item("made-up-1", "PCB"), rule="invalid_outline").title == "Some rule"
    assert one(board, parts, {"description": "PCB"}, rule="invalid_outline").id == outline("")

    def pin(name, x=80, text="Symbol U5 Pin 3 [Input, Line]"):
        f, = electrical(schematic, entry("pin_not_driven", item(name, text, x, 46.99)), parts=PARTS)
        return f.id
    assert pin("made-up-1") == pin("made-up-2") == pin("", text="Symbol U5 Pin 3 [Eingang, Linie]") != pin("", 40)


def test_a_missing_connection_is_the_same_whichever_of_the_items_at_its_ends_kicad_names(board, parts):
    """Of a pad, a via and some tracks that end at one point it names any, and the two ends in any order."""
    board.tracks += [m.Track("GND", layer, .2, points, name) for name, layer, points in (
        ("a", "F.Cu", [(35, 20), (35, 28)]), ("b", "F.Cu", [(11, 20), (11.5, 24), (9, 26)]),
        ("0", "B.Cu", [(11, 20), (5, 20)]))]

    def one(*ends):
        f, = rules.drc(report(missing=[entry("unconnected_items", *ends)]), board, parts)
        return f.id, f.title, places(f)

    def every(some, others):
        return [one(*ends) for pair in itertools.product(some, others) for ends in (pair, pair[::-1])]
    down, *same = every(("loose", "b"), ("via-1", "a"))
    assert down[1] == "GND: no connection from via of GND to track of GND" and all(x == down for x in same)
    board.vias.append(m.Via("GND", 5, 10, .8, .4, "F.Cu", "B.Cu", uuid="via-3"))
    up, *same = every(("loose", "pad-2-11-10"), ("via-3",))
    assert up[1] == "GND: no connection from pad 2 of U5 to via of GND" and all(x == up for x in same)
    others = {one("0", "via-1")[0], one("via-3", "via-1")[0], one("loose", "via-2")[0]}
    assert len({down[0], up[0], *others}) == 5, "other gaps, a track that only ends below it, and a via close by"
    assert "zone of GND" in one("loose", item("zone", "Zone [GND] on F.Cu", 35, 20))[1]


def test_a_teardrop_that_kicad_has_made_anew_is_that_of_its_net_and_layer_at_its_place(board, parts):
    """KiCad 10 and 11 give it another id on every run, and its editor writes another one into the file."""
    def drop(name, net, layer, y):
        area = [(24, y), (26, y), (25, y + .5)]
        return m.Zone(net, "", (layer,), area, [(layer, area)], True, teardrop=True, uuid=name)
    board.zones += [drop("other", "VCC", "F.Cu", 5.6), drop("back", "/A{slash}B", "B.Cu", 5.6),
                    drop("next", "/A{slash}B", "F.Cu", 6.2), drop("its", "/A{slash}B", "F.Cu", 5.8),
                    drop("far", "/A{slash}B", "F.Cu", 7.5)]
    f = one(board, parts, "beside", item("new", "Teardrop [/A/B] on Top", 24, 5.6))
    assert f.title == "Track of VCC too close to teardrop of A/B" and f.nets == ["VCC", "/A{slash}B"]
    assert places(f) == [(25, 5.6, "F.Cu")], "between the two, and not at the place that KiCad gives"
    assert f.id == one(board, parts, "beside", item("its", "Teardrop [/A/B] auf Top", 24, 5.6)).id
    assert f.id != one(board, parts, "beside", item("new", "Teardrop [/A/B] on Top", 24, 7.5)).id
    for text, x in ("Teardrop [GND] on Top", 24), ("Teardrop [/A/B] on Top", 9), ("Teardrop [/A/B] on In1.Cu", 24):
        assert one(board, parts, "beside", item("new", text, x, 5.6)).nets == ["VCC"], "there is none"


def test_errors_block_and_warnings_do_not(board, parts):
    assert one(board, parts, "long", "beside").blocks
    f = one(board, parts, "long", "beside", severity="warning")
    assert f.severity == "medium" and not f.blocks
    assert f.id != one(board, parts, "long", "beside").id, "who accepted a warning has not accepted an error"


def test_a_missing_connection_blocks_whatever_the_project_says(board, parts):
    f, = rules.drc(report(missing=[entry("unconnected_items", "via-1", "pad-4", severity="warning")]), board, parts)
    assert f.blocks and f.title == "GND: no connection from pad 4 of U5 to via of GND"
    board.footprints[0].pads[3].net = board.vias[0].net = "/usb/d+"
    f, = rules.drc(report(missing=[entry("unconnected_items", "via-1", "pad-4")]), board, parts)
    assert f.title == "d+: no connection from pad 4 of U5 to via of d+", "a net keeps the letters it has"


def test_what_was_excluded_in_kicad_is_accepted_with_its_comment(board, parts):
    f = one(board, parts, "long", "beside", excluded=True, comment="On purpose")
    assert not f.blocks and f.status == "accepted"
    assert f.decision == {"decision": "accept", "reason": "On purpose", "by": "excluded in KiCad", "date": "", "said": ""}
    assert one(board, parts, "long", "beside", excluded=True).decision["reason"] == "no reason given"


# ---------------------------------------------------------------- where it is
def test_a_pad_too_close_to_the_edge_is_shown_at_the_pad(board, parts):
    board.footprints[0].pads[0].copper = [square(.6, 10)]
    f = one(board, parts, "edge", "pad-1-9-10", rule="copper_edge_clearance")
    assert places(f) == [(.05, 10, "F.Cu")] and f.title == "Pad 1 of U5 too close to the edge of the board: 0.1 mm apart"


def test_two_tracks_side_by_side_are_shown_in_the_middle_of_the_stretch(board, parts):
    assert places(one(board, parts, "long", "beside")) == [(25, 5.15, "F.Cu")]


def test_an_arc_is_measured_along_the_arc(board, parts):
    (x, y, layer), = places(one(board, parts, "long", "arc"))
    assert (x, layer) == (pytest.approx(25, abs=.2), "F.Cu") and y == pytest.approx(5.25, abs=.01)


def test_the_ends_of_a_missing_connection_get_a_place_each(board, parts):
    f, = rules.drc(report(missing=[entry("unconnected_items", "pad-4", "via-1")]), board, parts)
    (x1, y1, _), (x2, y2, _) = places(f)
    assert math.dist((x1, y1), (13, 12)) == pytest.approx(.8, abs=.01), "on the edge of the pad"
    assert math.dist((x2, y2), (35, 20)) == pytest.approx(.4, abs=.01), "on the edge of the via"


def test_a_pad_and_a_zone_are_measured_where_the_zone_is_poured(board, parts):
    assert places(one(board, parts, "zone", "pad-1-19-20")) == [(19, 19.45, "B.Cu")]


def test_a_pad_inside_a_zone_is_shown_at_the_pad(board, parts):
    board.zones[0].fills = [("B.Cu", [(15, 15), (25, 15), (25, 25), (15, 25)])]
    assert places(one(board, parts, "zone", "pad-1-19-20", rule="shorting_items")) == [(19, 20, "B.Cu")]


def test_holes_are_measured_from_their_walls(board, parts):
    assert places(one(board, parts, "via-1", "via-2", rule="hole_to_hole")) == [(35.35, 20, "")]
    board.vias[0].x, board.vias[0].y = 27.5, 25
    f = one(board, parts, "via-1", "pad-h1", rule="hole_to_hole")
    assert places(f) == [(27.85, 25, "")]
    assert f.title == "Via of GND and a hole of H1 are drilled too close to each other"


def test_a_loose_track_is_shown_at_its_loose_end(board, parts):
    f = one(board, parts, "loose", rule="track_dangling", severity="warning")
    assert places(f) == [(11, 20, "F.Cu")] and f.title == "Track of GND has a loose end"


def test_kicad_11_says_itself_where_it_is(board, parts):
    f = one(board, parts, "long", "beside", pos={"x": 21, "y": 5.1}, layer="Top")
    assert places(f) == [(21, 5.1, "F.Cu")], "the board calls this layer Top"


def test_a_violation_somewhere_in_a_zone_has_no_place_unless_kicad_gives_one(board, parts):
    f = one(board, parts, "zone", rule="isolated_copper")
    assert f.places == [] and f.nets == ["GND"] and "does not say where" in f.advice
    f = one(board, parts, "zone", rule="isolated_copper", pos={"x": 3, "y": 4}, layer="B.Cu")
    assert places(f) == [(3, 4, "B.Cu")]


def test_something_that_is_not_known_keeps_kicads_words_and_place(board, parts):
    f = one(board, parts, item("new", "Dimension '12 mm' on User.Drawings", 3, 4), rule="new_rule_of_kicad_12")
    assert places(f) == [(3, 4, "")] and f.group == "New rule of kicad 12" and f.title == "Some rule: Dimension '12 mm'"
    assert one(board, parts).places == [], "KiCad has violations without items"
    assert one(board, parts, item("", "PCB text 'two\nlines' on F.Cu")).title == "Some rule: PCB text 'two lines'"


@pytest.mark.parametrize("unit, size", [("mm", 1), ("in", 25.4), ("mils", .0254)])
def test_reports_in_other_units_give_the_same_findings(board, parts, unit, size):
    text = f"Clearance violation (netclass 'Default' clearance {.2 / size:.4f} {unit}; actual {.127 / size:.4f} {unit})"
    near, unknown = entry("clearance", "long", "beside", text=text), item("new", "Something", 25.4 / size, 50.8 / size)
    a, b = rules.drc(report(near, entry("x", unknown), coordinate_units=unit), board, parts)
    needs = .2007 if unit == "in" else .2               # it says 0.0079 inches
    assert a.title == f"Track of GND too close to track of VCC: 0.127 mm, needs {needs} mm"
    assert places(a) == [(25, 5.15, "F.Cu")] and places(b) == [(25.4, 50.8, "")]


# ---------------------------------------------------------------- in plain words
@pytest.mark.parametrize("text, said", [
    ("(netclass 'Default' clearance 0.2000 mm; actual 0.1234 mm)", ": 0.1234 mm, needs 0.2 mm"),
    ("(board minimum clearance 0.3000 mm; actual 0.0000 mm)", ": 0 mm, needs 0.3 mm"),
    ("( clearance 0.1000 mm; actual < 0)", ": less than 0, needs 0.1 mm"),
    ("(rule 'max speed' max length 10.0000 mm; actual 12.5000 mm)", ": 12.5 mm, at most 10 mm"),
    ("(board setup constraints maximum gap 0,2000 mm; actual 0,2500 mm)", ": 0.25 mm, at most 0.2 mm"),
    ("(layer F.Cu; zone min spoke count 2; actual 1)", ": 1, needs 2"),
    ("(rule 'x' max skew 1.0000 mm; actual 2.0000 mm; target net length 50.0000 mm (from A); actual 52.0000 mm)",
     ": 2 mm, at most 1 mm"),
    ("(board setup constraints min width 0.1000 mm; actual 9.9e-05 mm)", ": 0.0001 mm, needs 0.1 mm"),
    ("(Netzklasse 'Default' Freiraum 0,2000 mm; tatsächlich 0,1234 mm)", ": 0.1234 mm, needs 0.2 mm"),
    ("（规则 'x' 最大孔徑 0.2000 mm；實際 0.3000 mm）", ": 0.3 mm, at most 0.2 mm"),
    ("(expected 'Through hole'; actual 'SMD')", ""), ("", "")])
def test_the_measured_value_and_its_limit_are_taken_from_kicads_text(text, said):
    assert rules._values(f"Some violation {text}", 1.0) == said


def test_a_part_is_named_with_its_value_if_that_says_more():
    assert [rules.called("R1", value) for value in ("10k", "R1", "~", "")] == ["R1 (10k)", "R1", "R1", "R1"]
    assert rules.joins(["VCC", "GND"]) == ", and joins VCC and GND" and rules.joins(["A", "B", "C"]) == ", and joins 3 nets"


@pytest.mark.parametrize("rule, items, title", [
    ("shorting_items", ["loose", "pad-1-9-10"], "Track of GND is shorted to pad 1 of U5 (VCC)"),
    ("silk_over_copper", ["ref-c1", "pad-1-19-20"], "The reference of C1 cut by the mask opening of pad 1 of C1"),
    ("silk_edge_clearance", ["edge", "line"], "Drawing on F.Silkscreen cut by the edge of the board"),
    ("starved_thermal", ["zone", "pad-4"], "Pad 4 of U5 has too few spokes to zone of GND"),
    ("via_dangling", ["via-1"], "Via of GND joins nothing, or only on one layer"),
    ("silk_over_copper", ["line"], "Some rule: drawing on F.Silkscreen")])
def test_a_title_says_what_and_where(board, parts, rule, items, title):
    assert one(board, parts, *items, rule=rule).title == title


def test_what_kicad_gives_no_number_for_is_measured_here(board, parts):
    """Else a decision about it would still hold when it has become worse."""
    board.footprints[2].body = [(13.9, 11), (17.9, 11), (17.9, 13), (13.9, 13)]
    assert one(board, parts, "u5", "c1", rule="courtyards_overlap").title == \
        "U5 and C1 overlap by at most 0.1 x 1 mm, their middles are 5.29 mm apart", "one can move inside the other"
    board.drawings[0].width = .1                            # the edge is the middle of its line
    board.zones[0].fills = [("B.Cu", [(.25, 1), (9, 1), (9, 9), (.25, 9)])]
    assert one(board, parts, "edge", "zone", rule="copper_edge_clearance").title == \
        "Zone of GND too close to the edge of the board: 0.25 mm apart"
    assert one(board, parts, "via-1", "via-2", rule="solder_mask_bridge", pos={"x": 1, "y": 1}).title == \
        "Via of GND and via of GND in one opening of the solder mask: 0 mm apart", "with KiCad 11 too"
    text = "Edge clearance (edge clearance 0.5 mm; actual 0.3 mm)"
    assert one(board, parts, "edge", "zone", rule="copper_edge_clearance", text=text).title.endswith("0.3 mm, needs 0.5 mm")


def test_a_title_names_the_net_of_a_pad_that_another_net_comes_near(board, parts):
    """Else a decision about it would still hold when the pad is on another net."""
    board.zones[0].name = "PLANE"
    assert one(board, parts, "pad-1-9-10", "zone").title == "Pad 1 of U5 (VCC) too close to zone PLANE (GND)"
    assert one(board, parts, "pad-2-11-10", "zone").title == "Pad 2 of U5 too close to zone PLANE", "both are on GND"
    assert one(board, parts, "pad-2-21-20", "long").title == "Pad 2 of C1 too close to track of GND", "joined to nothing"
    board.drawn = [m.Drawn("VCC", "F.Cu", [square(3, 3)], uuid="drawn", ref="U5")]
    assert one(board, parts, "drawn", "long").title == "Drawn copper of U5 (VCC) too close to track of GND"


def test_who_accepts_something_about_a_part_that_is_not_fitted_has_not_accepted_it_for_one_that_is(board, parts):
    """Two parts may be in the same place if only one of them is fitted."""
    both = one(board, parts, "u5", "c1", rule="courtyards_overlap")
    parts[0].dnp = True
    f = one(board, parts, "u5", "c1", rule="courtyards_overlap")
    assert f.title.startswith("U5 and C1 (not fitted) overlap by") and f.id != both.id
    assert one(board, parts, "pad-1-19-20", "long").title == "Pad 1 of C1 (VCC) too close to track of GND", "fitted or not"


def test_nets_with_the_same_last_name_are_called_by_their_full_names(board, parts):
    for track, net in zip(board.tracks, ("/CH{slash}1/OUT", "/CH2/OUT", "/CH2/OUT")):
        track.net = net
    f = one(board, parts, "long", "beside", text="Clearance violation (clearance 0.2 mm; actual 0.1 mm)")
    assert f.title == "Track of /CH/1/OUT too close to track of /CH2/OUT: 0.1 mm, needs 0.2 mm"
    f = one(board, parts, "arc", "beside", text="Clearance violation (clearance 0.2 mm; actual 0.1 mm)")
    assert f.title == "Track of OUT too close to track of OUT: 0.1 mm, needs 0.2 mm"


def test_a_finding_knows_its_parts_pins_and_nets(board, parts):
    f = one(board, parts, "pad-1-9-10", "pad-2-21-20")
    assert (f.parts, f.pins, f.nets) == ([1, 0], [(1, "1"), (0, "2")], ["VCC", "unconnected-(C1-Pad2)"])
    assert one(board, parts, "ref-c1", rule="text_height").parts == [0]


def test_no_folder_of_the_computer_gets_into_a_finding(board, parts):
    text = "The footprint library 'my lib' was not found at '/home/someone/secret/my lib.pretty'"
    f = one(board, parts, "c1", rule="lib_footprint_issues", text=text, severity="warning")
    assert f.title == "The footprint library 'my lib' was not found at 'my lib.pretty': C1" and "secret" not in f.text
    assert "nothing about the project" in f.advice and "also holds" not in f.advice
    assert "also holds when that changes" in one(board, parts, "c1", rule="lib_footprint_mismatch").advice
    for text in (r"The footprint library 'a' was not found at 'C:\Users\someone\a.pretty'.",
                 'Die Footprintbibliothek "a" wurde nicht unter "/home/someone/my libs/a.pretty" gefunden.',
                 "Библиотека символов 'a' не найдена в /home/someone/a.pretty."):
        f = one(board, parts, "c1", rule="lib_footprint_issues", text=text)
        assert "someone" not in f.title + f.text and "a.pretty" in f.title
    f = one(board, parts, "c1", rule="simulation_model_issue", text="Simulation model library not found at "
            "'/home/someone/x.lib'\nFile '/home/someone/x.lib' does not exist.")
    assert f.title == "Simulation model library not found at 'x.lib': C1" and "someone" not in f.text
    assert "'A{slash}B/C'" in one(board, parts, "c1", rule="lib_footprint_issues", text="Footprint 'A{slash}B/C'").title


# ---------------------------------------------------------------- the board against the schematic
@pytest.fixture
def schematic():
    """Two sheets, the second of them used twice: C1 and R9 on the first use, C2 and R10 on the other."""
    def cap(ref, value="220n"):
        return m.Symbol(ref, value=value, x=50, y=50, box=(48, 46, 52, 54), uuid="sym-c",
                        pins=[m.Pin("1", x=50, y=46, net="VCC"), m.Pin("2", x=50, y=54)])

    def resistor(ref):
        return m.Symbol(ref, value="10k", x=80, y=50, uuid="sym-r", pins=[m.Pin("1", "~", x=80, y=46.99, net="GND")])

    root = m.Sheet("motor", "/", "/r", symbols=[
        m.Symbol("U5", value="MCU", x=100, y=100, uuid="sym-u",
                 pins=[m.Pin("3", "~{RST}", x=80, y=46.99, net="/CPU/~{RST}")]),
        m.Symbol("#PWR01", value="+5V", x=20, y=20, uuid="sym-p", power=True,
                 pins=[m.Pin("1", "+5V", x=20, y=20, net="+5V")])],
        wires=[m.Wire(20, 20, 20, 40, "+5V", uuid="w1"), m.Wire(20, 30, 60, 30, "+5V", uuid="w2"),
               m.Wire(5, 5, 9, 5, uuid="w3")],
        labels=[m.Label("local", "OUT", 60, 30, net="+5V", uuid="l1")],
        boxes=[m.SheetBox("CH1", "ch.kicad_sch", (10, 60, 30, 80), 1, [m.Label("pin", "IN", 30, 70, uuid="bp")], "b1")])
    first = m.Sheet("CH1", "/CH1/", "/r/1", file="ch.kicad_sch", symbols=[cap("C1"), resistor("R9")])
    second = m.Sheet("CH2", "/CH2/", "/r/2", file="ch.kicad_sch", symbols=[cap("C2"), resistor("R10")])
    return m.Schematic(Path("motor.kicad_sch"), [root, first, second])


def parity(board, parts, schematic, rule, *uuids, text):
    f, = rules.drc(report(parity=[entry(rule, *uuids, text=text, severity="warning")]), board, parts, schematic)
    assert f.source == "parity" and f.id.startswith(f"PARITY-{rule}-") and "chematic" in f.advice
    return f


# KiCad writes them in the language of its windows. Whatever that is, what blocks must block.
@pytest.mark.parametrize("text", [
    "Missing footprint R9 (10k (1%))", "Fehlender Footprint R9 (10k (1%))", "البصمة R9 (10k (1%)) مفقودة",
    "Hiányzó lábkiosztás: R9 (10k (1%))", "காணாமல் போன தடம் R9 ( 10k (1%))"])
def test_a_part_that_is_missing_on_the_board_blocks_and_is_shown_on_its_sheet(board, parts, schematic, text):
    f = parity(board, parts, schematic, "missing_footprint", text=text)
    assert f.blocks and f.title == "R9 (10k (1%)) is in the schematic, but not on the board"
    assert f.parts == [3] and f.places == [m.Place(80, 50, sheet=1)]
    assert f.id == parity(board, parts, schematic, "missing_footprint", text="Missing footprint R9 (10k (1%))").id
    assert f.id != parity(board, parts, schematic, "missing_footprint", text="Missing footprint R9 (22k)").id
    schematic.sheets[1].symbols[1].uuid = "another part that is called R9 now"
    assert f.id != parity(board, parts, schematic, "missing_footprint", text=text).id


@pytest.mark.parametrize("own, text, title, blocks, nets", [
    ("unconnected-(C1-Pad2)", "Pad net (unconnected-(C1-Pad2)) doesn't match net given by schematic (GND)",
     "Pin 2 of C1 is on GND in the schematic, but joined to nothing on the board", True, ["GND"]),
    ("Net-(D1-K)", "Das Pad-Netz (Net-(D1-K)) stimmt nicht mit dem im Schaltplan (/A{slash}B) angegebenen überein.",
     "Pin 2 of C1 is on A/B in the schematic, but on Net-(D1-K) on the board", True, ["/A{slash}B"]),
    ("VCC", "焊盤網路（VCC）與原理圖指定的網路（unconnected-(C1-Pad2)）不符",
     "Pin 2 of C1 is joined to nothing in the schematic, but on VCC on the board", True, ["unconnected-(C1-Pad2)"]),
    ("/CH2/OUT", "Pad net (/CH2/OUT) doesn't match net given by schematic (/CH1/OUT)",
     "Pin 2 of C1 is on /CH1/OUT in the schematic, but on /CH2/OUT on the board", True, ["/CH1/OUT"]),
    ("", "Pad missing net given by schematic (/CPU/~{RST}).",
     "Pin 2 of C1 is on ~RST in the schematic, but joined to nothing on the board", True, ["/CPU/~{RST}"]),
    ("", "回路図(Net-(D1-K))で指定されたネットのパッドが見つかりません",
     "Pin 2 of C1 is on Net-(D1-K) in the schematic, but joined to nothing on the board", True, ["Net-(D1-K)"]),
    ("", "Pad missing net given by schematic (unconnected-(C1-Pad2))",
     "Pin 2 of C1 is joined to nothing, on the board as in the schematic, but its net has another name there", False,
     ["unconnected-(C1-Pad2)"]),
    ("GND", "Kein entsprechender Pin im Schaltplan gefunden.", "Pad 2 of C1 has no pin in the schematic", False, []),
    ("GND", "Something new (VCC)", "Something new (VCC): pad 2 of C1", True, [])])
def test_a_pad_on_another_net_than_its_pin_blocks(board, parts, schematic, own, text, title, blocks, nets):
    board.footprints[2].pads[1].net = own
    f = parity(board, parts, schematic, "net_conflict", "pad-2-21-20", text=text)
    assert (f.title, f.blocks, f.pins, f.nets) == (title, blocks, [(0, "2")], [*filter(None, [own]), *nets])
    assert f.places == [m.Place(21, 20, "B.Cu"), m.Place(50, 54, sheet=1)], "its pad, then its pin on the sheet"


@pytest.mark.parametrize("text", [
    "No pad found for pin 3{} in schematic", "Pro vývod 3{} nebyla v schématu nalezena ploška",
    "회로도의 핀 3{}에 해당하는 패드를 찾을 수 없습니다", "原理圖接腳 3{} 找不到對應焊盤"])
def test_a_pin_without_a_pad_blocks_if_it_has_a_net(board, parts, schematic, text):
    parts[0].pins += [("3", "", "Net-(U5-A{slash}B)", "passive")]
    schematic.sheets[1].symbols[0].pins += [m.Pin("3", x=46, y=50)]
    f = parity(board, parts, schematic, "net_conflict", "c1", text=text.format(" (Net-(U5-A{slash}B))"))
    assert f.blocks and f.title == "Pin 3 of C1 has no pad on the board. In the schematic it is on Net-(U5-A/B)"
    assert (f.pins, f.nets, f.places[1]) == ([(0, "3")], ["Net-(U5-A{slash}B)"], m.Place(46, 50, sheet=1))
    g = parity(board, parts, schematic, "net_conflict", "c1", text=text.format(""))
    assert not g.blocks and g.title == "Pin 3 of C1 has no pad on the board. In the schematic it is joined to nothing"
    assert g.pins == f.pins and g.id != f.id
    f = parity(board, parts, schematic, "net_conflict", "c1", text=text.replace("3", "").format(" (GND)"))
    assert f.blocks and f.title == "A pin of C1 without a number has no pad on the board. In the schematic it is on GND"


def test_a_part_with_a_new_reference_is_the_same_part(board, parts, schematic):
    """KiCad compares by reference only, and calls it one part that is missing and another one too many."""
    parts[0].ref = "C7"
    missing = entry("missing_footprint", text="Missing footprint C7 (100n)")
    extra = entry("extra_footprint", "c1", text="Extra footprint", severity="warning")
    f, = rules.drc(report(parity=[extra, missing]), board, parts, schematic)
    assert f.rule == "missing_footprint" and f.title == "C7 of the schematic is called C1 on the board" and f.blocks
    found = rules.drc(report(parity=[extra, {**missing, "excluded": True}]), board, parts, schematic)
    assert {(x.title, x.status) for x in found} == {(f.title, "accepted"), (f.title, "open")}, "one is signed off"
    board.footprints[2].ref = ""
    f, = rules.drc(report(parity=[missing, extra]), board, parts, schematic)
    assert f.title == "C7 of the schematic has no reference on the board"


@pytest.mark.parametrize("rule, text, title", [
    ("footprint_symbol_mismatch", "Cap:C_0402 doesn't match footprint given by symbol (Cap:C_0603)",
     "C1 has the footprint Cap:C_0402 on the board, but Cap:C_0603 in the schematic"),
    ("footprint_symbol_mismatch", "Footprint attributes don't match symbol: 'Do not populate' settings differ.",
     "C1: 'Do not populate' is not set the same on the board and in the schematic"),
    ("footprint_symbol_field_mismatch", "Field 'MPN' differs (PCB: 'A', Schematic: 'B')",
     "C1: the field MPN is not the same on the board and in the schematic"),
    ("footprint_filters_mismatch", "Something new", "Something new: C1")])
def test_other_differences_are_said_in_plain_words_and_do_not_block(board, parts, schematic, rule, text, title):
    schematic.sheets[1].symbols[0].footprint = "Cap:C_0603"
    f = parity(board, parts, schematic, rule, "c1", text=text)
    assert f.title == title and not f.blocks and f.places == [m.Place(20, 20, "B.Cu"), m.Place(50, 50, sheet=1)]


def test_a_part_that_is_only_on_the_board_blocks_if_it_is_part_of_the_circuit(board, parts, schematic):
    f = parity(board, parts, schematic, "extra_footprint", "h1", text="Extra footprint")
    assert f.title == "H1 is on the board, but not in the schematic" and not f.blocks and "Not in schematic" in f.advice
    footprint = board.footprints[parts[f.parts[0]].footprint]
    footprint.value, pads = "Jumper", footprint.pads
    pads[0].net = "GND"                                 # like a test point: the circuit is the same with it
    f = parity(board, parts, schematic, "extra_footprint", "h1", text="Extra footprint")
    assert f.title == "H1 (Jumper) is on the board, but not in the schematic" and not f.blocks
    pads.append(replace(pads[0], number="2", net="VCC"))
    g = parity(board, parts, schematic, "extra_footprint", "h1", text="Extra footprint")
    assert g.title == f"{f.title}, and joins GND and VCC" and g.nets == ["GND", "VCC"] and g.blocks and g.id != f.id
    assert parity(board, parts, None, "extra_footprint", "h1", text="Extra footprint").blocks
    schematic.missing = ["ch.kicad_sch"]                # it may be there, and the missing file blocks already
    assert not parity(board, parts, schematic, "extra_footprint", "h1", text="Extra footprint").blocks
    schematic.sheets[1].symbols[0].offboard = True
    f = parity(board, parts, schematic, "extra_footprint", "c1", text="Extra footprint")
    assert f.title == "C1 is on the board, but its symbol says that it is not meant to be" and not f.blocks


def test_a_part_that_kicad_does_not_find_although_it_is_on_a_sheet_blocks(board, parts, schematic):
    """KiCad leaves out a sheet that it cannot read, and says only this about it."""
    f, = rules.drc(report(parity=[entry("extra_footprint", "c1", severity="warning")]), board, parts, schematic)
    assert f.title == "KiCad does not find C1 in the schematic, but it is on the sheet /CH1/" and f.blocks
    assert "Then nothing on that sheet was checked" in f.advice


@pytest.mark.parametrize("text", [
    "Value (C1) doesn't match symbol value (100n)", "Value (100n) doesn't match symbol value (220n)"])
def test_two_values_of_one_part_are_named_right_although_kicad_9_and_10_mix_them_up(board, parts, schematic, text):
    f = parity(board, parts, schematic, "footprint_symbol_mismatch", "c1", text=text)
    assert f.title == "C1 has the value 100n on the board, but 220n in the schematic"


def test_who_accepts_another_value_or_footprint_has_not_accepted_a_third_one(board, parts, schematic):
    def its(ref, value, footprint):
        symbol.value, symbol.footprint, board.footprints[2].ref = value, footprint, ref
        return [parity(board, parts, schematic, "footprint_symbol_mismatch", "c1", text=text).id for text in (
            "Value (C1) doesn't match symbol value (100n)", "Cap:C_0402 doesn't match footprint given by symbol (Y)")]

    symbol = schematic.sheets[1].symbols[0]
    value, footprint = its("C1", "X7R", "Cap:C_0603")
    assert its("C7", "X7R", "Cap:C_0603") == [value, footprint], "another number is no other part"
    assert its("C1", "Y5V", "Cap:C_0603")[0] != value and its("C1", "X7R", "Cap:C_1206")[1] != footprint


def test_a_footprint_that_is_there_twice_is_shown_twice(board, parts):
    f = parity(board, parts, None, "duplicate_footprints", "c1", "u5", text="Duplicate footprints")
    assert f.title == "More than one part on the board is called C1" and len(f.places) == 2


# ---------------------------------------------------------------- ERC
def electrical(schematic, *violations, path="/", ids="/r", version="10.0.9", parts=(), **more):
    return rules.erc(erc_report(*violations, path=path, ids=ids, kicad_version=version, **more), schematic, list(parts))


PARTS = [m.Part("U5", symbols=[(0, 0)]), m.Part("R9", symbols=[(1, 1)]), m.Part("R10", symbols=[(2, 1)])]


def test_a_pin_is_found_by_its_place_and_what_kicad_calls_it(schematic):
    pin = item("other", "Symbol U5 Pin 3 [~{RST}, Input, Line]", 80, 46.99)
    f, = electrical(schematic, entry("pin_not_driven", pin), parts=PARTS)
    assert f.title == "~RST has an input that nothing drives: pin 3 (~RST) of U5" and "make the pin passive" in f.advice
    assert (f.places, f.pins, f.nets) == ([m.Place(80, 46.99, sheet=0)], [(0, "3")], ["/CPU/~{RST}"])
    f, = electrical(schematic, entry("pin_not_driven", {**pin, "pos": {"x": 80.05, "y": 46.99}}), parts=PARTS)
    assert f.pins == [], "it is at another place"


def test_a_pin_is_called_by_what_its_symbol_says_and_not_by_its_pads(schematic):
    """A pin map of KiCad 11 can send the pins [4,5] to the pads B4 and B5."""
    for sheet in schematic.sheets[1:]:
        sheet.symbols[1].pins = [Pin(pad, x=80, y=46.99, drawn="[4,5]") for pad in ("B4", "B5")]
    pin = item("other", "Symbol R10 Pin [4,5] [Passive, Line]", 80, 46.99)
    f, = electrical(schematic, entry("pin_not_connected", pin), parts=PARTS)
    assert f.title == "Pin [4,5] of R9 is not connected, and the same on 1 more sheet"
    assert f.pins == [(1, "B4"), (1, "B5"), (2, "B4"), (2, "B5")]


def test_a_pin_of_a_part_that_is_not_fitted_is_called_so_and_makes_another_finding(schematic):
    """Two outputs may be joined if only one of their parts is fitted."""
    pin = item("other", "Symbol U5 Pin 3 [~{RST}, Output, Line]", 80, 46.99)
    both, = electrical(schematic, entry("pin_to_pin", pin), parts=PARTS)
    f, = electrical(schematic, entry("pin_to_pin", pin), parts=[replace(PARTS[0], dnp=True), *PARTS[1:]])
    assert f.title == "Some rule: pin 3 (~RST) of U5 (not fitted)" and f.id != both.id


def test_a_pin_with_another_name_or_type_makes_another_finding(schematic):
    """Another chip at the same place may need the pin that this one leaves open."""
    pin = item("other", "Symbol U5 Pin 3 [NC, Input, Line]", 80, 46.99)

    def its(name, kind="passive"):
        schematic.sheets[0].symbols[0].pins[0] = m.Pin("3", name, kind, 80, 46.99)
        return electrical(schematic, entry("pin_not_connected", pin), parts=PARTS)[0].id

    assert len({its("NC"), its("EN"), its("NC", "input")}) == 3
    assert its("~") == its(""), "KiCad has written a pin without a name in both ways"


def test_what_only_kicads_text_says_makes_another_finding(board, parts, schematic):
    """Another rule or area that does not allow an item, one unit more that is not placed, or another text of an error
    that somebody has drawn."""
    area, rule, same = (one(board, parts, "via-1", rule="items_not_allowed", text=f"Items not allowed ({x})").id for x in (
        "keepout area 'antenna'", "rule 'no via'", "Sperrfläche 'antenna'"))
    assert area != rule and area == same, "in any language"

    def its(rule, text):
        return electrical(schematic, entry(rule, "sym-u", text=text))[0].id

    one_unit = its("missing_power_pin", "Symbol U5 has input power pins in units [ B ] that are not placed")
    assert one_unit != its("missing_power_pin", "Symbol U5 has input power pins in units [ B, C ] that are not placed")
    assert one_unit == its("missing_power_pin", "Die Einheiten [ B ] von U5 sind nicht platziert")
    assert its("generic-error", "Do not order yet") != its("generic-error", "The antenna is missing")


def test_kicad_9_writes_the_places_100_times_too_small(schematic):
    pin = item("other", "Symbol U5 Pin 3 [~{RST}, Input, Line]", .8, .4699)
    f, = electrical(schematic, entry("pin_not_driven", pin), version="9.0.9", parts=PARTS)
    assert f.places == [m.Place(80, 46.99, sheet=0)]


def test_what_is_wrong_in_a_file_used_twice_is_one_finding_with_both_places(schematic):
    """KiCad 9 and 10 list it once and under the root sheet, with the reference of one of the uses."""
    pin = item("other", "Symbol R10 Pin 1 [Passive, Line]", 80, 46.99)
    f, = electrical(schematic, entry("pin_not_connected", pin), parts=PARTS)
    assert f.title == "Pin 1 of R9 is not connected, and the same on 1 more sheet"
    assert (f.parts, f.pins, [p.sheet for p in f.places]) == ([1, 2], [(1, "1"), (2, "1")], [1, 2])


def test_kicad_11_lists_it_once_for_each_sheet(schematic):
    pin = item("other", "Symbol R10 Pin 1 [Passive, Line]", 80, 46.99)
    a, = electrical(schematic, entry("pin_not_connected", pin), path="/CH2/", ids="/r/2", version="11.0.0", parts=PARTS)
    b, = electrical(schematic, entry("pin_not_connected", pin), path="/CH1/", ids="/r/1", version="11.0.0", parts=PARTS)
    assert (a.title, a.pins, [p.sheet for p in a.places]) == ("Pin 1 of R10 is not connected", [(2, "1")], [2])
    assert a.id != b.id, "the sheet belongs to the id"


def test_a_sheet_is_found_by_its_name_if_its_ids_are_not_known(schematic):
    sheets = [{"path": "/", "uuid_path": "/r", "violations": []},
              {"path": "/CH2/", "uuid_path": "/old/2", "violations": [entry("lib_symbol_issues", "sym-c")]}]
    f, = electrical(schematic, sheets=sheets)
    assert [p.sheet for p in f.places] == [2] and f.title == "Some rule: C2"


def test_the_report_of_another_schematic_with_the_same_name_is_refused(schematic):
    with pytest.raises(ReviewError, match="the ERC report is of another schematic that is called motor.kicad_sch as w"):
        electrical(schematic, ids="/other")
    for sheet in schematic.sheets:
        sheet.ids = sheet.ids.replace("/r", "/", 1)                 # so old that KiCad makes up an id for its root
    assert electrical(schematic, ids="/other") == []


@pytest.mark.parametrize("version, newest", [("9.0.9", 20250114), ("10.0.9", 20260306)])
def test_a_sheet_that_a_newer_kicad_has_saved_blocks(schematic, tmp_path, version, newest):
    """KiCad leaves it out, lists it as a sheet without violations, and does not say a word."""
    schematic.path, schematic.files = tmp_path / "motor.kicad_sch", {"motor.kicad_sch": "", "ch.kicad_sch": "", "x": ""}
    schematic.path.write_text("(kicad_sch (version 20211123))", encoding="utf-8")
    (tmp_path / "ch.kicad_sch").write_text(f"(kicad_sch\n\t(version {newest})", encoding="utf-8")
    assert electrical(schematic, version=version) == []
    (tmp_path / "ch.kicad_sch").write_text(f"(kicad_sch\n\t(version {newest + 1})", encoding="utf-8")
    f, = electrical(schematic, version=version)
    assert f.blocks and f.title == f"KiCad {version} cannot read ch.kicad_sch: a newer KiCad has saved it"
    assert [p.sheet for p in f.places] == [1, 2]
    assert electrical(schematic, version="11.0.0") == electrical(schematic, version="10.99.0") == []


def test_labels_wires_sheets_and_power_symbols_are_found_by_their_ids(schematic):
    text = "Local and global labels have same name"
    f, = electrical(schematic, entry("same_local_global_label", "sym-p", "l1", text=text))
    assert f.title == "Local and global labels have same name: the power symbol +5V and label OUT"
    assert f.places == [m.Place(20, 20, sheet=0), m.Place(60, 30, sheet=0)] and f.nets == ["+5V"] and f.parts == []
    f, = electrical(schematic, entry("hier_label_mismatch", "b1", "bp"))
    assert f.title == "Some rule: sheet CH1 and sheet pin IN" and f.places[0] == m.Place(20, 70, sheet=0)


def test_a_supply_that_kicad_does_not_see_is_explained(schematic):
    """On most boards it comes from a connector."""
    f, = electrical(schematic, entry("power_pin_not_driven", item("other", "Symbol U5 Pin 3 [Input]", 80, 46.99)))
    assert f.title == "~RST has power inputs, but no power output" and "PWR_FLAG" in f.advice


def test_what_a_supply_lacks_is_the_same_finding_whichever_of_its_pins_kicad_names(schematic):
    """Each version names another one, and one version another one when a part is added to the net."""
    u5, r9 = schematic.sheets[0].symbols[0], schematic.sheets[1].symbols[1]
    parts = [replace(PARTS[0], dnp=True), *PARTS[1:]]

    def ids(net):
        u5.pins[0].net = r9.pins[0].net = net
        return {electrical(schematic, entry("power_pin_not_driven", item(
            "other", f"Symbol {x.ref} Pin {x.pins[0].number} [Input]", 80, 46.99)), parts=parts)[0].id for x in (u5, r9)}

    assert len(ids("VCC")) == 1 and ids("VCC") != ids("GND")
    for net in ("Net-(R9-Pad1)", "unconnected-(R9-Pad1)"):
        assert len(ids(net)) == 2, "it is named after a part, and the next one may get that name"


def test_a_supply_pin_that_is_joined_to_nothing_is_named_itself(schematic):
    """Nobody knows the name that KiCad makes up for its net."""
    schematic.sheets[0].symbols[0].pins[0].net = "unconnected-(U5-~{RST}-Pad3)"
    f, = electrical(schematic, entry("power_pin_not_driven", item("other", "Symbol U5 Pin 3 [Input]", 80, 46.99)))
    assert f.title == "Some rule: pin 3 (~RST) of U5"


def test_the_loose_end_of_a_wire_is_found(schematic):
    """KiCad gives its first end, whichever is loose."""
    f, = electrical(schematic, entry("unconnected_wire_endpoint", "w1"))
    assert f.places == [m.Place(20, 40, sheet=0)] and f.title == "Wire of +5V has a loose end"
    whole, a, b = electrical(schematic, entry("wire_dangling", "w3"), *[entry("unconnected_wire_endpoint", "w3")] * 2)
    assert {a.places[0].x, b.places[0].x} == {5, 9}, "KiCad names a wire with two loose ends twice"
    assert a.id != b.id and not b.id.endswith("-2") and whole.places
    f, = electrical(schematic, entry("endpoint_off_grid", "w3"))
    assert f.places == [m.Place(7, 5, sheet=0)]


def test_the_end_in_the_middle_of_another_wire_is_loose_if_there_is_no_dot(schematic):
    schematic.sheets[0].wires.append(m.Wire(60, 30, 60, 90, uuid="w4"))         # from the label OUT, across w5
    schematic.sheets[0].wires.append(m.Wire(50, 90, 70, 90, uuid="w5"))
    f, = electrical(schematic, entry("unconnected_wire_endpoint", "w4"))
    assert f.places == [m.Place(60, 90, sheet=0)]


def test_something_unknown_on_a_sheet_keeps_its_place(schematic):
    f, = electrical(schematic, entry("no_connect_dangling", item("new", "No Connect", 3, 4)), path="/CH1/", ids="/r/1")
    assert f.places == [m.Place(3, 4, sheet=1)] and f.title == "Some rule: No Connect"


# ---------------------------------------------------------------- what a report says as a whole
def test_a_report_is_summed_up():
    warning, error = entry("a", severity="warning"), entry("b")
    assert rules.summary(report(), "drc") == "no violations"
    everywhere = report(error, warning, warning, missing=[error], parity=[warning])
    assert rules.summary(everywhere, "drc") == "2 errors, 2 warnings", "a difference from the schematic has its own line"
    assert rules.summary(report(error, entry("a", excluded=True)), "drc") == "1 error, 1 excluded in KiCad"
    assert rules.summary(erc_report(error, sheets=[{"violations": [error]}] * 2), "erc") == "2 errors"
    assert rules.summary(report(entry("a", severity="fatal")), "drc") == "1 error", "it blocks like one"
    assert rules.summary(report(included_severities=["error", "warning"]), "drc") == \
        "no violations; what was excluded in KiCad is not in it"


def test_a_kind_that_kicad_cut_short_is_named(board, parts):
    """Its tests run side by side, so there can be one or two more than its limit."""
    silk, clearance = [entry("silk_overlap", severity="warning")] * 199, [entry("clearance", "long", "beside")]
    assert rules.summary(report(*silk, *clearance * 498), "drc") == \
        "498 errors, 199 warnings; KiCad stopped counting, so there may be more of: Silkscreen clearance"
    assert [f.id for f in rules.drc(report(*silk, *clearance * 498), board, parts) if f.id.endswith("-more")] == []
    many = report(*silk, *clearance * 501)
    assert rules.summary(many, "drc").endswith("may be more of: Silkscreen clearance, Clearance violation")
    *listed, last = rules.drc(many, board, parts)
    assert len(listed) == 700 and last.id == "DRC-clearance-more" and last.blocks, "accept all 501, and it still blocks"
    assert last.title == "Clearance violation: KiCad stops after 499 of them, so there may be more"


@pytest.mark.parametrize("rule, blocks", [
    ("track_width", True), ("drill_out_of_range", True), ("silk_overlap", False), ("hole_to_hole", False),
    ("clearance", True)])
def test_errors_may_be_behind_the_warnings_of_a_custom_rule(board, parts, tmp_path, rule, blocks):
    """Of clearances always: a short circuit may be one of those that are not listed."""
    (tmp_path / "x.kicad_dru").write_text("""(version 1)
        (rule "wish" (constraint track_width (min 1mm)) (severity warning))
        (rule "must" (constraint hole_size (min 1mm)) (constraint "") (constraint) (severity error))
        (rule "plain" (constraint hole_to_hole (min 1mm)))""")
    listed = report(*[entry(rule, "long", severity="warning")] * 499)
    some = rules.drc(listed, board, parts, None, tmp_path / "x.kicad_dru")
    assert [f.id for f in some if f.blocks] == [f"DRC-{rule}-more"] * blocks


def test_two_rules_about_courtyards_are_on_in_new_projects_of_kicad_10():
    off = {"ignored_checks": [{"key": "pth_inside_courtyard", "description": "PTH inside courtyard"}]}
    assert rules.switched_off(report(**off)) == ["PTH inside courtyard"]
    assert rules.switched_off(report(**off, kicad_version="9.0.9")) == []


def test_the_rules_that_are_switched_off_are_named():
    listed = [{"key": "silk_overlap", "description": "Silkscreen clearance"}, {"key": "new_rule"},
              {"key": "missing_courtyard", "description": "Footprint has no courtyard defined"}]
    assert rules.switched_off(report(ignored_checks=listed)) == ["Silkscreen clearance", "New rule"]
    assert rules.switched_off(report(ignored_checks=listed), usual=True) == ["Footprint has no courtyard defined"]
    settings = {"board": {"design_settings": {"rule_severities": {"clearance": "error", "via_dangling": "ignore"}}},
                "erc": {"rule_severities": {"pin_to_pin": "ignore"}}}
    # KiCad 9 lists none in its report, so they come from the settings
    assert rules.switched_off(report(), settings) == ["Via is not connected or connected on only one layer"]
    assert rules.switched_off({"sheets": []}, settings, "erc") == ["Conflict problem between pins"]
    for odd in ({"board": None}, {"board": {"design_settings": {"rule_severities": 5}}, "net_settings": {"classes": 5}}):
        assert rules.switched_off(report(), odd) == rules.not_looked_for(report(), odd) == []
    assert rules.switched_off(report()) == []


def test_pins_that_a_project_lets_be_joined_are_named_the_worst_first():
    def named(pins):
        return rules.may_be_joined({"erc": {"pin_map": pins}})
    usual = [[int(n) for n in row] for row in rules.PIN_MAP]
    assert usual == [list(column) for column in zip(*usual)]
    assert named(usual) == named(None) == named([0]) == named("none") == rules.may_be_joined(None) == []
    for a, b in ((0, 6), (1, 1), (1, 8)):
        usual[a][b] = usual[b][a] = 0
    assert named(usual) == ["output with output", "output with power output", "input with unspecified"]


def test_an_important_rule_that_is_switched_off_is_a_finding():
    settings = {"board": {"design_settings": {"rule_severities": {"unconnected_items": "ignore", "via_dangling": "ignore",
                                                                  "clearance": "warning"}}}}
    f, = rules.not_looked_for(report(), settings)       # KiCad 9 says it in the project only
    assert (f.id, f.severity, f.source) == ("DRC-off-unconnected_items", "high", "drc")
    assert "missing connections" in f.title and "Missing connection between items" in f.text
    listed = [{"key": "clearance", "description": "Clearance violation"}, {"key": "silk_overlap"}, {"key": "net_conflict"}]
    assert [f.id for f in rules.not_looked_for(report(ignored_checks=listed), settings)] == \
        ["DRC-off-clearance", "DRC-off-net_conflict"]
    assert rules.not_looked_for(report(ignored_checks=[])) == rules.not_looked_for(report()) == []


def custom(tmp_path, *rules):
    """A file with custom rules: ("name", "what it says") of each."""
    path = tmp_path / "motor.kicad_dru"
    path.write_text("(version 1)\n# (rule old)\n" + "".join(f'(rule "{name}" {said})\n' for name, said in rules),
                    encoding="utf-8")
    return path


@pytest.mark.parametrize("said, touch", [
    ("(constraint clearance (min 0mm))", True), ("(constraint clearance (max 1mm) (min -0.1mm))", True),
    ("(constraint clearance) (severity ignore)", True), ("(severity ignore) (constraint clearance (min 1mm))", True),
    ("(constraint clearance (min 0.05mm))", False), ("(constraint clearance (max 1mm))", False),
    ("(constraint clearance (min 0.2mm)) (severity warning)", False), ("(constraint hole_clearance (min 0mm))", False),
    ("(constraint physical_clearance (min 0mm)) (severity ignore)", False),
    ("(severity exclusion) (constraint clearance (min 0.2mm))", True), ("(constraint clearance) (severity exclusion)", True),
    ("(severity exclusion) (constraint track_width (min 1mm))", False)])
def test_a_custom_rule_that_lets_two_nets_touch_is_a_finding(tmp_path, said, touch):
    its = custom(tmp_path, ("fine", "(constraint clearance (min 1mm))"), ("x", said))
    assert [(f.title, f.blocks) for f in rules.not_looked_for(report(kicad_version="10.0.9"), {}, its)] == \
        [('KiCad lets short circuits pass: the custom rule "x" allows them', True)] * touch
    assert len(rules.not_looked_for(report(kicad_version="9.0.9"), {}, its)) == (touch and "exclusion" not in said), \
        "what KiCad 9 finds with such a rule is an error"


def test_a_rule_for_an_antenna_is_signed_off_until_it_is_widened(tmp_path):
    def one(*clauses, name="Antenna"):
        its = custom(tmp_path, (name, " ".join(("(constraint clearance (min 0mm))", *clauses))))
        return next(iter(rules.not_looked_for(report(), {}, its)))
    where, layer = "(condition \"A.insideFootprint('ANT1')\")", "(layer outer)"
    f = one(layer, where)
    assert "where A.insideFootprint('ANT1'): the custom rule" in f.title and "antenna" in f.advice
    assert f.text.endswith("says: constraint clearance: min 0mm; layer: outer; condition: A.insideFootprint('ANT1')")
    wider = [one(where), one(layer), one(layer, where.replace("1", "*")), one(layer, where, name="All")]
    assert f.id == one(layer, where).id and len({f.id, *(x.id for x in wider)}) == 5


def test_custom_rules_that_cannot_be_read_are_not_taken_for_none(tmp_path):
    f, = rules.not_looked_for(report(), {}, custom(tmp_path, ("x", "(constraint clearance (min 0mm)")))
    assert f.blocks and f.title == "motor.kicad_dru cannot be read, so nobody knows what its rules switch off"
    assert rules.custom(custom(tmp_path, ("x", "(" * 9999 + ")" * 9999))) is None
    assert rules.custom(custom(tmp_path)) == rules.custom(None) == []


@pytest.mark.parametrize("version, least, classes, named", [
    ("10.0.9", 0, {"Default": 0, "HV": 0.0, "Bus": .2, "Old": None}, ["Default", "HV"]),
    ("11.0.0", None, {"Default": -1}, ["Default"]),
    ("10.0.9", .1, {"Default": 0}, []), ("9.0.9", 0, {"Default": 0}, []),               # KiCad 9 takes 0.2 mm then
    ("10.0.9", 0, {"Default": None}, ["Default"]), ("11.0.0", 0, {"Default": None}, [])])        # and so does KiCad 11
def test_a_net_class_without_a_clearance_is_a_finding(version, least, classes, named):
    some = [{"name": name, **({} if value is None else {"clearance": value})} for name, value in classes.items()]
    settings = {"board": {"design_settings": {"rules": {"min_clearance": least}}}, "net_settings": {"classes": some}}
    found = rules.not_looked_for(report(kicad_version=version), settings)
    assert [f.title.split("class ")[1] for f in found if f.blocks] == [f"{name}: its clearance is 0" for name in named]
    assert len({f.id for f in found}) == len(named)


@pytest.mark.parametrize("rule", ["shorting_items", "tracks_crossing", "unconnected_items"])
def test_a_short_circuit_blocks_whatever_severity_the_project_gives_it(board, parts, rule):
    f = one(board, parts, "pad-4", "via-1", rule=rule, severity="warning")
    assert f.severity == "high" and f.id == one(board, parts, "pad-4", "via-1", rule=rule).id
    assert one(board, parts, "pad-4", "via-1", rule="clearance", severity="warning").severity == "medium"


# ---------------------------------------------------------------- shapes
def test_the_nearest_points_are_those_found_by_trying_everything():
    chance = random.Random(1)

    def star(x, y, size, n):
        turns = [2 * math.pi * i / n for i in range(n)]
        sizes = [size * chance.uniform(.4, 1) for _ in turns]
        return [(x + r * math.cos(a), y + r * math.sin(a)) for a, r in zip(turns, sizes)]

    for _ in range(200):
        a = rules.Shape(star(0, 0, 10, chance.randint(3, 90)), 0, True)
        other = star(chance.uniform(11, 30), chance.uniform(-20, 20), 8, chance.randint(3, 40))
        b = rules.Shape(other, chance.choice((0, .5)))
        gap, p, q = rules.nearest([a], [b])
        lines = itertools.product(itertools.pairwise(a.points), itertools.pairwise(b.points))
        every = min(rules._between(a, *x, b, *y)[0] for x, y in lines)
        if every > 0:
            assert gap == pytest.approx(every, abs=1e-6) and math.dist(p, q) == pytest.approx(gap, abs=1e-6)
        else:
            assert gap <= 0


@pytest.mark.parametrize("a, b, gap", [
    ([(0, 0), (10, 0)], [(5, -5), (5, 5)], 0),                      # they cross
    ([(0, 0), (10, 0)], [(3, 2), (7, 2)], 2),                       # side by side
    ([(0, 0), (10, 0)], [(13, 4), (20, 9)], 5),                     # end to end
    ([(0, 0)], [(3, 4)], 5), ([(0, 0), (0, 0)], [(3, 4)], 5)])      # points
def test_the_distance_of_two_lines(a, b, gap):
    assert rules.nearest([rules.Shape(a)], [rules.Shape(b)])[0] == pytest.approx(gap)
    assert rules.nearest([rules.Shape(b)], [rules.Shape(a, 1.0)])[0] == pytest.approx(gap - 1)


def test_a_long_way_side_by_side_does_not_hide_a_closer_spot():
    one = [(i, i) for i in range(301)]
    other = [(x + .5, y - .5) for x, y in one]
    other[250] = (250.25, 249.75)
    assert rules.nearest([rules.Shape(one)], [rules.Shape(other)])[1:] == ((250, 250), (250.25, 249.75))


def test_a_text_takes_about_the_area_it_covers():
    area, = rules.shapes("text", m.Text("F.SilkS", "ABCD", 10, 10, 1.0, 90, "left", "middle"))
    x0, y0, x1, y1 = area.box()
    assert x1 - x0 == pytest.approx(1) and (y0, y1) == (pytest.approx(6.4), pytest.approx(10)), "it is read upwards"
