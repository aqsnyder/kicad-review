"""The notes file: what it may hold, what is refused, and how it is joined with the design."""
import datetime
import hashlib
import tomllib
from pathlib import Path

import pytest

from kicad_review import model as m
from kicad_review import notes
from kicad_review.errors import ReviewError


def load(tmp_path, text, **more):
    file = tmp_path / "motor.review.toml"
    file.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return notes.load(file, **more)


def refusal(tmp_path, text):
    with pytest.raises(ReviewError) as e:
        load(tmp_path, text)
    assert "\n" not in str(e.value)
    return str(e.value)


NOTE = '[[note]]\ntitle = "Regulator pinout wrong"\nseverity = "high"\n'

FULL = '''format = 1

[board]
file = "motor.kicad_pcb"
sha256 = "ab12"

[check]
need = ["drc", "erc", "physics"]
capacitor_distance = 5.5

[[note]]
id = "N-7f3a2c"
title = "Swap H1 for a bare hole"
severity = "high"
status = "fixed"
text = "Two lines,\\nand a \\"quote\\" and \\\\ µ"
suggestion = "MountingHole_2.2mm_M2"
author = "someone"
date = 2026-12-31
parts = ["H1", "H2"]
pins = ["U1.3"]
nets = ["/CM5/BL_GPIO24"]
x = 118.55
y = 65.82
side = "front"
sheet = "/CM5/"

[[decision]]
findings = ["DRC-clearance-9b661cca", "check-hole-H1"]
decision = "accept"
reason = "Checked by hand"
by = "someone"
date = 2026-12-31

[[decision]]
decision = "fix"

[decision.findings]
study-rails-VDD-drop = "Supply rails: VDD drops 212 mV, limit 150 mV"
"check-sheet-a.kicad_sch" = "The sheet file a.kicad_sch is missing"

[versions]
seen = [
  "note N-7f3a2c 0a1b2c3d",
  "note N-7f3a2c -0013d4e5f60",
]
'''


# ---------------------------------------------------------------- the file
def test_a_full_file_is_read_with_everything_it_holds(tmp_path):
    n = load(tmp_path, FULL)
    assert (n.file, len(n.sha256)) == ("motor.review.toml", 64)
    assert n.board == {"file": "motor.kicad_pcb", "sha256": "ab12"}
    assert (n.need, n.capacitor_distance) == (["drc", "erc", "physics"], 5.5)
    assert n.seen == ["note N-7f3a2c 0a1b2c3d", "note N-7f3a2c -0013d4e5f60"]
    accepted, fix = tomllib.loads(FULL)["decision"]
    accepted["findings"] = {"DRC-clearance-9b661cca": "", "check-hole-H1": ""}
    assert n.notes == tomllib.loads(FULL)["note"] and n.decisions == [accepted, fix]
    assert [*fix["findings"]] == ["study-rails-VDD-drop", "check-sheet-a.kicad_sch"]
    assert n.notes[0]["date"] == datetime.date(2026, 12, 31)
    assert n.messages == []


def test_an_empty_file_and_a_file_with_only_comments_are_fine(tmp_path):
    for text in ("", "# nothing yet\n"):
        n = load(tmp_path, text)
        assert (n.notes, n.decisions, n.need, n.capacitor_distance) == ([], [], ["drc", "erc"], 8.0)
        assert (n.check, n.seen) == ({}, [])


def test_the_page_is_told_what_stands_in_the_file_and_not_what_holds_without_it(tmp_path):
    """Or the page would write into the file what nobody has said, and take it for a change."""
    assert load(tmp_path, "[check]\nneed = ['DRC ']\n").check == {"need": ["drc"]}
    assert load(tmp_path, "[check]\ncapacitor_distance = 8\n").check == {"capacitor_distance": 8}


def test_a_release_may_need_nothing(tmp_path):
    assert load(tmp_path, "[check]\nneed = []\n").need == []


