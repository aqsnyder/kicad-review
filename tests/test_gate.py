"""`kicad-review check` says OK only when it knows. Exit code 0: checked, nothing blocks. 1: checked, something blocks.
2: something that is needed was not checked, with one line on stderr that says what.

These tests need no KiCad: they give the small project of data/tiny reports as KiCad writes them."""
import datetime
import errno
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import read_page
from kicad_review import cli, page, project, record, review

KICAD = ["--no-kicad"]
RAIL = '[[rail]]\nname = "VIN"\nfrom = ["J1:1"]\nto = ["R1:1"]\ncurrent_A = 1.0\n'


@pytest.fixture
def check(tiny, capsys):
    """check(*options, **what the reports hold) gives (exit code, stdout, stderr) for the small project."""
    def run(*options, drc=(), missing=(), differences=(), erc=(), command="check", reports=True):
        if reports:
            write(tiny, drc, missing, differences, erc)
            options = ("--drc", str(tiny / "drc.json"), "--erc", str(tiny / "erc.json"), *options)
        code = cli.main([command, str(tiny / "tiny.kicad_pro"), *KICAD, *map(str, options)])
        out, err = capsys.readouterr()
        return code, out, err
    return run


def write(folder, drc=(), missing=(), differences=(), erc=(), **more):
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    head = {"coordinate_units": "mm", "date": now, "kicad_version": "10.0.9",
            "included_severities": ["error", "exclusion", "warning"]}
    (folder / "drc.json").write_text(json.dumps({**head, "source": "tiny.kicad_pcb", "violations": list(drc),
                                                 "unconnected_items": list(missing),
                                                 "schematic_parity": list(differences), "ignored_checks": [], **more}),
                                     encoding="utf-8")
    (folder / "erc.json").write_text(json.dumps({**head, "source": "tiny.kicad_sch", "ignored_checks": [], "sheets": [
        {"path": "/", "uuid_path": "/" + root_id(folder), "violations": list(erc)}]}), encoding="utf-8")


def root_id(folder):
    return re.search(r'\(uuid "([^"]+)"\)', (folder / "tiny.kicad_sch").read_text(encoding="utf-8"))[1]


def uuid(folder, text, file="tiny.kicad_pcb"):
    """The id of the item whose first line holds the text."""
    whole = (folder / file).read_text(encoding="utf-8")
    return re.search(r'\(uuid "([^"]+)"\)', whole[whole.index(text):])[1]


def violation(kind, severity, text, *items, **more):
    return {"type": kind, "severity": severity, "description": text, **more,
            "items": [{"uuid": u, "description": d, "pos": {"x": 112.0, "y": 104.0}} for u, d in items]}


def refused(result, *words):
    code, _, err = result
    lines = err.strip().splitlines()
    assert code == 2 and len(lines) == 1, (code, lines)
    assert lines[0].startswith("kicad-review: "), lines[0]
    for word in words:
        assert word in lines[0], lines[0]


# ---------------------------------------------------------------- what is right passes, what is wrong does not
def test_a_design_with_nothing_wrong_passes_and_is_written_down(check, tiny):
    code, out, err = check()
    assert (code, err) == (0, ""), out
    record = json.loads((tiny / "tiny.review" / "summary.json").read_text(encoding="utf-8"))
    assert record["result"] == "pass" and (tiny / "tiny.review" / "report.md").is_file()


@pytest.mark.parametrize("kind", ["drc", "erc"])
def test_an_error_blocks_and_a_warning_does_not(check, tiny, kind):
    item = {"drc": (uuid(tiny, '"Tiny:R_0603"'), "Footprint R1"),
            "erc": (uuid(tiny, 'lib_id "Tiny:Conn"', "tiny.kicad_sch"), "Symbol J1")}[kind]
    assert check(**{kind: [violation("something_new", "warning", "Something new", item)]})[0] == 0
    code, out, _ = check(**{kind: [violation("something_new", "error", "Something new", item)]})
    assert code == 1 and "Something new" in out


@pytest.mark.parametrize("severity", ["error", "warning"])
def test_a_missing_connection_blocks_whatever_the_project_calls_it(check, tiny, severity):
    pads = [(uuid(tiny, '(pad "1" smd roundrect'), "Pad 1 [/VIN] of R1 on F.Cu"),
            (uuid(tiny, '(pad "1" thru_hole'), "PTH pad 1 [/VIN] of J1")]
    code, out, _ = check(missing=[violation("unconnected_items", severity, "Missing connection between items", *pads)])
    assert code == 1 and "VIN" in out


@pytest.mark.parametrize("kind, text", [("missing_footprint", "Missing footprint R9 (10k)"),
                                        ("net_conflict", "Pad net (GND) doesn't match net given by schematic (/VIN)")])
def test_a_board_that_is_not_the_schematic_blocks(check, tiny, kind, text):
    items = [(uuid(tiny, '(pad "1" smd roundrect'), "Pad 1 [GND] of R1 on F.Cu")] if kind == "net_conflict" else []
    assert check(differences=[violation(kind, "warning", text, *items)])[0] == 1


def test_what_was_excluded_in_kicad_does_not_block(check, tiny):
    item = (uuid(tiny, '"Tiny:R_0603"'), "Footprint R1")
    code, out, _ = check(drc=[violation("clearance", "error", "Clearance violation", item, excluded=True,
                                        comment="agreed with the board house")])
    assert code == 0 and "agreed with the board house" in out


# ---------------------------------------------------------------- what was not checked is no OK
def test_without_kicad_and_without_reports_there_is_no_answer(check):
    refused(check(reports=False), "there is no KiCad to run it")


