"""The studies: what the page says of the records of kicad-physics and kicad-spice, and when a record does not count.

The records in data/records are real ones of KiCad's demo projects, made with kicad-physics 0.2.0 and kicad-spice 0.1.0;
only long lists in them are cut. board.json or sheets.json beside them has what they name of the board or of the sheets,
and expected.txt what the page says of them. The tests at the end ask the two tools themselves, if they are on the PATH.
"""
import copy
import hashlib
import itertools
import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from conftest import needs_kicad

from kicad_review import model, pcb, project, schematic, studies

DATA = Path(__file__).parent / "data" / "records"
TINY = DATA.parent / "tiny"
PHYSICS = ["passed", "passed-loops", "failed", "errors", "again", "four-layers", "open", "measured"]
AMPLIFIER, DIODE = "filter-and-amplifier", "supply-input"           # the two circuits that have models of their own


class Design:
    """A copy of one folder of data/records. The file of its design is only there for the checksum: board.json or
    sheets.json has what the records name of the real one."""

    def __init__(self, folder, tmp_path):
        self.folder = Path(shutil.copytree(DATA / folder, tmp_path / folder))
        self.settings = next(self.folder.glob("*.toml"))
        name, tool = self.settings.name.removesuffix(".toml").rsplit(".", 1)
        self.records, self.tool = self.folder / f"{name}.{tool}", f"kicad-{tool}"
        if tool == "physics":
            self.file, self.data = self.folder / f"{name}.kicad_pcb", _json(self.folder / "board.json")
            self.file.write_text("(this is a board)\n", encoding="utf-8")
            self.parts = [*self.data["parts"]]
        else:
            self.file, self.data = self.folder / f"{name}.kicad_sch", _json(self.folder / "sheets.json")
            shutil.copy(TINY / "tiny.kicad_sch", self.file)
            shutil.copy(TINY / "light.kicad_sch", self.folder)
            self.parts = [*{symbol["ref"]: 1 for sheet in self.data for symbol in sheet}]
        self.renew()

    def design(self):
        """(board, schematic) as the readers give them; one of them is None."""
        if self.tool == "kicad-physics":
            return _board(self.file, self.data), None
        return None, _sheets(self.file, self.data)

    def renew(self):
        """Let all records be made from the files as they are now."""
        board, sheets = self.design()

        def change(record):
            record["board" if board else "schematic"]["sha256"] = (board or sheets).sha256
            if self.settings.exists():
                record["sidecar"]["sha256"] = project.sha256(self.settings)
        for file in self.records.glob("*/summary.json"):
            self.edit(file.parent.name, change)

    def edit(self, name, change):
        """Change the record of a check or circuit: change(record)."""
        record = _json(self.records / name / "summary.json")
        change(record)
        self.write(name, json.dumps(record))

    def write(self, name, text):
        (self.records / name / "summary.json").write_bytes(text if isinstance(text, bytes) else text.encode())

    def swap(self, old, new, file=None):
        """Replace a text in the settings, or in another file."""
        file = file or self.settings
        text = file.read_text(encoding="utf-8")
        assert old in text
        file.write_text(text.replace(old, new), encoding="utf-8")

    def read(self):
        """{name: Study}. The findings are then in .findings as {id: Finding}, and the warnings in .warnings."""
        self.warnings = []
        found = studies.read(SimpleNamespace(warnings=self.warnings), *self.design())
        some = studies.findings(found, [model.Part(ref) for ref in self.parts])
        self.findings = {f.id: f for f in some}
        assert len(self.findings) == len(some) and len({s.name for s in found}) == len(found)
        return {s.name: s for s in found}


def _json(file):
    return json.loads(file.read_text(encoding="utf-8"))


def _board(file, data):
    board = model.Board(file, sha256=project.sha256(file), layers=[model.Layer(x, x, "copper") for x in data["copper"]])
    for ref, part in data["parts"].items():
        x0, y0, x1, y1 = part["box"]
        board.footprints.append(model.Footprint(ref, side=part["side"], body=[(x0, y0), (x1, y1)], pads=[
            model.Pad(number, net, x=x, y=y, layers=tuple(layers.split(",")))
            for number, (x, y, layers, net) in part["pads"].items()]))
    board.tracks = [model.Track(net, layer, width, points) for net, layer, width, points in data["tracks"]]
    board.zones = [model.Zone(net) for net in data["nets"]]
    return board


def _sheets(file, data):
    real = schematic.read(file)
    return model.Schematic(file, [model.Sheet(str(n), symbols=[
        model.Symbol(symbol["ref"], x=symbol["x"], y=symbol["y"], pins=[
            model.Pin(number, x=x, y=y, net=net) for number, (x, y, net) in symbol["pins"].items()])
        for symbol in sheet]) for n, sheet in enumerate(data)], sha256=real.sha256, alike=real.alike)


def _table(study, title):
    return next(t for t in study.tables if t.title == title)


def _lines(table):
    """The rows of a table as in expected.txt."""
    return [f"{r.state or '-':4} {' | '.join(r.cells)}" for r in table.rows]