def test_a_file_of_a_windows_editor_is_read(tmp_path):
    n = load(tmp_path, b"\xef\xbb\xbf" + NOTE.replace("\n", "\r\n").encode())
    assert n.notes[0]["title"] == "Regulator pinout wrong"


@pytest.mark.parametrize("word, meant", [
    ("high", "high"), ("High", "high"), ("HIGH", "high"), ("critical", "high"), ("Blocker", "high"), ("error", "high"),
    ("major", "high"), ("med", "medium"), ("MED", "medium"), ("Medium", "medium"), ("warning", "medium"),
    ("low", "low"), ("Low", "low"), ("info", "low"), ("minor", "low")])
def test_a_severity_may_be_written_in_the_usual_ways(tmp_path, word, meant):
    assert load(tmp_path, f'[[note]]\ntitle = "a"\nseverity = "{word}"\n').notes[0]["severity"] == meant


DECISION = '[[decision]]\nfindings = ["DRC-a-1"]\n'


@pytest.mark.parametrize("text, said", [
    (NOTE.replace('"high"', '"hihg"'),
     """note 1 ("Regulator pinout wrong"): severity 'hihg' is not known, use high, medium or low"""),
    (NOTE.replace('"high"', "3"), "severity 3 is not known"),
    ('[[note]]\ntitle = "a"\n', 'note 1 ("a") has no severity'),
    ('[[note]]\nseverity = "high"\n', "note 1 has no title"),
    ('[[note]]\ntitle = " "\nseverity = "high"\n', "has no title"),
    ('[[note]]\ntitle = "\\u200b"\nseverity = "high"\n', "has no title"),             # a sign without a width
    ("[[note]]\ntitle = 3\nseverity = 'high'\n", "title must be a text in quotes"),
    (NOTE + 'sevrity = "high"\n', "sevrity is not known (known: id, status, severity, title"),
    (NOTE + 'status = "done"\n', "status 'done' is not known, use open or fixed"),
    (NOTE + 'status = "Accepted"\n', "to accept a note, name its id in a [[decision]], as for any other finding"),
    (NOTE + 'parts = "U12"\n', 'parts must be a list of texts, as in ["U1", "U2"]'),
    (NOTE + "parts = [12]\n", "parts must be a list of texts"),
    (NOTE + 'x = "12mm"\ny = 1\n', "x must be a number"),
    (NOTE + "x = nan\ny = 1\n", "x must be a number"),
    (NOTE + "x = true\ny = 1\n", "x must be a number"), (NOTE + f"x = 1\ny = 1{'0' * 400}\n", "y must be a number"),
    (NOTE + "x = 12\n", "has only one of x and y"),
    (NOTE + 'side = "top"\n', "side 'top' is not known, use front or back"),
    (NOTE + "date = 12\n", "date must be a date, as in 2026-12-31"),
    ('[[notes]]\ntitle = "a"\n', "notes is not known (known: format, [board], [check], "
     "[[note]], [[decision]] and [versions])"),
    ('[note]\ntitle = "a"\nseverity = "high"\n', "each note must be written as a table of its own, [[note]]"),
    ("[[board]]\nfile = 'a'\n", "board must be written as one table, [board]"),
    ("[[versions]]\nseen = []\n", "versions must be written as one table, [versions]"),
    ("[versions]\nseen = [1]\n", "[versions]: seen must be a list of texts"),
    ("[versions]\nknown = []\n", "[versions]: known is not known (known: seen)"),
    ("format = 2\n", "format 2 is not known"), ('format = "1"\n', "format '1' is not known, this kicad-review reads"),
    ('[check]\nneed = ["drcs"]\n', "[check]: need 'drcs' is not known, use drc, erc, physics or spice"),
    ('[check]\nneed = "drc"\n', '[check]: need must be a list, as in ["drc", "erc"]'),
    ("[check]\ncapacitor_distance = 0\n", "capacitor_distance must be more than 0"),
    (DECISION + 'decision = "accept"\nby = "x"\n', "decision 1 accepts DRC-a-1 without a reason"),
    (DECISION + 'decision = "accept"\nreason = "x"\nby = ""\n', "decision 1 accepts DRC-a-1 without saying by whom"),
    (DECISION + 'decision = "accept"\nreason = "x"\nby = "\\u2060 \\u00ad"\n', "without saying by whom"),
    (DECISION + 'decision = "accept"\nreason = "\\u200b"\nby = "x"\n', "without a reason"),
    (DECISION, "decision 1 does not say whether to accept or to fix"),
    (DECISION + 'decision = "ignore"\n', "decision 'ignore' is not known, use accept or fix"),
    ('[[decision]]\ndecision = "fix"\n', "decision 1 names no findings"),
    ('[[decision]]\ndecision = "fix"\n[decision.findings]\nDRC-a-1 = 3\n', "findings must be a list of ids, or a table"),
    ((DECISION + 'decision = "fix"\n') * 2, "DRC-a-1 is decided more than once"),
    (NOTE + 'id = "A1"\n' + NOTE.replace("Reg", "Other reg") + 'id = "A1"\n',
     'two notes have the id A1: "Regulator pinout wrong" and "Other regulator'),
    (NOTE + 'id = "A\\u0001"\n' + NOTE + 'id = "A\\u0002"\n', "two notes have the id A\ufffd"),        # one in the page
    ("[[note]\n", "is not valid TOML"), ("x = " + "[" * 100_000, "is not valid TOML"),
    ("format = " + "9" * 5000, "is not valid TOML"),
    ('[[note]]\ntitle = "10 µF"\n'.encode("latin-1"), "is not saved as UTF-8"),
])
def test_a_mistake_is_refused_in_one_line_that_names_it(tmp_path, text, said):
    assert said in refusal(tmp_path, text)