@pytest.mark.parametrize("given, left", [("--drc", "Electrical rules"), ("--erc", "Design rules")])
def test_one_report_is_not_enough(check, tiny, given, left):
    write(tiny)
    refused(check(given, tiny / f"{given[2:]}.json", reports=False), left)


def test_no_board(check, tiny):
    (tiny / "tiny.kicad_pcb").unlink()
    write(tiny)
    refused(check("--erc", tiny / "erc.json", reports=False),
            'there is no board. If that is right, write need = ["erc"] below [check] in tiny.review.toml')


def test_no_schematic(check, tiny, capsys):
    write(tiny)
    (tiny / "tiny.kicad_sch").unlink()
    given = "--drc", tiny / "drc.json"
    refused(check(*given, reports=False), "there is no schematic", "--need drc")
    assert check(*given, "--need", "drc", reports=False)[0] == 0 and status(tiny, capsys)[0] == 1
    (tiny / "tiny.review.toml").write_text('[check]\nneed = ["drc"]\n', encoding="utf-8")
    assert check(*given, reports=False)[0] == 0 and status(tiny, capsys)[0] == 0


@pytest.mark.parametrize("damage", [lambda t: t[:len(t) // 2], lambda t: "", lambda t: "hello",
                                    lambda t: t.replace("kicad_pcb", "kicad_sch", 1)])
def test_a_board_that_cannot_be_read(check, tiny, damage):
    board = tiny / "tiny.kicad_pcb"
    whole = board.read_text(encoding="utf-8")
    write(tiny)
    board.write_text(damage(whole), encoding="utf-8")
    refused(check("--drc", tiny / "drc.json", "--erc", tiny / "erc.json", reports=False), "tiny.kicad_pcb")


def test_a_missing_sheet(check, tiny):
    (tiny / "light.kicad_sch").unlink()
    refused(check(), "light.kicad_sch")
    assert check("--need", "nothing")[0] == 1           # if nothing is needed it is only a finding


@pytest.mark.parametrize("name, text, words", [
    ("nosuch.json", None, "nosuch.json"), ("drc.rpt", "** Drc report for tiny.kicad_pcb **\n", "--format json"),
    ("bad.json", "{", "bad.json"),
    ("other.json", '{"a": 1}', "other.json"), ("list.json", "[]", "list.json")])
def test_a_report_that_is_none(check, tiny, name, text, words):
    if text is not None:
        (tiny / name).write_text(text, encoding="utf-8")
    write(tiny)
    refused(check("--drc", tiny / name, "--erc", tiny / "erc.json", reports=False), words)


def test_the_two_reports_the_wrong_way_round(check, tiny):
    write(tiny)
    refused(check("--drc", tiny / "erc.json", "--erc", tiny / "drc.json", reports=False), "--erc")


def test_the_report_of_another_board(check, tiny):
    write(tiny, source="motor.kicad_pcb")
    refused(check("--drc", tiny / "drc.json", "--erc", tiny / "erc.json", reports=False), "motor.kicad_pcb")


def test_a_report_that_is_older_than_the_board(check, tiny):
    write(tiny, date="2026-12-01T12:00:00+0000")
    refused(check("--drc", tiny / "drc.json", "--erc", tiny / "erc.json", reports=False), "changed after")


@pytest.mark.parametrize("name", ["light.kicad_sch", "tiny.kicad_dru"])
def test_a_report_that_is_older_than_a_sheet_or_the_rules(check, tiny, name):
    """KiCad has compared the board with the sheets: the report says so by a difference."""
    write(tiny, differences=[violation("footprint_filters_mismatch", "warning", "x")])
    (tiny / name).touch()
    os.utime(tiny / name, (time.time() + 100,) * 2)
    refused(check("--drc", tiny / "drc.json", "--need", "drc", reports=False), f"{name} was changed after that")


@pytest.fixture(params=["XXX-9", "XXX8"], ids=["east", "west"])
def far_away(request, monkeypatch):
    """This computer is in another time zone than KiCad's container: 9 hours ahead of it, or 8 hours behind."""
    if not hasattr(time, "tzset"):
        pytest.skip("on Windows a program cannot change its time zone")
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def made(folder, hours, zone="", clock=datetime.timezone.utc):
    """A DRC report that was made some hours ago, by the clock of the container or, if that is None, by the one here.
    KiCad 9 writes its time zone, and KiCad 10 does not."""
    then = time.time() - hours * 3600
    write(folder, date=f"{datetime.datetime.fromtimestamp(then, clock):%Y-%m-%dT%H:%M:%S}{zone}")
    os.utime(folder / "drc.json", (then, then))
    return "--drc", folder / "drc.json", "--erc", folder / "erc.json"


def saved(folder, hours):
    """The board was last changed some hours ago, and the rest of the design the day before."""
    for f in folder.iterdir():
        then = time.time() - 3600 * (hours if f.suffix == ".kicad_pcb" else 24)
        os.utime(f, (then, then))


@pytest.mark.parametrize("clock", [datetime.timezone.utc, None], ids=["there", "here"])
def test_a_new_report_fits_wherever_it_was_made(check, tiny, far_away, clock):
    saved(tiny, .3)
    assert check(*made(tiny, 0, clock=clock), reports=False)[0] == 0


def test_a_copy_of_a_report_that_names_its_time_zone_fits(check, tiny):
    """KiCad 9 writes it, so nothing has to be guessed."""
    saved(tiny, .3)
    given = made(tiny, .1, "-0800", datetime.timezone(datetime.timedelta(hours=-8)))
    for when in time.time(), time.time() - 8 * 3600:        # a copy, and one out of a ZIP file, which knows no time zones
        os.utime(tiny / "drc.json", (when, when))
        assert check(*given, reports=False)[0] == 0


@pytest.mark.parametrize("far_away", ["XXX-9"], indirect=True)
def test_a_new_report_on_a_disk_that_keeps_whole_seconds_fits(check, tiny, far_away):
    saved(tiny, .3)
    given, then = made(tiny, 0, clock=None), int(time.time()) - 2
    os.utime(tiny / "drc.json", (then, then))
    assert check(*given, reports=False)[0] == 0


@pytest.mark.parametrize("zone, clock", [("", datetime.timezone.utc), ("+0000", datetime.timezone.utc), ("", None)])
def test_an_old_report_does_not_look_new_wherever_it_was_made(check, tiny, far_away, zone, clock):
    saved(tiny, 1)
    given, file = made(tiny, 8.5, zone, clock), tiny / "drc.json"
    was, now = (f"{datetime.datetime.fromtimestamp(time.time() - 3600 * x):%Y-%m-%d %H:}" for x in (8.5, 1))
    refused(check(*given, reports=False), f"it is from {was}", f"tiny.kicad_pcb was changed after that, {now}")
    as_here = datetime.datetime.fromisoformat(json.loads(file.read_text(encoding="utf-8"))["date"]).timestamp()
    for when in time.time(), as_here:           # a copy, and one out of a ZIP file, which knows no time zones either
        os.utime(file, (when, when))
        refused(check(*given, reports=False), "tiny.kicad_pcb was changed after that")


@pytest.mark.parametrize("copied", [0, 13.5])
def test_a_report_from_a_clock_that_is_hours_ahead(check, tiny, copied):
    """A colleague made it before the board was changed here, and its file is a copy. Nobody can tell its real time."""
    saved(tiny, copied + .5)
    given = made(tiny, copied + 1 - 14, clock=None)
    then = time.time() - copied * 3600
    os.utime(tiny / "drc.json", (then, then))
    refused(check(*given, reports=False), "which is later than its file: was it made in another time zone?")


def test_a_report_is_not_newer_than_its_file(check, tiny):
    """A network drive has a clock of its own, here one that is a minute behind. The board was saved after the report."""
    given, then = made(tiny, 0, clock=None), time.time() - 60
    saved(tiny, 40 / 3600)
    os.utime(tiny / "drc.json", (then, then))
    refused(check(*given, reports=False), "tiny.kicad_pcb was changed after that")


def test_the_record_says_which_reports_the_answer_rests_on(check, tiny):
    assert check()[0] == 0
    data = json.loads((tiny / "tiny.review" / "summary.json").read_text(encoding="utf-8"))
    for kind, found in zip(("drc", "erc"), data["reports"], strict=True):
        file = tiny / f"{kind}.json"
        made = json.loads(file.read_text(encoding="utf-8"))["date"]
        assert found == {"kind": kind, "file": file.name, "sha256": project.sha256(file), "date": made, "kicad": "10.0.9"}
        assert f"| Given {kind.upper()} report | `{kind}.json` of KiCad 10.0.9, {made[:10]} {made[11:16]} local time |" in \
            (tiny / "tiny.review" / "report.md").read_text(encoding="utf-8")


def test_what_a_given_report_does_not_say_is_said(check, tiny):
    whose = "Nothing in the given report shows that it is of this very board, only the file name fits"
    tracks = "it does not say whether KiCad was asked for all errors of each track (--all-track-errors)"

    def says(*items):
        out = check(drc=[violation("something_new", "warning", "Something new", x) for x in items])[1]
        return whose in out, tracks in out
    assert says() == (True, False) and "for which variant" not in check()[1]
    assert says(("another-id", "Footprint R1")) == (True, True)
    assert says((uuid(tiny, '"Tiny:R_0603"'), "Footprint R1")) == (False, True)
    compared, skipped = "does not say whether KiCad compared them", "KiCad says nothing if a mistake in tiny.kicad_dru"
    (tiny / "tiny.kicad_dru").write_text("(version 1)\n(rule a)\n", encoding="utf-8")
    assert all(text in check()[1] for text in (compared, skipped))
    assert compared not in check(differences=[violation("footprint_filters_mismatch", "warning", "x")])[1]
    edit(tiny / "light.kicad_sch", '(reference "R1")', '(reference "R1") (variant (name "Cheap") (dnp yes))')
    for which in ((), ("--variant", "Cheap")):
        assert check(*which)[1].count("it does not say for which variant KiCad was run") == 2


def test_a_report_without_warnings_is_not_the_whole_answer(check, tiny):
    write(tiny, included_severities=["error"])
    refused(check("--drc", tiny / "drc.json", "--erc", tiny / "erc.json", reports=False), "warnings")


def test_an_answer_that_cannot_be_written_down_is_told_all_the_same(check, monkeypatch):
    """As in the folder of KiCad's demo projects, where nobody but root may write."""
    def refuse(_):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(record, "write_files", refuse)
    code, out, err = check()
    assert code == 2 and "Nothing that was checked stands in the way" in out and "Written down" not in out
    assert "--no-record" in err and len(err.splitlines()) == 1


def test_two_projects_in_one_folder(tiny, capsys):
    shutil.copy(tiny / "tiny.kicad_pcb", tiny / "b.kicad_pcb")
    code = cli.main(["check", str(tiny), *KICAD])
    refused((code, *capsys.readouterr()), "2 boards or projects")


def test_what_is_needed_can_be_said(check, tiny):
    refused(check("--need", "drc,erc,physics"), "kicad-physics")
    (tiny / "tiny.review.toml").write_text('[check]\nneed = ["drc", "erc", "spice"]\n', encoding="utf-8")
    refused(check(), "kicad-spice")
    assert check("--need", "drc,erc")[0] == 0           # the command line wins
    assert check("--need", "nothing", reports=False)[0] == 0


def test_rules_that_are_switched_off_are_named(check, tiny):
    write(tiny, ignored_checks=[{"key": "silk_overlap", "description": "Silkscreen overlap"},
                                {"key": "missing_courtyard", "description": "Footprint has no courtyard defined"}])
    code, out, _ = check("--drc", tiny / "drc.json", "--erc", tiny / "erc.json", reports=False)
    assert code == 0 and "This project has 1 rule switched off: Silkscreen overlap. " \
        "KiCad has 1 rule switched off in every new project: Footprint has no courtyard defined" in out


def test_pins_that_the_project_lets_be_joined_are_named(check, tiny):
    settings = json.loads((tiny / "tiny.kicad_pro").read_text(encoding="utf-8"))
    settings["erc"] = {**settings.get("erc", {}), "pin_map": [[0] * 12] * 12}
    (tiny / "tiny.kicad_pro").write_text(json.dumps(settings), encoding="utf-8")
    code, out, _ = check()
    line, = [x for x in out.splitlines() if "ERC): switched off" in x]
    assert code == 0 and "| The Pin Conflicts Map of this project lets pins be joined that are a conflict in every new " \
        "project: output with output, output with power output, tri-state with power output, power output with " \
        "power output and 32 more |" in line


@pytest.mark.parametrize("rule", ["unconnected_items", "missing_footprint", "net_conflict", "shorting_items",
                                  "tracks_crossing", "clearance"])
def test_a_design_does_not_pass_by_switching_off_what_matters(check, tiny, rule):
    write(tiny, ignored_checks=[{"key": rule, "description": "Its name in KiCad"}])
    given = "--drc", tiny / "drc.json", "--erc", tiny / "erc.json"
    code, out, _ = check(*given, reports=False)
    assert code == 1 and f"DRC-off-{rule}" in out and "KiCad does not look for" in out
    (tiny / "tiny.review.toml").write_text(f'[[decision]]\nfindings = ["DRC-off-{rule}"]\ndecision = "accept"\n'
                                           'reason = "Seen in the board editor"\nby = "Ada"\n', encoding="utf-8")
    assert check(*given, reports=False)[0] == 0


def test_without_the_project_file_kicad_has_checked_with_other_rules(check, tiny):
    (tiny / "tiny.kicad_pro").rename(tiny / "old.txt")
    write(tiny)
    code = cli.main(["check", str(tiny / "tiny.kicad_pcb"), *KICAD, "--drc", str(tiny / "drc.json"),
                     "--erc", str(tiny / "erc.json"), "--json"])
    assert code == 1


def test_custom_rules_that_switch_something_off_are_named(check, tiny):
    (tiny / "tiny.kicad_dru").write_text('''(version 1)
# (rule "not this" (severity ignore))
(rule "soft" (severity warning) (constraint clearance (min 1mm)))
(rule "close (is fine)" (condition "A.Type == 'Pad'") (constraint silk_clearance)
  (severity ignore))
(rule plain (severity  ignore) (constraint hole_size))
(rule accepted (severity exclusion) (constraint hole_size))
''', encoding="utf-8")
    code, out, _ = check()
    assert code == 0
    assert "These custom rules let everything pass that they are about: close (is fine), plain, accepted" in out
    (tiny / "tiny.kicad_dru").write_text('(version 1) (rule quiet (constraint clearance (min 0mm)))', encoding="utf-8")
    code, out, _ = check()
    assert code == 1 and 'KiCad lets short circuits pass: the custom rule "quiet" allows them' in out


def test_a_mistake_of_the_tool_is_no_answer(check, monkeypatch):
    def make(*_, **__):
        raise ValueError("\x1b[2J")

    monkeypatch.setattr(cli.review, "make", make)
    code, _, err = check()
    assert code == 2 and "ValueError: \ufffd[2J" in err and "mistake in kicad-review" in err


# ---------------------------------------------------------------- notes and sign-off
@pytest.mark.parametrize("severity, code", [("high", 1), ("High", 1), ("critical", 1), ("error", 1), ("medium", 0),
                                            ("low", 0)])
@pytest.mark.parametrize("table", ["note", "finding"])
def test_an_open_note_of_severity_high_blocks(check, tiny, table, severity, code):
    (tiny / "tiny.review.toml").write_text(f'[[{table}]]\ntitle = "Look at J1"\nseverity = "{severity}"\n', encoding="utf-8")
    got, out, _ = check()
    assert got == code and "Look at J1" in out


@pytest.mark.parametrize("text", ['severity = "hihg"', "severity = 3", 'refs = "R12"', 'status = "accepted"',
                                  'colour = "red"', "x ="])
def test_a_notes_file_with_a_mistake_stops_the_check(check, tiny, text):
    (tiny / "tiny.review.toml").write_text(f'[[note]]\ntitle = "x"\n{text}\n', encoding="utf-8")
    refused(check(), "tiny.review.toml")


def test_a_notes_file_that_is_not_there(check):
    refused(check("--notes", "nosuch.toml"), "nosuch.toml")


def test_a_finding_that_was_signed_off_does_not_block_until_it_is_another(check, tiny):
    r1, d1 = (uuid(tiny, '"Tiny:R_0603"'), "Footprint R1"), (uuid(tiny, '"Tiny:LED_0603"'), "Footprint D1")
    wrong = {"drc": [violation("courtyards_overlap", "error", "Courtyards overlap", r1)]}
    code, out, _ = check("--json", **wrong)
    assert code == 1
    name, = [f["id"] for f in json.loads(out)["findings"] if f["rule"] == "courtyards_overlap"]
    decision = '[[decision]]\nfindings = ["%s"]\ndecision = "%s"\nreason = "R1 is flat"\nby = "Ada"\n'
    (tiny / "tiny.review.toml").write_text(decision % (name, "accept"), encoding="utf-8")
    code, out, _ = check(**wrong)
    assert code == 0 and "R1 is flat" in out and "Ada" in out
    (tiny / "tiny.review.toml").write_text(decision % (name, "fix"), encoding="utf-8")
    assert check(**wrong)[0] == 1
    (tiny / "tiny.review.toml").write_text(decision % (name, "accept"), encoding="utf-8")
    code, out, _ = check(drc=[violation("courtyards_overlap", "error", "Courtyards overlap", d1)])
    assert code == 1 and name in out                    # and the decision that fits nothing any more is told


def test_a_finding_of_KiCad_is_not_gone_because_KiCad_was_not_asked(check, tiny):
    (tiny / "tiny.review.toml").write_text('[[decision]]\nfindings = ["DRC-x-1"]\ndecision = "accept"\nreason = "fine"\n'
                                           'by = "Ada"\n', encoding="utf-8")
    assert "DRC-x-1: accepted in the notes, but not among the findings now" in check()[1]
    assert "not among the findings" not in check("--need", "nothing", reports=False)[1]


def test_a_note_with_the_id_of_a_finding_is_refused(check, tiny):
    """The page cannot tell the two apart: it shows the note in the place of the finding."""
    (tiny / "tiny.review.toml").write_text('[[note]]\nid = "DRC-off-clearance"\ntitle = "Why off?"\nseverity = "high"\n',
                                           encoding="utf-8")
    write(tiny, ignored_checks=[{"key": "clearance", "description": "Clearance violation"}])
    refused(check("--drc", tiny / "drc.json", "--erc", tiny / "erc.json", reports=False),
            "the id of a finding (DRC-off-clearance)")


def test_a_decision_without_a_name_or_a_reason_is_none(check, tiny):
    for left_out in ("reason", "by"):
        lines = {"findings": '["DRC-x-1"]', "decision": '"accept"', "reason": '"fine"', "by": '"Ada"', left_out: '""'}
        (tiny / "tiny.review.toml").write_text("[[decision]]\n" + "".join(f"{k} = {v}\n" for k, v in lines.items()),
                                               encoding="utf-8")
        refused(check(), left_out)


# ---------------------------------------------------------------- studies
def study(folder, tool, name, **record):
    f = folder / f"tiny.{tool}" / name / "summary.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps(record), encoding="utf-8")


def test_a_study_that_failed_blocks(check, tiny):
    (tiny / "tiny.physics.toml").write_text(RAIL, encoding="utf-8")
    study(tiny, "physics", "rails", schema=1, check="rails", status="fail", board={"sha256": "x"}, rails=[])
    assert check()[0] == 1


def test_a_study_that_was_never_run_blocks(check, tiny):
    (tiny / "tiny.physics.toml").write_text(RAIL, encoding="utf-8")
    code, out, _ = check()
    assert code == 1 and "never run" in out


def test_a_study_that_is_out_of_date_is_not_told_as_done(check, tiny):
    (tiny / "tiny.physics.toml").write_text(RAIL, encoding="utf-8")
    study(tiny, "physics", "rails", status="ok", rails=[{"name": "VIN", "status": "ok", "drop_mV": 1, "max_drop_mV": 5}],
          board={"sha256": "x"}, sidecar={"sha256": project.sha256(tiny / "tiny.physics.toml")})
    code, out, _ = check()
    assert code == 1 and "| Supply rails (kicad-physics) | stale | passed, but the board changed since |" in out


def test_the_studies_of_one_tool_do_not_stand_for_the_other(check, tiny):
    (tiny / "tiny.physics.toml").write_text(RAIL, encoding="utf-8")
    refused(check("--need", "drc,erc,spice"), "Studies of kicad-spice: none is set up")


def test_the_self_test_alone_is_no_study_of_the_design(check, tiny):
    settings = tiny / "tiny.physics.toml"
    settings.write_text(RAIL.replace("rail", "rials"), encoding="utf-8")
    study(tiny, "physics", "selftest", schema=1, check="selftest", status="ok", selftest={"nets_checked": 3},
          board={"sha256": project.sha256(tiny / "tiny.kicad_pcb")}, sidecar={"sha256": project.sha256(settings)})
    code, out, _ = check()
    assert code == 0 and "tiny.physics.toml has the table [[rials]]" in out
    refused(check("--need", "drc,erc,physics"), "Studies of kicad-physics: none is set up beside the self-test")


def test_a_study_that_cannot_be_read_blocks(check, tiny):
    f = tiny / "tiny.physics" / "rails" / "summary.json"
    f.parent.mkdir(parents=True)
    f.write_text("{", encoding="utf-8")
    assert check()[0] == 1


# ---------------------------------------------------------------- the record and status
def status(folder, capsys, *options):
    code = cli.main(["status", str(folder / "tiny.kicad_pcb"), *options])
    return (code, *capsys.readouterr())


def test_status_before_and_after(check, tiny, capsys):
    assert status(tiny, capsys)[0] == 1                 # there is no record
    check()
    assert status(tiny, capsys)[0] == 0
    board = tiny / "tiny.kicad_pcb"
    board.write_text(board.read_text(encoding="utf-8").replace('"Tiny A"', '"Tiny B"'), encoding="utf-8")
    code, out, _ = status(tiny, capsys)
    assert code == 1 and "tiny.kicad_pcb" in out


def words(text):
    """The words of the command that stands in a text, as the shell takes it apart."""
    command = re.search("`(kicad-review .+?)`", text)[1]
    return shlex.split(command)[1:] if os.name != "nt" else [w.strip('"') for w in shlex.split(command, posix=False)][1:]


def test_a_command_can_be_typed_again_in_windows(monkeypatch):
    """There a command ends at an & that stands outside quotation marks."""
    monkeypatch.setattr(cli.os, "name", "nt")
    for board, typed in (r"D:\R&D\board", r'"D:\R&D\board"'), (r"D:\a b", r'"D:\a b"'), (r"D:\a_b-1", r"D:\a_b-1"):
        assert cli._command("check", SimpleNamespace(board=board, variant=""), ("variant",)) == f"kicad-review check {typed}"


def test_half_a_letter_in_a_report_is_no_reason_to_stop(check, tiny):
    code, out, err = check(drc=[violation("odd\ud800", "error", "Odd", (uuid(tiny, '"Tiny:R_0603"'), "Footprint R1"))])
    assert code == 1 and "1 finding blocks" in out and not err


def test_a_note_brings_no_picture_and_no_link_into_the_report(check, tiny):
    (tiny / "tiny.review.toml").write_text('[[note]]\ntitle = "![x] Read [the report][x]"\nseverity = "high"\n'
                                           'text = "[x]: https://example.com/x.png"\n', encoding="utf-8")
    check()
    assert "[x]\\: https" in (text := (tiny / "tiny.review" / "report.md").read_text(encoding="utf-8")) and "]: " not in text


def test_the_answer_comes_again_at_the_end_with_the_next_step(check, tiny, monkeypatch, capsys):
    """The beginning of a long text has scrolled out of sight."""
    monkeypatch.chdir(tiny)
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    wrong = violation("something_new", "error", "Something new", (uuid(tiny, '"Tiny:R_0603"'), "Footprint R1"))
    code, out, _ = check(drc=[wrong])
    *_, answer, see, written = out.splitlines()
    assert (code, answer) == (1, "**✗ 1 finding blocks a release.**") and "sha256" not in out.lower()
    assert written == f"Written down in `{Path('tiny.review', 'report.md')}`"
    assert cli.main(words(see)) == 0 and opened == [(tiny / "tiny_review.html").resolve().as_uri()]
    assert "1 blocking a release" in capsys.readouterr().out
    assert "Written down" not in check("--no-record")[1]


def test_status_names_a_command_and_a_file_as_they_can_be_typed_here(tiny, monkeypatch, capsys):
    tiny.rename(tiny.with_name("my board"))
    monkeypatch.chdir(tiny.parent)
    cli.main(["status", "my board", "--out", "answers"])
    again = words(capsys.readouterr().out)
    assert again == ["check", "my board", "--out", "answers"]
    cli.main([*again, *KICAD])
    cli.main(["status", "my board", "--out", "answers"])
    report = re.search("Read more in `(.+)`", capsys.readouterr().out)[1]
    assert Path(report).is_file() and report == str(Path("answers", "report.md"))


def test_a_design_variant_has_an_answer_of_its_own(check, tiny, capsys):
    sheet = tiny / "light.kicad_sch"
    edit(sheet, '(reference "R1") (unit 1)', '(reference "R1") (unit 1) (variant (name "Cheap") (dnp yes))')
    assert check("--variant", "Cheap")[0] == 0
    assert [p.name for p in tiny.glob("*.review")] == ["tiny_Cheap.review"]
    assert status(tiny, capsys)[0] == 1 and status(tiny, capsys, "--variant", "Cheap")[0] == 0


@pytest.mark.parametrize("name", ["light.kicad_sch", "tiny.kicad_pro", "tiny.review.toml", "tiny.kicad_dru"])
def test_status_sees_a_change_of_every_file_that_counts(check, tiny, capsys, name):
    check()
    f = tiny / name
    text = f.read_text(encoding="utf-8") if f.exists() else ""
    text = text.replace('"min_clearance": 0.2', '"min_clearance": 0.1') + ("" if name.endswith("_pro") else "\n# x\n")
    f.write_text(text, encoding="utf-8")
    assert status(tiny, capsys)[0] == 1


def test_the_record_has_the_checksum_of_every_file_of_the_answer(check, tiny, tmp_path):
    """Also of notes from elsewhere, of reports that were given, and of the settings and the records of the studies."""
    notes = tmp_path / "notes.toml"
    for file, text in ((notes, "# x\n"), (tiny / "tiny.kicad_dru", "(version 1)\n"), (tiny / "tiny.physics.toml", RAIL),
                       (tiny / "tiny.spice.toml", '[[circuit]]\nname = "x"\n')):
        file.write_text(text, encoding="utf-8")
    study(tiny, "physics", "rails", status="ok", rails=[{"name": "VIN"}])
    study(tiny, "spice", "x", status="ok", analyses=[{"name": "y"}])
    check("--notes", notes, "--out", tmp_path / "record")
    text = (tmp_path / "record" / "summary.json").read_text(encoding="utf-8")
    files = [notes, *(f for f in tiny.rglob("*") if f.is_file())]
    assert len(files) == 12 and [f.name for f in files if project.sha256(f) not in text] == []


def test_a_design_that_was_refused_leaves_no_passing_record(check, tiny, capsys):
    check()
    check("--need", "drc,erc,physics")
    assert status(tiny, capsys)[0] != 0


def test_another_notes_file_does_not_stand_for_that_of_the_project(check, tiny, capsys):
    """What somebody has noted there, and what it says must be checked, would not count."""
    (tiny / "tiny.review.toml").write_text('[[note]]\ntitle = "x"\nseverity = "high"\n', encoding="utf-8")
    (tiny / "other.toml").write_text('[check]\nneed = ["drc"]\n', encoding="utf-8")
    code, out, _ = check("--notes", tiny / "other.toml")
    assert code == 0 and "tiny.review.toml is not read: the notes of this board are in other.toml" in out
    code, out, _ = status(tiny, capsys)
    assert code == 1 and "STALE: tiny.review.toml is new" in out
    (tiny / "tiny.review.toml").unlink()
    assert status(tiny, capsys)[0] == 0


def test_nothing_is_written_when_asked(check, tiny):
    before = sorted(p.name for p in tiny.iterdir())
    write(tiny)
    check("--no-record")
    assert sorted(p.name for p in tiny.iterdir()) == sorted({*before, "drc.json", "erc.json"})


def test_the_record_can_go_elsewhere_and_names_no_folder(check, tiny, tmp_path, capsys):
    check("--out", tmp_path / "records" / "a")
    text = "".join((tmp_path / "records" / "a" / n).read_text(encoding="utf-8") for n in ("summary.json", "report.md"))
    assert str(tmp_path) not in text and str(Path.home()) + os.sep not in text
    assert not (tiny / "tiny.review").exists()
    assert status(tiny, capsys, "--out", str(tmp_path / "records" / "a"))[0] == 0


# ---------------------------------------------------------------- the command line
def test_the_answer_as_json(check):
    code, out, err = check("--json")
    data = json.loads(out)
    assert (code, err, data["result"]) == (0, "", "pass") and data["checked"] and "findings" in data


def test_inspect_tells_about_the_board_that_was_named(tiny, capsys):
    text = (tiny / "tiny.kicad_pcb").read_text(encoding="utf-8").replace('"Reference" "R1"', '"Reference" "R999"')
    (tiny / "b.kicad_pcb").write_text(text, encoding="utf-8")
    assert cli.main(["inspect", str(tiny / "b.kicad_pcb"), "--json", *KICAD]) == 0
    refs = [p["ref"] for p in json.loads(capsys.readouterr().out)["parts"]]
    assert "R999" in refs and "R1" not in refs


@pytest.mark.parametrize("words", [["init-notes", "x"], ["check", "x", "--strict"], ["check", "nothing.kicad_pcb"]])
def test_what_is_gone_or_not_there_is_said_in_one_line(words, capsys):
    refused((cli.main(words), *capsys.readouterr()))


@pytest.mark.parametrize("words", [["check", "--need", "everything"], ["frobnicate"], []])
def test_a_wrong_command_is_no_answer(words, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(words)
    assert e.value.code == 2


def test_the_page_is_written_and_nothing_else_is_lost(check, tiny):
    code, out, err = check(command="build")
    assert code == 0 and page.is_page(tiny / "tiny_review.html") and "tiny_review.html" in out, err
    board = (tiny / "tiny.kicad_pcb").read_bytes()
    refused(check("-o", tiny / "tiny.kicad_pcb", command="build"), "KiCad file")
    assert (tiny / "tiny.kicad_pcb").read_bytes() == board


@pytest.fixture
def before(tiny, tmp_path):
    """A copy of the small project, in which R1 still has another value."""
    folder = shutil.copytree(tiny, tmp_path / "before")
    edit(folder / "light.kicad_sch", '"Value" "1k"', '"Value" "2k2"')
    return folder


def edit(file, old, new):
    text = file.read_text(encoding="utf-8")
    assert text.count(old) == 1
    file.write_text(text.replace(old, new), encoding="utf-8")


def test_a_page_that_compares_with_another_folder(check, tiny, before):
    code, out, err = check("--since", before, command="build")
    data = read_page((tiny / "tiny_review.html").read_text(encoding="utf-8"))
    assert code == 0 and data["changes"]["since"] == "before", err
    size, said, changed = out.splitlines()
    assert " MB, 2 sheets, 3 parts, drawn by " in size and changed == "1 change since before"
    assert said == "0 open findings, 0 blocking a release"
    assert [r[2:4] for r in data["changes"]["rows"]] == [["R1 1k, in the schematic", ["value: 2k2 to 1k"]]]


def test_the_changes_as_data(check, before):
    made = json.loads(check("--since", before, "--json", command="build")[1])
    data = json.loads(check("--since", before, "--json", command="inspect", reports=False)[1])
    assert made["changes"] == 1 and data["since"]["name"] == "before"
    assert [(c["kind"], c["parts"], c["lines"]) for c in data["changes"]] == [("changed", ["R1"], ["value: 2k2 to 1k"])]
    assert "## 1 change since before" in check("--since", before, command="inspect", reports=False)[1]
    assert "changes" not in json.loads(check("--json", command="build")[1])


def test_what_the_other_version_lacks_is_said_on_the_page_and_beside_it(check, tiny, before):
    (before / "light.kicad_sch").unlink()
    code, out, err = check("--since", before, command="build")
    rows = read_page((tiny / "tiny_review.html").read_text(encoding="utf-8"))["changes"]["rows"]
    assert code == 0 and "\n0 changes since before\n" in out and {r[1] for r in rows} == {"note"}
    assert "note: In the old version: the sheet file light.kicad_sch" in err


def test_the_variant_that_is_reviewed_is_compared_with_itself(check, tiny, before):
    for sheet in (tiny / "light.kicad_sch", before / "light.kicad_sch"):
        edit(sheet, '(reference "R1") (unit 1)', '(reference "R1") (unit 1) (variant (name "Cheap") '
                                                 '(field (name "Value") (value "22k")))')
    data = json.loads(check("--since", before, "--variant", "Cheap", "--json", command="inspect", reports=False)[1])
    assert [c["lines"] for c in data["changes"]] == [["without a variant: value: 2k2 to 1k"]]


@pytest.mark.parametrize("command", ["build", "inspect"])
@pytest.mark.parametrize("since, words", [("v9.9", "no git revision"), ("", "names no version")])
def test_a_wrong_version_to_compare_with_is_refused_before_the_work(tiny, capsys, monkeypatch, command, since, words):
    monkeypatch.setattr(review, "make", lambda *_, **__: pytest.fail("the work has begun"))
    refused((cli.main([command, str(tiny), "--since", since, *KICAD]), *capsys.readouterr()), "--since", words)


@pytest.mark.parametrize("name", ["kicad_review", "kicad_review.cli"])
def test_it_runs_as_a_program_of_its_own(tiny, name):
    write(tiny)

    def run(*options):
        return subprocess.run([sys.executable, "-m", name, "check", str(tiny / "tiny.kicad_pcb"), *options],
                              capture_output=True, text=True, encoding="utf-8", env={**os.environ, "KICAD_CLI": ""})
    done = run("--drc", str(tiny / "drc.json"), "--erc", str(tiny / "erc.json"))
    assert done.returncode == 0 and "Nothing that was checked" in done.stdout, done.stdout + done.stderr
    refused = run("--drc", "nothing.json")
    assert refused.returncode == 2 and not refused.stdout and len(refused.stderr.splitlines()) == 1


SLOW_KICAD = """#!{}
import os, sys, time
from pathlib import Path
if sys.argv[1:] == ["version"]:
    sys.exit(print("10.0.9"))
file = Path(sys.argv[-1])
file.with_suffix(".kicad_prl").touch()
(file.parent / f"~{{file.stem}}.kicad_pro.lck").touch()
(Path(sys.argv[0]).parent / "pids" / str(os.getpid())).touch()
time.sleep(60)
"""


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a program without telling it")
@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_a_signal_ends_kicad_too_and_leaves_nothing_behind(tiny, tmp_path, name):
    """Ctrl+C, a time limit or a cancelled job, a terminal that is closed."""
    exe, pids, temp, before = tmp_path / "kicad-cli", tmp_path / "pids", tmp_path / "temp", sorted(tiny.iterdir())
    exe.write_text(SLOW_KICAD.format(sys.executable), encoding="utf-8")
    exe.chmod(0o755)
    pids.mkdir()
    temp.mkdir()
    run = subprocess.Popen([sys.executable, "-m", "kicad_review", "build", str(tiny), "--kicad-cli", str(exe)],
                           env={**os.environ, "TMPDIR": str(temp)}, stderr=subprocess.PIPE, text=True,
                           preexec_fn=lambda: signal.signal(getattr(signal, name), signal.SIG_DFL))  # `pytest &` ignores one
    while run.poll() is None and not any(pids.iterdir()):
        time.sleep(0.05)
    for _ in range(2):                                      # as `timeout` does
        run.send_signal(getattr(signal, name))
    assert run.communicate(timeout=30)[1] == "kicad-review: stopped\n"
    assert run.returncode == 128 + getattr(signal, name)
    assert sorted(tiny.iterdir()) == before and not any(temp.iterdir())
    for pid in pids.iterdir():
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid.name), 0)