# ---------------------------------------------------------------- what the page says
def _expected():
    """{(folder, study): {"": what is not in a table, title of a table: its lines}}"""
    out = {}
    for line in (DATA / "expected.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("== "):
            name, state = line[3:].split(": ")
            lines = [state]
            study = out[tuple(name.split())] = {"": lines}
        elif line.startswith("-- "):
            lines = study[line[3:]] = []
        elif line and out:
            lines.append(line)
    return out


EXPECTED = _expected()


@pytest.mark.parametrize("folder, name", list(EXPECTED))
def test_the_page_says_what_the_record_says(folder, name, tmp_path):
    design, expected = Design(folder, tmp_path), EXPECTED[folder, name]
    study = design.read()[name]
    said = {t.title: [f"     {' | '.join(t.columns)}", *_lines(t)] for t in study.tables}
    findings = [f for f in design.findings.values() if f.study[1] == name]
    said[""] = [study.state, *[study.reason] * bool(study.reason), *[f"note {n}" for n in study.notes],
                *[f"{f.severity} {f.id} | {f.group} | {f.title}" for f in findings]]
    assert {title: said.get(title) for title in expected} == expected
    assert (study.stale, design.warnings) == ([], [])


@pytest.mark.parametrize("folder", PHYSICS)
def test_every_number_of_a_physics_record_is_on_the_page(folder, tmp_path):
    def numbers(thing, key=""):
        if isinstance(thing, (dict, list)):
            for k, x in thing.items() if isinstance(thing, dict) else ((key, x) for x in thing):
                yield from numbers(x, k)
        elif isinstance(thing, (int, float)) and not isinstance(thing, bool):
            yield key, thing

    for study in Design(folder, tmp_path).read().values():
        cells = [c for t in study.tables if t.title != "Its settings"           # which are not of the record
                 for c in [t.title, *t.columns, *(c for r in t.rows for c in r.cells)]]
        shown = {float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", "\n".join([study.reason, *study.notes, *cells]))}
        shown |= {xy for t in study.tables for r in t.rows if r.place for xy in (r.place.x, r.place.y)}
        record = _json(study.record) if study.record else {}
        gone = [(key, x) for key, x in numbers(record) if x not in shown and key not in ("schema", "freq_Hz")]
        nothing = study.state == "error" and study.name in ("returns", "clearance")
        assert gone == ([("listed", 0)] if nothing else                     # nothing was looked at
                        [("tolerance_pct", 10)] if (folder, study.name) == ("measured", "impedance") else [])


@pytest.mark.parametrize("folder, name, title, first, place, parts, nets", [
    ("failed", "rails", "Supply rails", "VBUS plug to jumper", (156.25, 107.25, "B.Cu", -1), "JP1 J1",
     "Net-(J1-Pin_1)"),
    ("failed", "rails", "5V to four ports: its limits", "Drop", (148.15, 96.25, "F.Cu", -1), "J7", "+5V"),
    ("failed", "rails", "5V to four ports: its loads", "J3:1", (151.85, 99.25, "F.Cu", -1), "J3", "+5V"),
    ("failed", "rails", "5V to four ports: how it was worked out", "Current in at", (154.87, 106.587, "B.Cu", -1), "U2",
     ""),
    ("failed", "rails", "5V to four ports: its largest vias", "149.95, 108.05", (149.95, 108.05, "", -1), "", "+5V"),
    ("failed", "rails", "VBUS plug to jumper: after a fault of 40 A for 500 ms at JP1:1", "Hardest-worked via",
     (154.5, 108.5, "", -1), "", "Net-(J1-Pin_1)"),
    ("failed", "rails", "Current into the hub: its two sides", "VIN", (157.25, 103.325, "B.Cu", -1), "C21", "VIN"),
    ("failed", "loops", "Coupling between loops", "cap into cap", (155.637, 105.82, "B.Cu", -1), "U2", "GND VIN"),
    ("failed", "thermal", "Heat cases", "All ports on", (155.5, 106.5, "B.Cu", -1), "U2", ""),
    ("failed", "thermal", "All ports on: parts with a limit", "U1", (150.75, 98.75, "B.Cu", -1), "U1", ""),
    ("failed", "returns", "Places to look at", "11", (145.622, 91.915, "B.Cu", -1), "", "+3.3V"),
    ("failed", "impedance", "Lines", "USB upstream", (151.27, 113.1075, "F.Cu", -1), "", "/D+ /D-"),
    ("failed", "clearance", "Places that are too close", "2", (157.3, 105.75, "B.Cu", -1), "JP1", "Net-(J1-Pin_1) VIN"),
    ("failed", "keepout", "Crystal keepout: the copper in it", "B.Cu", (150.998, 105.927, "B.Cu", -1),
     "U2 C4 C28 C5 C22 U1 C12", "GND"),
    ("four-layers", "returns", "Places to look at", "276", (116.5, 70.5, "F.Cu", -1), "",
     "/inout_user/CTS2{slash}CANH"),
    ("open", "selftest", "Nets in more than one piece of copper", "Net-(C10-Pad1)", (145, 130.5, "B.Cu", -1), "C10 RV3",
     "Net-(C10-Pad1)"),
    ("circuits", "supply-input", "Forward drop: DC operating point", "D101.1", (71.12, 63.5, "", 0), "D101", "+12V"),
    ("circuits", "filter-and-amplifier", "Bias: DC operating point", "U201.7", (135.89, 60.96, "", 1), "U201",
     "/ampli_ht_vertical/Vpil_0_3,3V"),
    ("circuits", "filter-and-amplifier", "Noise: where the noise comes from", "R203", (100.33, 50.8, "", 1), "R203",
     ""),
    ("circuits", "filter-and-amplifier", "Parts left out of the simulation", "R211", (205.74, 133.35, "", 1), "R211",
     "")])
def test_a_row_knows_its_place_its_parts_and_its_nets(folder, name, title, first, place, parts, nets, tmp_path):
    rows = _table(Design(folder, tmp_path).read()[name], title).rows
    row = next(r for r in rows if r.cells[0] == first)
    assert (row.place.x, row.place.y) == pytest.approx(place[:2], abs=1e-3)
    assert (row.place.layer, row.place.sheet, row.parts, row.nets) == (*place[2:], parts.split(), nets.split())


def test_a_row_leads_only_to_what_it_names(tmp_path):
    def about(study, title):
        return {row.cells[0]: (row.place, row.parts, row.nets) for row in _table(study, title).rows}
    failed, circuits, nothing = Design("failed", tmp_path).read(), Design("circuits", tmp_path).read(), (None, [], [])
    rail = about(failed["rails"], "5V to four ports: how it was worked out")
    assert rail["Grid"] == nothing and rail["Current out at"] == (None, ["J2", "J3", "J4", "J7"], [])
    wrong = Design("errors", tmp_path)              # "a watts key is a part, as U1, or pads of it, as U1:9"
    assert about(wrong.read()["thermal"], "Heat cases") == {"Unknown part": nothing}
    assert [f.parts for f in wrong.findings.values() if f.rule == "thermal"] == [[]]
    line = about(failed["impedance"], "USB upstream: how it was worked out")
    assert line["Delay"] == nothing and line["Nets"] == (None, [], ["/D+", "/D-"])
    assert all(x == nothing for x in about(failed["impedance"], "USB upstream: its cross-sections").values())
    circuit = about(circuits["input-filter"], "The circuit")
    assert circuit["Simulated with"] == nothing
    assert circuit["Parts in the simulation"] == (None, ["C202", "C203", "R201", "R202", "R203"], [])
    assert circuit["Nets left open, because their other parts are not in it"][2] == ["Net-(C201-Pad2)", "Net-(U201B-+)"]


def test_what_the_design_does_not_have_any_more_leads_nowhere(tmp_path):
    board, sheets = Design("failed", tmp_path), Design("circuits", tmp_path)
    board.edit("rails", lambda r: r["rails"][1].update(net="/OLD", sources=["U99:5"]))
    sheets.edit("supply-input", lambda r: r["analyses"][0].update(checks=[], voltages={"U99.1": 1, "/OLD": 2}))
    rails, circuit = board.read()["rails"], sheets.read()["supply-input"]
    old = _table(rails, "Supply rails").rows[1]
    assert (old.cells[1], old.nets, "U99" in old.parts) == ("/OLD", [], False)
    assert _table(rails, "5V to four ports: how it was worked out").rows[0] == model.Row(["Current in at", "U99:5"])
    assert [(row.cells[0], row.place, row.parts, row.nets) for row in circuit.tables[0].rows] == [
        ("U99.1", None, [], []), ("/OLD", None, [], [])]


def test_a_finding_leads_to_its_places_parts_pins_and_nets(tmp_path):
    def about(design, name):
        f = design.findings[name]
        return ([(round(p.x, 2), round(p.y, 2), p.layer) for p in f.places], [design.parts[n] for n in f.parts],
                [f"{design.parts[n]}:{pin}" for n, pin in f.pins], f.nets)
    failed, opened = Design("failed", tmp_path), Design("open", tmp_path)
    failed.read(), opened.read()
    assert about(failed, "study-rails-VBUS-plug-to-jumper-a-fault-of-drop-resistance") == (
        [(157.3, 106.88, "B.Cu"), (156.25, 107.25, "B.Cu")], ["JP1", "J1"], ["JP1:1", "J1:1"], ["Net-(J1-Pin_1)"])
    assert about(failed, "study-clearance-+5V-to-VIN-on-B.Cu-A6-at-156-106") == (
        [(155.5, 106.45, "B.Cu")], ["U2"], ["U2:5", "U2:3"], ["+5V", "VIN"])
    assert about(failed, "study-returns-+1V8-runs-off-the-plane-on-B.Cu") == (
        [(147.88, 104.36, "B.Cu"), (152.53, 96.62, "B.Cu")], [], [], ["+1V8"])
    assert about(opened, "study-selftest-Net-C10-Pad1") == (
        [(145, 130.5, "B.Cu"), (145, 133.4, "")], ["C10", "RV3"], ["C10:1", "RV3:2"], ["Net-(C10-Pad1)"])
    f = failed.findings["study-rails-5V-to-four-ports-drop-peak-current-density"]
    assert (f.source, f.rule, f.group, f.study) == ("study", "rails", "Supply rails", ("kicad-physics", "rails"))
    assert f.text == "1.9 A on +5V from U2:5 to J2:1, J3:1, J4:1, J7:1."


def test_a_limit_missed_at_a_pin_leads_to_that_pin_on_its_sheet(tmp_path):
    design = Design("circuits", tmp_path)
    design.edit("filter-and-amplifier", lambda r: r["analyses"][0]["checks"][0].update(value=0.2, passed=False))
    assert design.read()["filter-and-amplifier"].state == "failed"
    f = design.findings["study-spice-filter-and-amplifier-voltage-at-U201.7-in-Bias-too-low"]
    assert f.title == "voltage at U201.7 in Bias: 200 mV, limit 0.99 V to 1.01 V"
    assert (f.places, f.pins) == ([model.Place(135.89, 60.96, sheet=1)], [(design.parts.index("U201"), "7")])


@pytest.mark.parametrize("text, shown", [
    ("no board at /home/someone/my boards/hub.kicad_pcb", "no board at hub.kicad_pcb"),
    (r"no board at C:\Users\Some One\hub.kicad_pcb", "no board at hub.kicad_pcb"),
    (r"no model in \\server\share\models\x.lib", "no model in x.lib"),
    ("Error in '/data/work/deck.cir' line 3", "Error in 'deck.cir' line 3"),
    ("no copper on `/CM5/CTS{slash}CANH` from U1:1 to U2:3", "no copper on /CM5/CTS/CANH from U1:1 to U2:3"),
    ("no copper on /media/CTS or /var/~{RESET}", "no copper on /media/CTS or /var/~RESET"),
    ("10 W/(m² K) on /power/3.3V and/or 1/2", "10 W/(m² K) on /power/3.3V and/or 1/2")])
def test_a_text_of_a_tool_is_shown_without_the_folders_of_its_computer(text, shown, tmp_path):
    design = Design("open", tmp_path)
    design.edit("rails", lambda r: (r["rails"][0].update(detail=text), r["rails"][1].update(notes=[text])))
    study = design.read()["rails"]
    assert _table(study, "Supply rails").rows[0].cells[-1] == f"open: {shown}"
    assert study.notes[-1] == f"12 V from C39 to its amplifier: {shown[0].upper()}{shown[1:]}."


def test_the_words_of_a_tool_are_shown_without_markdown_and_name_the_settings_as_we_do(tmp_path):
    design = Design("passed", tmp_path)
    design.edit("clearance", lambda r: r["clearance"]["settings"].update(
        rules_above_mm=0.5, rules_from="`rules_above_mm` in the sidecar file"))
    assert _lines(_table(design.read()["clearance"], "How it was measured"))[-1] == (
        "-    Rules for KiCad are written above | 0.5 mm, rules_above_mm in the settings file")


def test_a_place_that_is_too_close_may_hide_others_even_if_it_is_accepted(tmp_path):
    def accept(record):
        for place in record["clearance"]["findings"]:
            place["accepted"] = True
        record["clearance"]["nets"][0].update(status="ok", under=0)
        record["clearance"]["status"] = record["status"] = "ok"
    design = Design("failed", tmp_path)
    assert studies.HIDDEN in design.read()["clearance"].notes
    assert design.findings["study-clearance-GND-to-VIN-on-B.Cu-B4-at-155-104"].text == (
        f"It is a pour to a track. The rule is B4, outer layer, under solder mask. {studies.HIDDEN}")
    design.edit("clearance", accept)
    study = design.read()["clearance"]
    assert (study.state, study.notes) == ("passed", [studies.HIDDEN])
    rows = _table(study, "Places that are too close").rows
    assert [(row.state, row.cells[-1]) for row in rows] == [("ok", "yes")] * 5


def test_a_place_counts_as_accepted_only_if_the_record_says_so(tmp_path):
    design = Design("failed", tmp_path)
    design.read()
    before = {*design.findings}
    design.edit("clearance", lambda r: [place.pop("accepted") for place in r["clearance"]["findings"]])
    design.read()
    assert {*design.findings} == before


@pytest.mark.parametrize("status", [None, "a new one"])
@pytest.mark.parametrize("name, what", [("returns", "The return paths could not be screened"),
                                        ("clearance", "The clearances could not be measured")])
def test_a_check_of_the_whole_board_whose_result_is_not_known_does_not_pass(name, what, status, tmp_path):
    design = Design("passed", tmp_path)
    design.edit(name, lambda r: r[name].update(status=status))
    study = design.read()[name]
    assert (study.state, study.reason) == ("error", f"{what}: the record does not say why.")


def test_what_the_settings_leave_out_or_change_is_said_as_the_records_do_not_have_it(tmp_path):
    board, sheets = Design("passed", tmp_path), Design("circuits", tmp_path)
    board.swap("[returns]\n", '[returns]\nnets = ["/USB*", "/CLOCK"]\nignore = []\nplane_mm2 = 50\n')
    sheets.swap('name = "Input filter"\n', 'name = "Input filter"\nvalues = { R201 = "10k", C202 = "1n" }\n'
                'parasitic = [{ pin = "R201.1", from = "/home/someone/a.physics/loops/summary.json", loop = "In" }]\n')
    sheets.swap("  stop = 5e-3\n  probes = [\"Net-(U201B-+)\"]\n  checks = [\n",
                "  stop = 5e-3\n  fit = [\"R299\"]\n  probes = [\"Net-(U201B-+)\"]\n  checks = [\n")
    board.renew(), sheets.renew()
    returns, circuit = board.read()["returns"], sheets.read()["input-filter"]
    assert _lines(_table(returns, "Its settings")) == [
        "warn nets | /USB*, /CLOCK", "-    ignore | –", "-    plane_mm2 | 50", "-    max_listed | 100",
        "-    accept | /CLOCK*"]
    assert "Only these nets were screened: /USB*, /CLOCK." in returns.notes
    assert _lines(_table(circuit, "Its settings")) == [
        "warn values | R201 = 10k, C202 = 1n", "warn parasitic | pin = R201.1, from = summary.json, loop = In",
        "-    refs | R201, R202, R203, C202, C203",
        "-    sources | /ampli_ht_vertical/PIEZO_IN = DC 1 AC 1 PULSE(0 1 0 1u 1u 1)", "-    Response: from | 1",
        "-    Response: to | 100000", "-    Step: step | 1e-06", "-    Step: stop | 0.005", "warn Step: fit | R299"]
    assert circuit.state == "passed" and circuit.notes[-3:] == [
        "Simulated with these values instead of those of the schematic: R201 = 10k, C202 = 1n.",
        "Simulated with layout parasitics in series, as they were at that run: pin = R201.1, from = summary.json, "
        "loop = In.",
        "Step: Simulated as fitted, even if the schematic marks them DNP: R299."]
    _more(board.settings)                           # they are not those of the record any more
    assert "Its settings" not in [table.title for table in board.read()["returns"].tables]


def test_a_part_of_a_circuit_that_its_record_does_not_name_is_said(tmp_path):
    design = Design("circuits", tmp_path)               # kicad-spice writes nothing of a part whose model is open
    design.swap('name = "Input filter"\nrefs = ["R201", ', 'name = "Input filter"\nrefs = ["?201", ')
    design.swap('name = "Input filter"\n', 'name = "Input filter"\nexclude = ["C201"]\n')
    design.renew()
    study, note = design.read()["input-filter"], (
        "The record does not say what became of U201, which its settings choose. The model of a part can leave it "
        "open, and that can be a guess.")
    assert (study.state, study.notes[-1]) == ("passed", note)
    design.edit("input-filter", lambda r: r["left_out"].update(U201="no model"))
    assert note not in design.read()["input-filter"].notes
    design.edit("input-filter", lambda r: r["left_out"].clear())
    _more(design.settings)                              # who knows what they were then
    assert note not in design.read()["input-filter"].notes


def test_a_record_of_only_a_part_of_what_is_set_up_does_not_pass(tmp_path):
    design = Design("passed", tmp_path)                 # what kicad-physics rails --rail VCC --out DIR leaves in it
    design.edit("rails", lambda r: (r["rails"].pop(), r["senses"].pop()))
    study = design.read()["rails"]
    assert (study.state, study.reason) == (
        "error", "2 results did not pass: Programming voltage, Current into the sockets.")
    f = design.findings["study-rails-Programming-voltage-error"]
    assert (f.title, f.severity, f.text) == ("Programming voltage: never run, although it is set up", "high",
                                             "The record has only a part of what is set up.")


@pytest.mark.parametrize("given, refs", [
    ({"sheets": ["/"]}, "R1 R2 R3"), ({"sheets": ["/Amp"]}, "R2 R3"), ({"sheets": ["/Amp/In/"]}, "R3"),
    ({"sheets": ["/Am"]}, ""), ({"refs": ["R[12]"]}, "R1 R2"), ({"sheets": ["/"], "exclude": ["*2"]}, "R1 R3")])
def test_the_parts_of_a_circuit_are_chosen_as_kicad_spice_does_it(given, refs):
    sheets = [model.Sheet(path, path, symbols=[model.Symbol(ref), model.Symbol("#PWR1")])
              for path, ref in (("/", "R1"), ("/Amp/", "R2"), ("/Amp/In/", "R3"))]
    assert studies.Spots(schematic=model.Schematic(Path("a.kicad_sch"), sheets)).chosen(given) == refs.split()


def test_a_limit_on_a_value_that_the_tool_could_not_work_out_is_not_judged(tmp_path):
    design = Design("passed-loops", tmp_path)
    design.edit("loops", lambda r: r["loops"][0]["switching"].pop("field_dBuV_m"))      # as for a loop without an area
    study = design.read()["loops"]
    rows = _lines(_table(study, "Input of the regulator: its limits"))
    assert "warn Field at 3 m | – | 40 dBµV/m | not judged" in rows
    assert study.notes[0] == ("Input of the regulator: The limit 40 dBµV/m for the field at 3 m was not judged, "
                              "because the record has no such value.")
    assert study.state == "passed"                              # by its other limits, as the tool says
    design.edit("loops", lambda r: (r["loops"][0].update(max_nH=None, max_overshoot_V=None),
                                    [x.update(max_nH=None, max_mV=None) for x in r["couplings"]]))
    study = design.read()["loops"]
    assert (study.state, study.reason) == (
        "measured", "No limit could be judged, so the values are measurements only.")
    assert [row.cells[-1] for row in study.tables[0].rows] == ["not judged", "measured, no limit set"]
    design.edit("loops", lambda r: r["loops"][1].update(max_nH=2))
    study = design.read()["loops"]
    name = _json(study.record)["couplings"][0]["name"]              # which has none, unlike the first loop
    assert study.state == "passed" and study.notes[-1] == f"No limit is set for {name}."


def test_a_check_that_could_not_be_done_has_no_zeros(tmp_path):
    found = Design("errors", tmp_path).read()
    for study in (found["returns"], found["clearance"]):
        assert (study.state, [table.title for table in study.tables]) == ("error", ["Its settings"])


def test_what_is_known_of_an_unsolved_thing_is_shown_without_gaps_in_the_words(tmp_path):
    def stopped(record):                                # by a FastHenry that fails
        record["loops"][0].update(switching={"current_A": 3, "switch_kHz": 500}, detail="fasthenry failed:")
        record["couplings"][1].update(mesh_mm=0.5, filaments=1277, detail="fasthenry failed:")
    design = Design("errors", tmp_path)
    design.edit("loops", stopped)
    design.edit("impedance", lambda r: r["impedance"][0].update(nets=["/XI"], tolerance_pct=10, detail="too short"))
    found = design.read()
    assert design.findings["study-loops-No-path-error"].title == "No path: not solved, fasthenry failed"
    assert _lines(_table(found["loops"], "No path: how it is set up"))[-1] == (
        "-    Current the switch turns off | 3 A at 500 kHz")
    assert _lines(_table(found["loops"], "broken loop: how it is set up"))[-1] == (
        "-    Pours meshed | on a 0.5 mm grid, 1277 filaments")
    assert _lines(_table(found["impedance"], "USB wrong net: how it is set up")) == ["-    Nets | /XI"]     # no target
    design = Design("failed", tmp_path)
    design.edit("impedance", lambda r: r["impedance"][0].pop("skew_ps"))            # as for a pair without a plane
    facts = _lines(_table(design.read()["impedance"], "USB upstream: how it was worked out"))
    assert "-    They differ by | 0.1 mm" in facts


def test_one_place_is_not_called_places(tmp_path):
    design = Design("failed", tmp_path)
    design.edit("returns", lambda r: r["returns"].update(listed=1, findings=r["returns"]["findings"][:1]))
    design.edit("clearance", lambda r: r["clearance"]["nets"][0].update(under=1))
    assert _table(design.read()["clearance"], "Nets with a voltage").rows[0].cells[-1] == "too close in 1 place"
    assert design.findings["study-returns-+3.3V-crosses-a-gap-on-B.Cu"].title == (
        "+3.3V crosses a gap on B.Cu: no plane for 9.74 mm, the way round is 98.8 mm; 1 place listed, limit 0")


def test_a_second_solution_that_failed_says_why(tmp_path):
    def change(record):
        one, two = record["loops"]
        one["margin_check"] = {"margin_mm": 7, "error": "out of memory"}
        one["cross_check"] = {"solver": "PyPEEC 5.6", "voxel_mm": 0.1, "error": "the copper is finer than a voxel"}
        two["cross_check"] = {"solver": "PyPEEC 5.6", "voxel_mm": 0.1, "L_nH": 1.49, "R_mOhm": 7.9, "apart_pct": -2.0,
                              "voxels": 812, "grid": [12, 9, 4], "notes": ["two voxels were left empty"]}
        record["couplings"][0]["margin_check"] = {"margins_mm": [7, 9], "error": "out of memory"}
    design = Design("failed", tmp_path)
    design.edit("loops", change)
    study = design.read()["loops"]
    one, two, both = (dict(row.cells for row in _table(study, f"{name}: how it was worked out").rows)
                      for name in ("U2 input cap", "U2 input cap, no limit", "cap into cap"))
    title = "Checked with PyPEEC 5.6 on 0.1 mm voxels"
    assert one["With 7 mm round the pads"] == "not solved: out of memory"
    assert one[title] == "not solved: the copper is finer than a voxel"
    assert two[title] == "1.49 nH (-2 %), 7.9 mΩ, 812 voxels in a grid of 12, 9, 4"
    assert both["With 7 and 9 mm round the pads"] == "not solved: out of memory"
    assert study.notes == ["U2 input cap, no limit: Two voxels were left empty."]


def test_a_rail_whose_fault_is_set_up_wrongly_still_says_which_limits_it_misses(tmp_path):
    def wrong(record):
        rail = record["rails"][0]
        rail.update(status="error", detail="`fault_at` must be on the rail's net, VBUS")
        for key in ("fault", "over", "notes"):
            del rail[key]
    design = Design("failed", tmp_path)
    design.edit("rails", wrong)
    rails, name = design.read()["rails"], "VBUS plug to jumper"
    why = "fault_at must be on the rail's net, VBUS; drop 10.183 mV, limit 3 mV; resistance 5.0913 mΩ, limit 1 mΩ"
    assert rails.tables[0].rows[0].cells[-1] == f"not solved: {why}"
    assert design.findings["study-rails-VBUS-plug-to-jumper-error"].title == f"{name}: not solved, {why}"
    assert _table(rails, f"{name}: how it was worked out")


def test_the_hottest_point_need_not_be_at_a_pad(tmp_path):
    design = Design("passed", tmp_path)
    design.edit("thermal", lambda r: [r["heat"][0]["hottest"].pop(key) for key in ("near", "pad")])
    study = design.read()["thermal"]
    row = _table(study, "Heat cases").rows[0]
    assert row.cells[5] == row.place.layer == "F.Cu"
    assert _table(study, "Programming: how it was worked out").rows[0].cells == [
        "Hottest point", f"{row.place.x:g}, {row.place.y:g} mm on F.Cu"]


def test_a_rail_without_a_via_keeps_its_limit_for_vias(tmp_path):
    def change(record):
        for key in ("via_max_A", "via_at", "vias", "vias_carrying"):
            del record["rails"][0][key]
        record["rails"][0]["max_via_A"] = 1
    design = Design("passed", tmp_path)
    design.edit("rails", change)
    study = design.read()["rails"]
    assert "ok   Largest via current | no via | 1 A | ok" in _lines(_table(study, "VCC to the logic: its limits"))


def test_a_heat_case_whose_only_limit_names_no_part_of_the_board_is_measured_and_not_passed(tmp_path):
    def change(record):
        case = record["heat"][0]
        case.update(part_max_C={"U99": 60}, notes=["part_max_C names U99, which matches no part with copper pads"])
        del case["max_C"], case["max_rise_K"], case["part_limits"]
    design = Design("passed", tmp_path)
    design.edit("thermal", change)
    study = design.read()["thermal"]
    assert (study.state, study.reason, study.notes) == (
        "measured", "No limit could be judged, so the values are measurements only.",
        ["Programming: part_max_C names U99, which matches no part with copper pads."])
    assert study.tables[0].rows[0].cells[-1] == "not judged"


def test_what_has_moved_since_the_record_before_is_said(tmp_path):
    def change(record):
        record["rails_since"] = {"record": "2026-01-02T03:04:05Z", "board_changed": True, "rails": [
            {"name": "VCC to the logic", "change": "moved", "was_drop_mV": 9.25, "was_status": "ok"},
            {"name": "Programming voltage", "change": "new"}], "removed": ["Old rail"]}
    design = Design("passed", tmp_path)
    design.edit("rails", change)
    title = "Moved since the record of 2026-01-02 03:04 UTC, made from another state of the board"
    assert _lines(_table(design.read()["rails"], title)) == [
        "-    VCC to the logic | moved | 9.25 mV, ok", "-    Programming voltage | new | –",
        "-    Old rail | not set up any more | –"]
    design = Design("again", tmp_path)
    design.edit("returns", lambda r: r["returns_since"]["gone"][0].update(count=3))
    moved = next(t for t in design.read()["returns"].tables if t.title.startswith("Moved since"))
    assert _lines(moved)[-1] == "-    /LED1 runs off the plane on B.Cu, 3 times | gone | –"


def test_nets_that_kicad_says_are_not_routed_yet_do_not_fail_the_self_test(tmp_path):
    def change(record):
        record["status"] = record["selftest"]["status"] = "ok"
        for net in record["selftest"]["split"]:
            net["unrouted"] = "kicad"
    design = Design("open", tmp_path)
    design.edit("selftest", change)
    study = design.read()["selftest"]
    rows = _table(study, "Nets in more than one piece of copper").rows
    assert study.state == "passed" and not any(f.study[1] == "selftest" for f in design.findings.values())
    assert {(r.state, r.cells[3]) for r in rows} == {("warn", "not routed yet, as KiCad's DRC says")}


def test_what_this_version_does_not_know_is_no_reason_to_stop(tmp_path):
    design, circuits = Design("passed", tmp_path), Design("circuits", tmp_path)
    before = design.read()["rails"]
    design.edit("rails", lambda r: (r.update(more={"a": 1}), r["rails"][0].update(more=[1])))
    study = design.read()["rails"]
    assert (study.state, study.tables) == ("passed", before.tables)
    circuits.edit("input-filter", lambda r: r["analyses"][0].update(
        tolerance={"runs": 200, "log": "/home/someone/all.log"}, worst_parts=[
            {"part": "R201", "moves_it_by": "3 %"}, {"part": "C202", "limit": 5}]))
    study = circuits.read()["input-filter"]
    assert _lines(_table(study, "Response: tolerance")) == ["-    runs = 200, log = all.log"]
    assert _table(study, "Response: worst parts").columns == ["part", "moves it by", "limit"]
    assert _lines(_table(study, "Response: worst parts")) == ["-    R201 | 3 % | –", "-    C202 | – | 5"]


def test_a_record_of_a_newer_form_does_not_pass_but_is_shown(tmp_path):
    design = Design("failed", tmp_path)
    before = design.read()["rails"], design.findings
    design.edit("rails", lambda r: r.update(schema=2))
    study = design.read()["rails"]
    assert (study.state, study.tables, study.notes) == ("unreadable", before[0].tables, before[0].notes)
    assert study.reason == ("Its record is of a newer form (schema 2) than this version of kicad-review knows (schema 1), "
                            "so something in it may be missing here.")
    f = design.findings.pop("study-rails-unreadable")
    assert design.findings == before[1] and f.blocks and f.advice == "Use a newer kicad-review."
    assert f.title == "Supply rails: its record is of a newer form (schema 2)"      # accepted once, a schema 3 is open again


def test_a_record_that_does_not_say_what_its_models_were_is_up_to_date_with_a_note(tmp_path):
    design = Design("circuits", tmp_path)
    for name in ("input-filter", "supply-input"):
        design.edit(name, lambda r: r.pop("models_sha256"))
    found = design.read()
    note = "The record has no checksum of its models, so a change of one would not be noticed."
    assert [(s.stale, note in s.notes) for s in (found["input-filter"], found["supply-input"])] == [
        ([], False), ([], True)]                                # the filter has no models


def test_a_check_that_only_a_newer_kicad_physics_knows_is_not_passed_over(tmp_path):
    design = Design("passed", tmp_path)
    for name in ("emissions", "rails-old"):
        shutil.copytree(design.records / "rails", design.records / name)
    design.edit("emissions", lambda r: r.update(check="emissions"))
    study = design.read()["emissions"]
    assert (study.state, study.reason) == (
        "unreadable", "This version of kicad-review does not know this check of kicad-physics.")
    assert [(f.id, f.severity, f.advice) for f in design.findings.values()] == [
        ("study-emissions-unreadable", "high", "Use a newer kicad-review.")]
    assert design.warnings == [
        "the record rails-old of kicad-physics is not in this review: it is a copy of a record of the check rails"]


def test_a_circuit_that_measured_nothing_says_so(tmp_path):
    design = Design("circuits", tmp_path)
    design.edit("input-filter", lambda r: r.update(analyses=[]))
    design.edit("filter-too-slow", lambda r: r["analyses"][0].update(checks=[]))
    design.edit("filter-without-limits", lambda r: r["analyses"][0]["checks"][0].update(value=None))
    found = design.read()
    assert (found["input-filter"].state, found["input-filter"].reason) == (
        "measured", "It has no analysis, so nothing was simulated.")
    assert found["filter-too-slow"].notes == ["The analysis Response ran, but its settings ask for no value of it."]
    assert _lines(found["filter-without-limits"].tables[0]) == [
        "warn Net-(U301B-+) | high corner | not found in the run | no limit set | not judged | same"]


def test_noise_of_a_unit_is_noise_of_its_part(tmp_path):
    def change(record):
        record["parts"] += ["U201A"]                                    # a part of its own
        record["analyses"][1]["contributors"] = [{"part": part} for part in ("U201B", "U201A", "R203")]
    design = Design("circuits", tmp_path)
    design.edit("filter-and-amplifier", change)
    rows = _table(design.read()["filter-and-amplifier"], "Noise: where the noise comes from").rows
    assert [(row.cells[0], row.state) for row in rows] == [("U201B", "warn"), ("U201A", ""), ("R203", "")]


def test_the_pictures_of_a_study_have_names_for_people(tmp_path):
    design = Design("failed", tmp_path)
    record = _json(design.records / "rails" / "summary.json")
    for name in [record["rails"][1]["plot"], "rail_10_more.png", "rail_9_more.png"]:
        (design.records / "rails" / name).touch()
    assert [(name, file.name) for name, file in design.read()["rails"].pictures] == [
        ("5V to four ports", record["rails"][1]["plot"]), ("rail 9 more", "rail_9_more.png"),
        ("rail 10 more", "rail_10_more.png")]


# ---------------------------------------------------------------- findings
def test_the_id_of_a_finding_stays_while_its_numbers_change_but_covers_no_other_limit(tmp_path):
    def change(record):
        rail = record["rails"][1]
        rail.update(drop_mV=41.2, over=["drop 41.2 mV, limit 5", "peak current density 99 A/mm², limit 30"])

    def another(record):
        record["rails"][1]["over"].append("largest via 3.1 A, limit 3")
    design = Design("failed", tmp_path)
    design.read()
    before = list(design.findings)
    design.edit("rails", change)
    design.read()
    assert list(design.findings) == before
    f = design.findings["study-rails-5V-to-four-ports-drop-peak-current-density"]
    assert f.title == "5V to four ports: drop 41.2 mV, limit 5; peak current density 99 A/mm², limit 30"
    design.edit("rails", another)
    design.read()
    assert set(design.findings) - set(before) == {"study-rails-5V-to-four-ports-drop-peak-current-density-largest-via"}


@pytest.mark.parametrize("first, second, both", [
    ("J1:1", "J1:1", "J1-1"), ("5V (USB)", "5V, USB", "5V-USB")])           # the first as two without a name have it
def test_things_with_the_same_or_alike_names_keep_ids_of_their_own(first, second, both, tmp_path):
    design = Design("failed", tmp_path)
    design.edit("rails", lambda r: [rail.update(name=name) for rail, name in zip(r["rails"], (first, second))])
    assert [row.cells[0] for row in design.read()["rails"].tables[0].rows[:2]] == [first, f"{second} (2)"]
    other = f"study-rails-{both}-2-drop-peak-current-density"
    assert design.findings[other].title.startswith(f"{second} (2): drop 36.5 mV, limit 5; ")
    design.edit("rails", lambda r: r["rails"][0].update(status="ok", over=[], max_drop_mV=None, max_mOhm=None))
    design.read()
    assert [name for name in design.findings if f"rails-{both}" in name] == [other]         # not the id of the first


def test_analyses_with_the_same_name_are_told_apart(tmp_path):
    design = Design("circuits", tmp_path)
    design.edit("input-filter", lambda r: r["analyses"][1].update(name="Response"))
    assert [t.title for t in design.read()["input-filter"].tables[:2]] == [
        "Response: small-signal sweep", "Response (2): transient run"]


def test_nets_whose_names_differ_only_in_a_sign_have_findings_of_their_own(tmp_path):
    def change(record):
        for split, net in zip(record["selftest"]["split"], ("/U7D+", "/U7D-", "/U7D")):
            split.update(net=net, unrouted=None)
    design = Design("open", tmp_path)
    design.edit("selftest", change)
    design.read()
    assert {"study-selftest-/U7D+", "study-selftest-/U7D-", "study-selftest-/U7D"} <= set(design.findings)


@pytest.mark.parametrize("folder, name", [("passed", "rails"), ("circuits", "input-filter")])
def test_a_record_that_failed_without_saying_why_never_passes(folder, name, tmp_path):
    design = Design(folder, tmp_path)
    design.edit(name, lambda r: r.update(status="fail"))
    study = design.read()[name]
    assert (study.state, study.reason) == ("failed", "Its record has the result fail and does not say why.")
    assert [f.severity for f in design.findings.values() if f.study[1] == name] == ["high"]


def test_the_tool_decides_whether_a_limit_is_kept_as_it_knows_more_digits_than_its_record(tmp_path):
    def hotter(record):
        record["status"], case = "fail", record["heat"][0]
        case.update(status="over", over=["U3 is at 110.0 °C (its pads), over 110 °C"])      # 110.004
        case["part_limits"][0]["C"] = 110
        case["part_limits"][1].update(C=33.96, limit_C=33.958)                                          # 33.956
    design = Design("passed", tmp_path)
    design.edit("rails", lambda r: r["rails"][0].update(drop_mV=14.459, max_drop_mV=14.4586))       # 14.4585
    design.edit("thermal", hotter)
    found = design.read()
    assert found["rails"].state == "passed" and found["thermal"].state == "failed"
    assert _lines(_table(found["thermal"], "Programming: parts with a limit"))[0] == "fail U3 | 110 | 110 | pads"
    assert [f.title for f in design.findings.values()] == ["U3 in Programming: 110 °C, limit 110 °C"]
    design = Design("failed", tmp_path)
    design.edit("rails", lambda r: r["rails"][1].update(drop_mV=5, over=["drop 5 mV, limit 5"]))        # 5.0004
    design.edit("impedance", lambda r: r["impedance"][0].update(off_mm=1.87))                           # 1.874
    found = design.read()
    assert [_lines(_table(found[name], title))[0] for name, title in (
        ("rails", "5V to four ports: its limits"), ("impedance", "USB upstream: its limits"))] == [
        "fail Drop | 5 mV | 5 mV | over the limit",
        "fail Length that is off its target | 1.87 mm | 1.87 mm | over the limit"]


@pytest.mark.parametrize("folder, name, change, title", [
    ("passed", "rails", lambda r: r["rails"][0].update(drop_mV=14.459, max_drop_mV=14.4584),
     "VCC to the logic: drop 14.459 mV, limit 14.4584 mV"),
    ("passed", "thermal", lambda r: r["heat"][0]["part_limits"][0].update(C=110.1),
     "U3 in Programming: 110.1 °C, limit 110 °C"),
    *(("circuits", "input-filter", lambda r, value=value: r["analyses"][0]["checks"][0].update(value=value),
       f"high corner at Net-(U201B-+) in Response: {shown}, limit 500 Hz to 600 Hz")
      for value, shown in ((600.1, "600.1 Hz"), (499.9, "499.9 Hz"), (None, "not found in the run"))),
    ("circuits", "input-filter", lambda r: r["analyses"][0]["checks"][0].pop("passed"),
     "high corner at Net-(U201B-+) in Response: 559 Hz, limit 500 Hz to 600 Hz")])
def test_a_value_has_to_keep_its_limit_and_its_record_has_to_say_so(folder, name, change, title, tmp_path):
    design = Design(folder, tmp_path)
    design.edit(name, change)
    study = design.read()[name]
    assert study.state == "failed" and study.tables[0].rows[0].state == "fail"
    assert [f.title for f in design.findings.values() if f.study[1] == name and f.blocks] == [title]


def test_a_fault_can_be_too_hot_where_nothing_melts(tmp_path):
    def warm(record):
        fault = record["rails"][0]["fault"]
        fault["max_C"] = 200
        fault["copper"].update(end_C=201, melts_after_ms=900)
        fault["via"].update(end_C=199, melts_after_ms=900)
    design = Design("failed", tmp_path)
    design.edit("rails", warm)
    rows = _table(design.read()["rails"], "VBUS plug to jumper: after a fault of 40 A for 500 ms at JP1:1").rows
    assert [(row.cells[0], row.state) for row in rows] == [("Hardest-worked copper", "fail"), ("Hardest-worked via", "ok")]


@pytest.mark.parametrize("low, high, unit, limit", [
    (1, 1e6, "Hz", "1 Hz to 1 MHz"), (1e-9, 1e-6, "F", "1 nF to 1 µF"), (-1, 1e-3, "V rms", "-1 V rms to 1 mV rms"),
    (0, 5, "V", "0 V to 5 V"), (0.9, 1.1, "V", "0.9 V to 1.1 V"), (-0.05, 0.05, "V", "-50 mV to 50 mV")])
def test_the_ends_of_a_limit_have_one_unit_unless_they_are_far_apart(low, high, unit, limit, tmp_path):
    design = Design("circuits", tmp_path)
    design.edit("input-filter", lambda r: r["analyses"][0]["checks"][0].update(min=low, max=high, unit=unit, value=0))
    assert design.read()["input-filter"].tables[0].rows[0].cells[3] == limit


def test_a_value_far_below_zero_is_not_over_its_limit(tmp_path):
    def cold(record):
        record["heat"][0].update(ambient_C=-40, hottest_C=-12, rise_K=28, max_C=10, max_rise_K=20, part_limits=[],
                                 over=["the hottest copper is 28.0 K over the air, more than 20 K"])
    design = Design("failed", tmp_path)
    design.edit("loops", lambda r: r["loops"][0]["switching"].update(field_dBuV_m=-52.3))
    design.edit("thermal", cold)
    found = design.read()
    assert _lines(_table(found["loops"], "U2 input cap: its limits"))[1:] == [
        "fail Overshoot of the switch node | 1.97 V | 1 V | over the limit",
        "ok   Field at 3 m | -52.3 dBµV/m | 20 dBµV/m | ok"]
    assert _lines(_table(found["thermal"], "All ports on: its limits")) == [
        "ok   Hottest copper | -12 °C | 10 °C | ok", "fail Its rise over the air | 28 K | 20 K | over the limit"]
    assert design.findings["study-loops-U2-input-cap-overshoot-of-the-switch-node"].title == (
        "U2 input cap: overshoot of the switch node 1.97 V, limit 1 V")


def test_a_part_with_two_limits_is_judged_by_each(tmp_path):
    def change(record):
        case = record["heat"][0]
        case["part_limits"] += [{"ref": "U2", "C": 460.77, "limit_C": x, "of": "pads"} for x in (200, 500)]
        case["over"].append("U2 is at 460.8 °C (its pads), over 200 °C")
    design = Design("failed", tmp_path)
    design.edit("thermal", change)
    found = studies.read(SimpleNamespace(warnings=[]), *design.design())
    heat = next(s for s in found if s.name == "thermal")
    assert _lines(_table(heat, "All ports on: parts with a limit")) == [
        "fail U2 | 460.77 | 125 | pads", "fail U1 | 237.14 | 60 | pads", "fail U2 | 460.77 | 200 | pads",
        "ok   U2 | 460.77 | 500 | pads"]
    assert [f.title for f in studies.findings(found, []) if f.id == "study-thermal-U2-in-All-ports-on"] == [
        "U2 in All ports on: 460.77 °C, limit 125 °C", "U2 in All ports on: 460.77 °C, limit 200 °C"]


# ---------------------------------------------------------------- records that are missing, damaged or of another board
@pytest.mark.parametrize("folder, count", [("failed", 8), ("circuits", 6)])
def test_studies_that_are_set_up_and_have_no_record_at_all_are_missing(folder, count, tmp_path):
    design = Design(folder, tmp_path)
    shutil.rmtree(design.records)
    assert [s.state for s in design.read().values()] == ["missing"] * count
    assert [f.severity for f in design.findings.values()] == ["high"] * count


def test_a_check_that_was_never_run_is_a_study_too(tmp_path):
    design = Design("passed", tmp_path)
    shutil.rmtree(design.records / "rails")
    (design.records / "thermal" / "summary.json").unlink()
    found = design.read()
    assert (found["rails"].state, found["rails"].record, found["rails"].tables) == ("missing", None, [])
    assert found["thermal"].state == "error"
    never, unfinished = design.findings.values()
    assert (never.id, never.severity, never.text) == (
        "study-rails-never-run", "high", "It is set up, and it was never run.")
    assert never.advice == 'Run: kicad-physics rails "pic_programmer.kicad_pcb"'
    assert (unfinished.id, unfinished.severity, unfinished.title) == (
        "study-thermal-error", "high", "Heat: did not finish")
    assert [s.state for s in found.values()].count("passed") == 5


WRONG_FORM = "something in it has the wrong form."


@pytest.mark.parametrize("text, reason", [
    (b"", "it is damaged from line 1 on (Expecting value)."), (b"{\n", "it is damaged from line 2 on (Expecting"),
    (b"\xef\xbb\xbf{}", "it is damaged from line 1 on (Unexpected UTF-8 BOM"),
    (b"\xff\xfe{}", "it is not a text in UTF-8."), (b"[" * 100_000 + b"]" * 100_000, WRONG_FORM), (b"[]", WRONG_FORM),
    (b"null", WRONG_FORM), (b'{"rails": [1]}', WRONG_FORM), (b'{"rails": {"a": 1}, "status": "ok"}', WRONG_FORM),
    (b"{}", "it holds no results."), (b'{"schema": 1, "status": "ok"}', "it holds no results."),
    (b'{"check": "loops", "loops": [{"name": "a"}]}', "it is a record of the check loops.")])
def test_a_damaged_record_is_a_finding_and_stops_no_other_study(text, reason, tmp_path):
    design = Design("passed", tmp_path)
    design.write("rails", text)
    found = design.read()
    study = found["rails"]
    assert study.state == "unreadable" and study.reason.startswith(f"Its record cannot be read: {reason}")
    assert study.stale == []                    # nobody knows what it was made from
    assert [(f.id, f.severity) for f in design.findings.values()] == [("study-rails-unreadable", "high")]
    assert [s.state for s in found.values()].count("passed") == 6


@pytest.mark.parametrize("folder, name", [("failed", "rails"), ("circuits", "input-filter")])
def test_a_file_that_cannot_be_opened_is_a_finding_and_no_reason_to_stop(folder, name, monkeypatch, tmp_path):
    design, opened, locked = Design(folder, tmp_path), Path.open, []
    others = design.read()
    del others[name]

    def refuse(path, *args, **kwargs):
        if path in locked:
            raise PermissionError(13, "Permission denied", str(path))
        return opened(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", refuse)
    locked.append(design.records / name / "summary.json")
    found = design.read()
    study = found.pop(name)
    assert (study.state, study.reason) == (
        "unreadable", "Its record cannot be read: Permission denied: summary.json.")
    assert found == others
    locked.append(design.settings)
    study, = design.read().values()
    assert (study.title, study.state, study.reason) == (
        f"Files of {design.tool}", "unreadable", f"Permission denied: {design.settings.name}.")
    assert [f.severity for f in design.findings.values()] == ["high"]


def test_a_blank_name_is_a_dash(tmp_path):
    design = Design("passed", tmp_path)
    design.edit("rails", lambda r: r["rails"][0].update(name=" "))
    assert _table(design.read()["rails"], "Supply rails").rows[0].cells[0] == "–"


GONE = object()


def _paths(thing, at=()):
    for key, x in thing.items() if isinstance(thing, dict) else enumerate(thing) if isinstance(thing, list) else ():
        yield (*at, key)
        yield from _paths(x, (*at, key))


def _damaged(record, path, value):
    record = thing = copy.deepcopy(record)
    for key in path[:-1]:
        thing = thing[key]
    if value is GONE:
        del thing[path[-1]]
    else:
        thing[path[-1]] = value
    return record


@pytest.mark.parametrize("folder", [*PHYSICS, "circuits"])
def test_no_damaged_value_stops_the_reader_or_makes_a_failed_study_pass(folder, tmp_path):
    design = Design(folder, tmp_path)
    before = {name: s.state for name, s in design.read().items() if s.record}
    records = {name: _json(design.records / name / "summary.json") for name in before}
    damages = {name: zip(_paths(r), itertools.cycle([GONE, None, "x", [], {"x": 1}, -1, [None]]))
               for name, r in records.items()}
    while damages:
        for name in list(damages):
            path, value = next(damages[name], (None, None))
            if path:
                design.write(name, json.dumps(_damaged(records[name], path, value)))
            else:
                del damages[name]
                shutil.rmtree(design.records / name)
        for name, study in design.read().items():
            assert before.get(name) not in ("failed", "error") or study.state != "passed"
            for table in study.tables:
                for row in table.rows:
                    assert len(row.cells) == len(table.columns) and all(c.strip() for c in row.cells), (name, row)


def test_a_record_of_another_board_is_never_shown(tmp_path):
    design = Design("passed", tmp_path)
    design.edit("rails", lambda r: r["board"].update(file="other.kicad_pcb", sha256="0" * 64))
    design.edit("thermal", lambda r: r["board"].update(file="old_name.kicad_pcb"))      # this board, since renamed
    found = design.read()
    assert (found["rails"].state, found["rails"].tables, found["thermal"].state) == ("missing", [], "passed")
    assert found["rails"].reason == ("It is set up, and it was never run: the record in its folder was made from "
                                     "other.kicad_pcb.")


# ---------------------------------------------------------------- records that are out of date
def _more(file):
    file.write_bytes(file.read_bytes() + b"\n")


@pytest.mark.parametrize("folder, changed, stale, names", [
    ("passed", "pic_programmer.kicad_pcb", "the board", None),
    ("passed", "pic_programmer.physics.toml", "the physics settings", None),
    ("circuits", "complex_hierarchy.kicad_sch", "a sheet", None),
    ("circuits", "light.kicad_sch", "a sheet", None),
    ("circuits", "complex_hierarchy.spice.toml", "the SPICE settings", None),
    ("circuits", "models/dual_opamp.lib", "the SPICE models", {"filter-and-amplifier"})])
def test_a_change_of_what_a_record_was_made_from_is_named_and_is_a_finding(folder, changed, stale, names, tmp_path):
    design = Design(folder, tmp_path)
    _more(design.folder / changed)
    found = design.read()
    old = {name for name, s in found.items() if s.stale}
    assert old == (names or set(found)) and {tuple(found[name].stale) for name in old} == {(stale,)}
    ids = {id for id, f in design.findings.items() if f.rule == "stale"}
    assert len(ids) == len(old) and all(design.findings[id].severity == "high" for id in ids)
    assert all(f"out of date, since {stale} changed" in design.findings[id].title for id in ids)
    _more(design.folder / changed)
    design.read()
    assert not ids & set(design.findings)           # whoever accepted the change before has not accepted this one


@pytest.mark.parametrize("folder", ["passed", "circuits"])
def test_other_line_ends_make_no_record_out_of_date(folder, tmp_path):
    """KiCad writes CR LF on Windows, and git changes that on the way to a computer with another system."""
    design = Design(folder, tmp_path)
    for end in (b"\r\n", b"\n"):
        for file in design.folder.rglob("*"):
            if file.suffix in (".kicad_pcb", ".kicad_sch", ".toml", ".lib"):
                file.write_bytes(file.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", end))
        assert design.read() and not [s for s in design.read().values() if s.stale]
        design.renew()                              # the records are now of files with these line ends
    _more(design.settings)
    assert all(len(s.stale) == 1 for s in design.read().values())


def test_a_study_that_is_not_set_up_any_more_is_shown_only_if_it_still_holds(tmp_path):
    design = Design("failed", tmp_path)
    design.swap("[[keepout]]", "[[selftest.old]]")
    design.swap("[clearance]", "[selftest.older]")
    assert "keepout" not in design.read() and [w[:44] for w in design.warnings] == [
        "the record clearance of kicad-physics is not", "the record keepout of kicad-physics is not i"]
    design.renew()                                  # both are up to date, and did not pass
    assert "keepout" not in design.read() and len(design.warnings) == 2
    for state, table in (("passed", "[[keepout]]"), ("measured", "[returns]")):
        design, name = Design(state, tmp_path), table.strip("[]")
        design.swap(table, "[[selftest.old]]")
        assert name not in design.read() and len(design.warnings) == 1
        design.renew()
        assert design.read()[name].state == state and not design.warnings


@pytest.mark.parametrize("folder, right, wrong", [
    ("passed", "[[rail]]", "[[rails]]"), ("passed", "[[line]]", "[[lien]]"), ("passed", "[returns]", "[return]"),
    ("measured", "[[loop]]", "[loops]"), ("circuits", "[[circuit]]", "[[circiut]]")])
def test_a_table_of_the_settings_that_no_study_knows_is_named(folder, right, wrong, tmp_path):
    design = Design(folder, tmp_path)
    design.swap(right, wrong)
    design.settings.write_text(f"voxel_mm = 0.1\n{design.settings.read_text('utf-8')}", "utf-8")      # this is no table
    design.read()
    assert design.warnings[0] == f"{design.settings.name} has the table {wrong}, which belongs to no study that is known " \
                                 "here, so nothing in it was looked at: is its name right?"


@pytest.mark.parametrize("name, states", [
    ("Input-filter", ["passed", "missing"]), ("Input filter", ["missing", "passed"])])      # a later one overwrites it
def test_two_circuits_with_one_folder_are_told_apart(name, states, tmp_path):
    design = Design("circuits", tmp_path)
    design.swap('name = "Filter too slow"', f'name = "{name}"')
    design.renew()
    found = design.read()
    both = [found["input-filter"], found["input-filter.2"]]
    assert ([s.title for s in both], [s.state for s in both]) == (["Input filter", name], states)
    assert both[states.index("missing")].reason == (
        "It is set up, and it was never run: the record in its folder is of another circuit with the name Input "
        "filter. Give one of the two another name.")


def test_a_record_of_another_circuit_is_never_shown(tmp_path):
    design = Design("circuits", tmp_path)
    shutil.copytree(design.records / "input-filter", design.records / "supply-input", dirs_exist_ok=True)
    found = design.read()
    assert (found["input-filter"].state, found["supply-input"].state) == ("passed", "missing")


def test_a_circuit_without_a_name_is_not_run_by_its_name(tmp_path):
    design = Design("circuits", tmp_path)
    design.swap('name = "Supply input"\n', "")
    shutil.rmtree(design.records / "input-filter")
    design.read()
    run = 'Run: kicad-spice run "complex_hierarchy.kicad_sch"'
    assert design.findings["study-spice-input-filter-never-run"].advice == f'{run} --circuit "Input filter"'
    assert design.findings["study-spice-circuit-never-run"].advice == run


@pytest.mark.parametrize("folder, old, new, reason", [
    ("passed", "[returns]", "[returns", "pic_programmer.physics.toml cannot be read as TOML: "),
    ("passed", "# Limits", "\ufeff# Limits", "pic_programmer.physics.toml starts with a byte order mark: "),
    ("circuits", "[[circuit]]", "[[circuit]", "complex_hierarchy.spice.toml cannot be read as TOML: ")])
def test_settings_that_cannot_be_read_are_a_finding_of_their_own(folder, old, new, reason, tmp_path):
    design = Design(folder, tmp_path)
    count = len(design.read())
    design.swap(old, new)
    found = design.read()
    broken = found.pop("settings")
    assert broken.state == "unreadable" and broken.reason.startswith(reason) and str(tmp_path) not in broken.reason
    assert f"study-{'spice-' * (folder == 'circuits')}settings-unreadable" in design.findings
    assert len(found) == count
    changed = "the physics settings" if folder == "passed" else "the SPICE settings"
    assert all(study.stale == [changed] for study in found.values())


def test_models_that_cannot_be_read_are_a_finding_of_their_own(tmp_path):
    design = Design("circuits", tmp_path)
    (design.folder / "models" / "models.toml").write_text("[models", encoding="utf-8")
    found = design.read()
    assert found["settings"].reason.startswith("complex_hierarchy.spice.toml cannot be used: the library models: ")
    assert {name: s.stale for name, s in found.items() if s.stale} == {
        name: ["the SPICE models"] for name in (AMPLIFIER, DIODE)}


def test_a_model_on_another_computer_is_not_opened():
    """Windows tells a foreign server who asks."""
    with pytest.raises(OSError, match="it lies on another computer than the project"):
        studies._text(PureWindowsPath("//server/share/x.lib"), PureWindowsPath("C:/work"))


@pytest.mark.parametrize("gone, away", [
    (["dual_opamp.lib"], {AMPLIFIER: "dual_opamp.lib"}),
    (["dual_opamp.lib", "models.toml"], {AMPLIFIER: "from the library models", DIODE: "from the library models"})])
def test_a_model_that_is_not_here_is_told_and_blocks_nothing(gone, away, tmp_path):
    """As on GitHub, if its maker lets nobody pass it on. kicad-spice itself stops there."""
    design = Design("circuits", tmp_path)
    before = design.read()
    for name in gone:
        (design.folder / "models" / name).unlink()
    found = design.read()
    assert [(s.name, s.state, s.stale) for s in found.values()] == [(s.name, s.state, []) for s in before.values()]
    assert {name: s.away for name, s in found.items() if s.away} == {name: [file] for name, file in away.items()}
    f = design.findings[f"study-spice-{AMPLIFIER}-not-here-{away[AMPLIFIER].replace(' ', '-')}"]
    assert f.title == f"Filter and amplifier: passed, but its SPICE model {away[AMPLIFIER]} is not here"
    assert f.severity == "medium" and f.text.startswith("Nobody can tell here whether it has changed since.")
    assert any(f"Its SPICE model {away[AMPLIFIER]} is not here. Nobody" in note for note in found[AMPLIFIER].notes)
    if shutil.which(design.tool):
        assert _status(design)[0] == 2
    _more(design.settings)                          # what is out of date has to run again anyway
    assert design.read()[AMPLIFIER].stale == ["the SPICE settings"]
    assert not any("not-here" in name for name in design.findings)


@pytest.mark.parametrize("libraries, changed, stale, away", [
    ('["models", "C:\\\\parts\\\\ti"]', False, [], []),                                    # the checksum is the same
    ('["models", "C:\\\\parts\\\\ti"]', True, [], ["from the library ti"]),                  # which may have the model too
    ('["ti", "models", "on"]', True, [], ["from the library ti or on"]),
    ('["ti", "models"]', True, ["the SPICE models"], [])])                               # the later library counts
def test_a_library_that_is_not_here_excuses_only_models_that_it_may_have(libraries, changed, stale, away, tmp_path):
    design = Design("circuits", tmp_path)
    design.swap('["models"]', libraries)
    design.renew()
    if changed:
        _more(design.folder / "models" / "dual_opamp.lib")
    study = design.read()[AMPLIFIER]
    assert (study.state, study.stale, study.away) == ("passed", stale, away)


def test_a_project_without_studies_has_none(tmp_path):
    board, sheets = model.Board(tmp_path / "a.kicad_pcb"), model.Schematic(tmp_path / "a.kicad_sch")
    assert studies.read(SimpleNamespace(warnings=[]), board, sheets) == []
    assert studies.read(SimpleNamespace(warnings=[]), None, None) == []


def test_circuits_that_are_set_up_for_a_sheet_alone_are_not_passed_over(tiny):
    (tiny / "light.spice.toml").write_text('[[circuit]]\nname = "LED"\nrefs = ["D1"]\n', encoding="utf-8")
    warnings = []
    assert studies.read(SimpleNamespace(warnings=warnings), None, schematic.read(tiny / "tiny.kicad_sch")) == []
    assert warnings == ["light.spice.toml is not in this review, because it is about the sheet light.kicad_sch alone: "
                        "`kicad-spice status light.kicad_sch` says how its circuits are"]


@pytest.mark.parametrize("folder", ["failed", "passed", "open", "circuits"])
def test_the_state_of_a_study_needs_only_the_checksums_of_the_design(folder, tmp_path):
    design = Design(folder, tmp_path)
    found = design.read()
    board, sheets = design.design()
    bare = studies.read(SimpleNamespace(warnings=[]), board and model.Board(board.path, board.sha256),
                        sheets and model.Schematic(sheets.path, sha256=sheets.sha256))
    assert [(s.name, s.state, s.stale, s.sha256) for s in bare] == [
        (s.name, s.state, s.stale, s.sha256) for s in found.values()]


# ---------------------------------------------------------------- the two tools themselves
SAID = {"the board file has changed": "the board", "the sidecar file has changed": "the physics settings",
        "the schematic has changed": "a sheet", "the sidecar has changed": "the SPICE settings",
        "a model has changed": "the SPICE models"}
MODELS = '''
[models.LM358N]
kind = "opamp"
units = [[3, 2, 1, 8, 4], [5, 6, 7, 8, 4]]
gbw = 1e6
[models.TVS]
kind = "open"
[models.Quiet]
kind = "subckt"
pins = [1, 2]
spice = """
.subckt QUIET a b PARAMS: x=1
R1 a b RQ 1k
.model RQ RES T_ABS=-273.15
.ends
"""
'''


def _tool(name):
    return pytest.mark.skipif(not shutil.which(name), reason=f"{name} is not on the PATH")


def _status(design):
    """(exit code, {name or title of a study: (did it pass?, what has changed)}) as the tool's status command says."""
    run = subprocess.run([design.tool, "status", design.file.name, "--json", "status.json"], cwd=design.folder,
                         capture_output=True, text=True)
    records = _json(design.folder / "status.json")["records"] if run.returncode < 2 else {}
    if isinstance(records, list):
        records = {r["circuit"]: r for r in records}
    return run.returncode, {name: (r.get("status") == "ok", [SAID[x] for x in r.get("stale", [])])
                            for name, r in records.items()}


def _agree(design):
    """Our answer must be that of the tool, for each study and for them all."""
    found = design.read()
    ours = {s.title if design.tool == "kicad-spice" else s.name: (s.state in ("passed", "measured"), s.stale)
            for s in found.values()}
    code, theirs = _status(design)
    assert ours == theirs
    assert (code == 0) == all(passed and not stale for passed, stale in ours.values())


def _lose_all(design):
    shutil.rmtree(design.records)


def _lose_some(design):
    names = sorted(p.parent.name for p in design.records.glob("*/summary.json"))
    shutil.rmtree(design.records / names[0])
    (design.records / names[1] / "summary.json").unlink()
    design.write(names[2], "{")


def _other_models(design):
    """Models of the other kinds. The record gets our checksum of them, which the tool compares with its own."""
    design.swap("libraries = [\"models\"]\n", "libraries = [\"models\"]\n" + MODELS)
    design.renew()
    texts, away, wrong = studies._models(tomllib.loads(MODELS), design.folder)
    checksum = hashlib.sha256("".join(sorted(texts.values())).encode()).hexdigest()
    assert not away and not wrong
    design.edit("filter-and-amplifier", lambda r: r.update(
        models={"U201": "LM358N", "D1": "TVS", "R1": "Quiet"}, models_sha256=checksum))


@_tool("kicad-physics")
@pytest.mark.parametrize("folder, change", [
    *[(folder, None) for folder in PHYSICS],
    ("passed", lambda d: _more(d.file)), ("passed", lambda d: _more(d.settings)), ("passed", _lose_some),
    ("passed", _lose_all), ("passed", lambda d: d.settings.unlink()),
    ("failed", lambda d: d.settings.rename(d.folder / "StickHub.loops.toml"))])
def test_the_answer_agrees_with_the_status_command_of_kicad_physics(folder, change, tmp_path):
    design = Design(folder, tmp_path)
    if folder == "passed-loops":                    # the self-test is always expected
        shutil.copytree(DATA / "failed" / design.records.name / "selftest", design.records / "selftest")
        design.renew()
    if change:
        change(design)
    _agree(design)


@_tool("kicad-spice")
@pytest.mark.parametrize("change", [
    None, _lose_some, _lose_all, _other_models, lambda d: _more(d.settings),
    lambda d: _more(d.folder / "light.kicad_sch"), lambda d: _more(d.folder / "models" / "dual_opamp.lib"),
    lambda d: d.swap("IS=1e-9", "IS=2e-9", d.folder / "models" / "models.toml"),
    lambda d: d.swap('[models."LM358N"]', '[models."LM358"]', d.folder / "models" / "models.toml")])
def test_the_answer_agrees_with_the_status_command_of_kicad_spice(change, tmp_path):
    design = Design("circuits", tmp_path)
    if change:
        change(design)
    _agree(design)


@_tool("kicad-spice")
@pytest.mark.parametrize("old, new, users", [
    ("[1, 2, 3, 4, 5, 6, 7, 8]\n", "[1, 2, 3, 4, 5, 6, 7, 8]\ndialect = 'ltspice'\n", {AMPLIFIER}),
    ("pins = [2, 1]\n", "", {DIODE}), ('kind = "subckt"', 'kind = "diode"', {AMPLIFIER, DIODE}),
    ('file = "dual_opamp.lib"', "", {AMPLIFIER}),
    ('name = "DUAL_OPAMP"', 'name = "OTHER"', {AMPLIFIER})])
def test_models_that_kicad_spice_refuses_are_a_finding(old, new, users, tmp_path):
    design = Design("circuits", tmp_path)
    design.swap(old, new, design.folder / "models" / "models.toml")
    assert _status(design)[0] == 2
    found = design.read()
    assert found["settings"].state == "unreadable"
    assert {name: s.stale for name, s in found.items() if s.stale} == {name: ["the SPICE models"] for name in users}


@needs_kicad
@_tool("kicad-physics")
def test_fresh_records_of_a_demo_board_are_up_to_date_and_as_its_tool_says(demo):
    folder = demo("pic_programmer")
    file = folder / "pic_programmer.kicad_pcb"
    file.with_suffix(".physics.toml").write_text(
        '[clearance]\nvolts = { VPP = 13, VCC = 500 }\n[[keepout]]\nname = "Corner"\nbox = [0, 0, 1, 1]\n'
        '[returns]\nmax_listed = 1000\n[[rail]]\nname = "VCC"\nfrom = "U3:3"\nto = "U4:5"\ncurrent_A = 0.2\n',
        encoding="utf-8")
    for check in ("selftest", "clearance", "keepout"):
        subprocess.run(["kicad-physics", check, file.name], cwd=folder, capture_output=True)
    board = pcb.read(file)
    found = {s.name: s for s in studies.read(SimpleNamespace(warnings=[]), board)}
    assert {name: (s.state, s.stale) for name, s in found.items()} == {
        "selftest": ("passed", []), "rails": ("missing", []), "returns": ("missing", []), "clearance": ("failed", []),
        "keepout": ("passed", [])}
    code, theirs = _status(SimpleNamespace(tool="kicad-physics", file=file, folder=folder))
    assert code == 1 and theirs == {name: (s.state == "passed", s.stale) for name, s in found.items()}
    nets = {p.net for fp in board.footprints for p in fp.pads}
    rows = _table(found["clearance"], "Places that are too close").rows
    assert rows and all(row.place and set(row.nets) <= nets for row in rows)


@needs_kicad
@_tool("kicad-spice")
@_tool("ngspice")
def test_a_fresh_record_of_a_demo_circuit_is_up_to_date_and_leads_to_its_sheet(demo):
    folder = demo("complex_hierarchy")
    file = folder / "complex_hierarchy.kicad_sch"
    file.with_suffix(".spice.toml").write_text(
        '[[circuit]]\nname = "Filter"\nrefs = ["R201", "R202", "R203", "C202", "C203"]\n'
        'sources = { "/ampli_ht_vertical/PIEZO_IN" = "DC 1 AC 1" }\n[[circuit.analysis]]\nname = "Bias"\ntype = "op"\n'
        'checks = [{ probe = "C203.1", measure = "v", min = 0.9, max = 1.1 }]\n', encoding="utf-8")
    subprocess.run(["kicad-spice", "run", file.name], cwd=folder, capture_output=True)
    sheets = schematic.read(file)
    study, = studies.read(SimpleNamespace(warnings=[]), None, sheets)
    row, = _table(study, "Bias: DC operating point").rows
    assert (study.state, study.stale, row.cells[:2], row.parts) == ("passed", [], ["C203.1", "voltage"], ["C203"])
    pin = next(p for s in sheets.sheets[row.place.sheet].symbols if s.ref == "C203" for p in s.pins if p.number == "1")
    assert (row.place.x, row.place.y) == (pin.x, pin.y)
    assert _status(SimpleNamespace(tool="kicad-spice", file=file, folder=folder)) == (0, {"Filter": (True, [])})