def test_a_file_with_many_mistakes_names_the_first_ones(tmp_path):
    said = refusal(tmp_path, '[[note]]\ncolour = "red"\n' * 4)
    assert said.count("colour is not known") == 2 and said.endswith(" and 7 more")


def test_a_file_that_is_not_there_is_refused(tmp_path):
    with pytest.raises(ReviewError, match="is not there"):
        notes.load(tmp_path / "none.review.toml")


def test_a_note_without_an_id_gets_one_that_stays(tmp_path):
    first = load(tmp_path, NOTE).notes[0]["id"]
    n = load(tmp_path, NOTE.replace("Reg", "Another reg") + NOTE + NOTE)
    ids = [x["id"] for x in n.notes]
    assert first.startswith("N-") and len(first) == 8
    assert ids[1] == first and len(set(ids)) == 3


@pytest.mark.parametrize("text, then", [("", ""), ('text = "Pin 2 is the input."\n', "\n\nPin 2 is the input.")])
def test_a_title_is_cut_where_the_form_of_the_page_ends(tmp_path, text, then):
    """A title of 100,000 letters brings the page to a stop. The page writes the file anew, so all of the title goes into
    the text. Who has signed off the whole one has signed off this note."""
    whole = "W" * 200 + " pinout wrong"
    note = NOTE.replace("Regulator pinout wrong", whole) + f'id = "N-1"\n{text}{DECISION}decision = "fix"\n'
    n = load(tmp_path, note.replace('["DRC-a-1"]', f'{{"N-1" = "{whole}"}}'))
    assert n.notes[0]["title"] == n.decisions[0]["findings"]["N-1"] == "W" * 200
    assert n.notes[0]["text"] == whole + then
    assert n.messages == [f'the title of the note "{"W" * 40}..." has more than 200 letters: all of it now stands at the '
                          f"top of its text"]