def test_a_second_signal_does_not_stop_the_tidying_up(monkeypatch, capsys):
    """And a program that has called main() finds its signals as they were."""
    done = []

    def work(args):
        try:
            signal.raise_signal(signal.SIGTERM)
        finally:
            signal.raise_signal(signal.SIGTERM)
            done.append("tidied up")

    monkeypatch.setattr(cli, "guide", work)
    before = signal.getsignal(signal.SIGTERM)
    assert cli.main(["guide"]) == 128 + signal.SIGTERM and done == ["tidied up"]
    assert signal.getsignal(signal.SIGTERM) == before and capsys.readouterr().err == "kicad-review: stopped\n"


def test_a_signal_that_is_switched_off_stays_so(monkeypatch):
    """`nohup` does that, so that a program goes on when its terminal is closed."""
    monkeypatch.setattr(cli, "guide", lambda args: signal.raise_signal(signal.SIGTERM) or 0)
    before = signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        assert cli.main(["guide"]) == 0
    finally:
        signal.signal(signal.SIGTERM, before)


def test_the_command_line_runs_in_any_thread(tiny, capsys):
    """Signals belong to the main thread, and what another program has set for them stays."""
    codes, before = [], signal.getsignal(signal.SIGINT)
    thread = threading.Thread(target=lambda: codes.append(cli.main(["inspect", str(tiny), *KICAD])))
    thread.start()
    thread.join()
    assert codes == [0] == [cli.main(["inspect", str(tiny), *KICAD])] and signal.getsignal(signal.SIGINT) == before