# ---------------------------------------------------------------- files of 0.1.0
OLD = '''# Design review notes for motor
[[finding]]
title = "Hidden silkscreen refdes: BUS1"
severity = "med"
tag = "Silkscreen"
summary = "1 populated component(s) have Reference silkscreen hidden (BUS1), making bench inspection and rework harder."
action = "Unhide Reference silkscreen on populated components unless intentionally omitted for density."
refs = ["BUS1"]
x = 131.44
y = 138.43
side = "top"

[[finding]]
title = "PCB title-block revision blank (silkscreen says v1.4.0)"
severity = "low"
tag = "Documentation"
summary = "Board silkscreen text 'HUB\\nv1.4.0' shows revision 'v1.4.0', but the title block revision is empty."
action = "Set the board title-block revision (or ${REVISION} project text variable) to match the silkscreen."
x = 146.8
y = 119.5
side = "bottom"

[[finding]]
title = "Clearance violation (netclass 'Default' clearance 0.2000 mm; actual 0.1000 mm)"
severity = "high"
tag = "DRC (clearance)"
summary = "Track [GND] on F.Cu • Track [VCC] on F.Cu"
action = "Resolve in KiCad PCB editor and re-run DRC."
side = "xray"

[[finding]]
title = "Move the fuse"
severity = "med"
tag = "Thermal"
summary = "It sits beside the shunt."
action = "10 mm to the left"
refs = ["F1"]
nets = ["VCC"]
x = 10
y = 20
side = "bottom"

[[finding]]
title = "Is this value right?"
tag = "Review Note"
summary = "R7"
side = "xray"
'''


def test_notes_of_version_0_1_0_are_read(tmp_path):
    n = load(tmp_path, OLD)
    assert [{k: v for k, v in x.items() if k != "id"} for x in n.notes] == [
        {"title": "Move the fuse", "severity": "medium", "status": "open", "text": "Thermal: It sits beside the shunt.",
         "suggestion": "10 mm to the left", "parts": ["F1"], "nets": ["VCC"], "x": 10, "y": 20, "side": "back"},
        {"title": "Is this value right?", "severity": "medium", "status": "open", "text": "R7"}]


def test_what_0_1_0_had_copied_from_its_own_findings_is_left_out_and_named(tmp_path):
    message, = load(tmp_path, OLD).messages
    assert "0.1.0 had copied" in message and "BUS1" in message and "v1.4.0" in message and "Clearance" in message
    changed = OLD.replace('severity = "med"\ntag = "Silkscreen"', 'severity = "high"\ntag = "Silkscreen"')
    assert len(load(tmp_path, changed).notes) == 3, "somebody changed this one, so it is a note"


def test_a_mistake_in_an_old_entry_is_refused_as_well(tmp_path):
    said = refusal(tmp_path, '[[finding]]\ntitle = "a"\nrefs = "U12"\ncolour = "red"\n')
    assert 'finding 1 ("a"): parts must be a list of texts' in said and "colour is not known" in said


# ---------------------------------------------------------------- as findings
@pytest.fixture
def design():
    """R1 and U1 on the board and on a sheet /CM5/, C1 only on the sheet, two nets with the same short name, and one whose
    short name is the full name of another one."""
    def pad(n, x, net, layers=("F.Cu",)):
        return m.Pad(n, net, x=x, y=20, layers=layers)

    board = m.Board(Path("motor.kicad_pcb"), "ab12", layers=[m.Layer(x, x, "copper") for x in ("F.Cu", "B.Cu")],
                    outlines=[[(0, 0), (100, 0), (100, 80), (0, 80)]],
                    tracks=[m.Track(net, "F.Cu", .2, [(1, 1), (2, 2)]) for net in ("/A/SDA", "/CM5/GND")])
    board.footprints = [
        m.Footprint("R1", x=11, y=20, side="back", body=[(9, 19), (12, 19), (12, 21), (9, 21)],
                    pads=[pad("1", 10, "GND"), pad("2", 12, "/B/SDA")]),
        m.Footprint("U1", x=50, y=20, pads=[pad("3", 50, "/CM5/~{RST}{slash}EN", ("F.Cu", "B.Cu"))])]
    root = m.Sheet("motor", "/", "/r")
    cm5 = m.Sheet("CM5", "/CM5/", "/r/c", width=200, height=100, symbols=[
        m.Symbol("U1", x=30, y=40, pins=[m.Pin("3", x=33, y=44)]),
        m.Symbol("C1", x=60, y=70, pins=[m.Pin("1", x=60, y=66)])])
    parts = [m.Part("R1", footprint=0, pins=[("1", "", "GND", ""), ("2", "", "/B/SDA", "")]),
             m.Part("U1", footprint=1, symbols=[(1, 0)], pins=[("3", "EN", "/CM5/~{RST}{slash}EN", "input")]),
             m.Part("C1", symbols=[(1, 1)], pins=[("1", "", "GND", "")])]
    return board, m.Schematic(Path("motor.kicad_sch"), [root, cm5, m.Sheet("In/Out", "/In{slash}Out/", "/r/i")]), parts


def finding(design, **note):
    n = notes.Notes(notes=[{"id": "N-1", "title": "t", "severity": "high", "status": "open", **note}])
    f, = notes.findings(n, *design)
    return f, n.messages


def test_a_note_becomes_a_finding_that_keeps_all_its_fields(design):
    f, messages = finding(design, text="why", suggestion="what", parts=["R1"])
    assert (f.id, f.source, f.severity, f.title, f.text, f.advice) == ("N-1", "note", "high", "t", "why", "what")
    assert f.blocks and f.note["parts"] == ["R1"] and messages == []


def test_a_fixed_note_does_not_block(design):
    f, _ = finding(design, status="fixed")
    assert not f.blocks and f.status == "fixed" and f.decision == {}


def test_a_note_is_joined_with_its_parts_pins_and_nets(design):
    f, messages = finding(design, parts=["R1"], pins=["U1.3", "R1.1"], nets=["GND"])
    assert (f.parts, f.pins, f.nets, messages) == ([0, 1], [(1, "3"), (0, "1")], ["GND"], [])


@pytest.mark.parametrize("written, nets", [
    ("/A/SDA", ["/A/SDA"]), ("A/SDA", ["/A/SDA"]), ("SDA", ["/A/SDA", "/B/SDA"]), ("GND", ["GND"]),
    ("/CM5/GND", ["/CM5/GND"]),
    ("/CM5/~{RST}{slash}EN", ["/CM5/~{RST}{slash}EN"]), ("/CM5/~{RST}/EN", ["/CM5/~{RST}{slash}EN"]),
    ("~RST/EN", ["/CM5/~{RST}{slash}EN"]), ("CM5/~RST/EN", ["/CM5/~{RST}{slash}EN"])])
def test_a_net_is_found_by_its_full_and_by_its_short_name(design, written, nets):
    f, messages = finding(design, nets=[written])
    assert (f.nets, messages) == (nets, [])


def test_what_the_design_does_not_have_is_named(design):
    f, (message,) = finding(design, parts=["U99", "R1"], pins=["U1.8", "X1.1", "odd"], nets=["/NO"], sheet="/CM\n6/")
    assert message == ('the note "t" names the part U99, the pin U1.8, the pin X1.1, the pin odd (write U1.3 for pin 3 '
                       "of U1), the net /NO, the sheet /CM 6/: this design has nothing of that name")
    assert f.parts == [0] and f.places == []


def test_a_note_is_shown_at_its_own_place_first(design):
    f, _ = finding(design, x=3, y=4.5, side="back", parts=["R1"])
    assert f.places == [m.Place(3, 4.5, "B.Cu")]
    f, _ = finding(design, x=3, y=4.5)
    assert f.places == [m.Place(3, 4.5)]
    f, _ = finding(design, x=3, y=4.5, sheet="CM5", side="back")
    assert f.places == [m.Place(3, 4.5, sheet=1)]