def test_there_need_be_nothing_to_print_to(monkeypatch):
    """Windows starts a program without a console so."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main(["guide"]) == 0 and cli.main(["inspect", "nothing.kicad_pcb"]) == 2


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="only Linux has such a disk")
def test_an_answer_that_does_not_fit_on_the_disk_is_said_once(tiny):
    """Also if it is so short that Python would write it at the very end."""
    with open("/dev/full", "w", encoding="utf-8") as full:
        done = subprocess.run([sys.executable, "-m", "kicad_review", "status", str(tiny)], stdout=full,
                              stderr=subprocess.PIPE, text=True, env={**os.environ, "LC_ALL": "C", "PYTHONUNBUFFERED": ""})
    assert (done.returncode, done.stderr) == (
        2, "kicad-review: the output or a temporary file cannot be written: No space left on device\n")


@pytest.mark.parametrize("number, file, said", [
    (errno.EPIPE, None, ""), (errno.EINVAL, None, ""),                  # `| head`, and how Windows says that it is gone
    (errno.ENOSPC, None, "kicad-review: the output or a temporary file cannot be written: why\n"),
    (errno.EACCES, "/home/me/x.kicad_sch", "kicad-review: x.kicad_sch cannot be read or written: why\n")])
def test_what_the_computer_refuses_is_no_mistake_of_the_tool(monkeypatch, capfd, number, file, said):
    def write(text):
        raise OSError(number, "why", file)

    monkeypatch.setattr(sys.stdout, "write", write)
    monkeypatch.setattr(os, "dup2", lambda *_: None)
    assert cli.main(["guide"]) == 2 and capfd.readouterr().err == said