def test_a_note_without_a_place_is_shown_at_its_pins_its_parts_or_its_sheet(design):
    assert finding(design, pins=["R1.2"], parts=["U1"])[0].places == [m.Place(12, 20, "F.Cu")]
    assert finding(design, pins=["U1.3"])[0].places == [m.Place(50, 20)], "a pin of both sides is on no layer"
    assert finding(design, parts=["R1", "C1"])[0].places == [m.Place(10.5, 20, "B.Cu"), m.Place(60, 70, sheet=1)]
    assert finding(design, parts=["U1"], sheet="/CM5/")[0].places == [m.Place(30, 40, sheet=1)]
    assert finding(design, pins=["U1.3"], sheet="/CM5/")[0].places == [m.Place(33, 44, sheet=1)]
    assert finding(design, sheet="/CM5")[0].places == [m.Place(100, 50, sheet=1)]
    assert finding(design, sheet="/", parts=["R1"])[0].places == [m.Place(148.5, 105, sheet=0)]
    assert finding(design, sheet="/In/Out/")[0].places == [m.Place(148.5, 105, sheet=2)]
    assert finding(design, nets=["GND"])[0].places == []


def test_a_place_far_off_the_board_or_the_sheet_is_a_mistake_and_said(design):
    assert finding(design, x=130, y=20)[1] == []
    assert "x = 4350 and y = 3105, is far off the board" in finding(design, x=4350, y=3105)[1][0]
    assert "is far off the sheet" in finding(design, x=10, y=400, sheet="/CM5/")[1][0]


def test_notes_of_another_board_are_refused(design):
    """"check-outline", for one, is the name of a finding on every board: accepted there, it would be accepted here."""
    for board, schematic in (design[:2], (None, design[1])):
        with pytest.raises(ReviewError) as e:
            notes.findings(notes.Notes("motor.review.toml", board={"file": "hw/pump.kicad_pcb"}), board, schematic, [])
        assert "motor.review.toml was written for pump.kicad_pcb, and this is motor.kicad_" in str(e.value)
    for file in ("motor.kicad_pcb", "Motor.kicad_pcb", "C:\\work\\motor.kicad_pcb", "motor.kicad_sch", ""):
        n = notes.Notes(board={"file": file})
        assert notes.findings(n, *design) == n.messages == []


@pytest.mark.parametrize("name", ["pump.review.toml", "pump.review (1).toml", "pump.review(2).toml", "pump.Review-1.toml"])
def test_the_name_of_the_file_says_for_which_board_it_is_if_nothing_else_does(design, name):
    """As in a file that somebody wrote by hand. A browser puts a number into the name if it has saved one before."""
    for board, schematic in (design[:2], (None, design[1])):
        with pytest.raises(ReviewError, match=r'was written for pump\.kicad_.*, and this is motor\.kicad_.*, '
                                              r'write file = "motor\.kicad_.*" into its table \[board\]'):
            notes.findings(notes.Notes(name), board, schematic, [])
    mine = name.lower().replace("pump", "motor")
    for n in (notes.Notes(mine), notes.Notes("mine.toml"), notes.Notes(name, board={"file": "motor.kicad_pcb"})):
        assert notes.findings(n, *design) == n.messages == []


def test_notes_of_an_older_state_are_named(design, tmp_path):
    design[0].path = tmp_path / "motor.kicad_pcb"
    design[0].path.write_bytes(b"(kicad_pcb\n)\n")
    note = {"id": "a", "title": "t", "severity": "low", "status": "open", "x": 1, "y": 1}
    same = hashlib.sha256(b"(kicad_pcb\r\n)\r\n").hexdigest()          # saved with the line ends of Windows
    old, nowhere = ["the board has changed since the notes were saved"], {k: note[k] for k in note if k not in "xy"}
    for was, its, said in (("0", note, old), ("0", nowhere, []), (same, note, [])):
        n = notes.Notes(board={"file": "motor.kicad_pcb", "sha256": was}, notes=[its])
        notes.findings(n, *design)
        notes.findings(n, *design)
        assert [text.partition(":")[0] for text in n.messages] == said


def test_notes_work_without_a_board_or_without_a_schematic(design):
    board, schematic, parts = design
    f, messages = finding((None, schematic, [m.Part("C1", symbols=[(1, 1)])]), parts=["C1"])
    assert f.places == [m.Place(60, 70, sheet=1)] and messages == []
    f, messages = finding((board, None, parts), parts=["R1"], sheet="/CM5/")
    assert f.places == [] and "the sheet /CM5/" in messages[0]
