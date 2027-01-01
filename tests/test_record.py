"""The record of a review: what it says, that it says no more than was checked, and when it is out of date."""
import datetime
import json
import shutil
import tempfile
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest

from kicad_review import project, record, studies
from kicad_review.errors import ReviewError
from kicad_review.model import Board, Checked, Finding, Part, Place, Schematic, Sheet

RECORDS = Path(__file__).parent / "data" / "records"
DONE = Checked("Design rules (DRC)", "done", "KiCad 10.0.9: 1 warning")
LEFT_OUT = Checked("Electrical rules (ERC)", "missing", "there is no KiCad to run it")


def finding(name="A-1", severity="medium", source="check", rule="hole", group="Plated hole", title="", **more):
    return Finding(name, source, rule, group, severity, title or f"{name} is wrong", **more)


def signed(name, reason="it is meant so", by="Ada", decision="accept", said="", **more):
    signature = {"decision": decision, "reason": reason, "by": by, "date": datetime.date(2026, 12, 31), "said": said}
    return finding(name, status="accepted" if decision == "accept" else "open", decision=signature, **more)


def note(name, severity="medium", **more):
    """An open note as the notes file holds it: more has its keys."""
    return finding(name, severity, "note", name, name, text=more.get("text", ""), advice=more.get("suggestion", ""),
                   note={"id": name, "title": f"{name} is wrong", "severity": severity, "status": "open", **more})


def review(folder, **more):
    """A small stand-in for review.Review: the project in a folder, with what the reader and KiCad would have found."""
    pro = project.find(folder)
    sums = {f.name: project.sha256(f) for f in sorted(folder.glob("*.kicad_sch"))}
    sheets = [Sheet("tiny"), Sheet("light", "/light/")]
    r = SimpleNamespace(
        project=pro, kicad=SimpleNamespace(version="10.0.9"), git=None, variant="", studies=[], notes=None, messages=[],
        need=["drc", "erc"], reports=[], settings={f.name: project.sha256(f) for f in studies.settings(pro)},
        board=pro.board and Board(pro.board, format="20241229 (KiCad 9.0)", sha256=project.sha256(pro.board)),
        schematic=pro.schematic and Schematic(pro.schematic, sheets, sums, "all of them"),
        parts=[Part("R1"), Part("J1")], checked=[DONE], findings=[])
    if pro.notes.is_file():
        r.notes = SimpleNamespace(file=pro.notes.name, sha256=project.sha256(pro.notes))
    r.__dict__.update(more)
    r.result = "unchecked" if any(c.needed and c.state != "done" for c in r.checked) else \
        "fail" if any(f.blocks for f in r.findings) else "pass"
    return r


def recorded(folder, **more):
    """Write the record of a review of this folder, and give the project to ask for its status."""
    r = review(folder, **more)
    record.write(r, r.project.record)
    return r.project


def status(folder):
    """(exit code, text) for the project as it is now."""
    pro = project.find(folder)
    return record.status(pro, pro.record)[:2]


# ---------------------------------------------------------------- summary.json
def test_the_summary_names_every_file_that_went_into_the_answer(tiny):
    (tiny / "tiny.kicad_dru").write_text("(version 1)\n", encoding="utf-8")
    (tiny / "tiny.review.toml").write_text("format = 1\n", encoding="utf-8")
    r = review(tiny, git={"commit": "4b8a6ac", "dirty": True})
    data = record.summary(r)
    now = {f.name: project.sha256(f) for f in tiny.iterdir()}
    assert data["board"] == {"file": "tiny.kicad_pcb", "sha256": now["tiny.kicad_pcb"],
                             "format": "20241229 (KiCad 9.0)", "git": {"commit": "4b8a6ac", "dirty": True}}
    assert data["schematic"]["files"] == {f: now[f] for f in ("light.kicad_sch", "tiny.kicad_sch")}
    assert {x["file"]: x["sha256"] for x in (*data["settings"], data["notes"])} == {
        f: now[f] for f in ("tiny.kicad_pro", "tiny.kicad_dru", "tiny.review.toml")}
    assert data["schema"] == 1 and data["tool"]["name"] == "kicad-review" and data["kicad"] == {"version": "10.0.9"}
    assert "`4b8a6ac`, but not every file of the design is as it is there" in record.report(r)    # one of a submodule, too


def test_a_finding_is_told_with_names_in_the_place_of_numbers(tiny):
    f = finding("N-1", "high", "note", parts=[1], pins=[(1, "2")], nets=["/VIN"], places=[Place(1.23456, 2, sheet=1)],
                study=("kicad-physics", "rails"), note={"title": "x", "date": datetime.date(2026, 12, 31), "x": 1.5})
    told, = record.summary(review(tiny, findings=[f]))["findings"]
    assert told["parts"] == ["J1"] and told["pins"] == ["J1.2"] and told["nets"] == ["/VIN"] and told["blocks"] is True
    assert told["places"] == [{"x": 1.2346, "y": 2, "sheet": "/light/"}] and told["group"] == "Plated hole"
    assert told["study"] == ["kicad-physics", "rails"] and told["note"]["date"] == "2026-12-31"


def test_what_is_not_there_is_null(tiny):
    r = review(tiny, board=None, schematic=None, kicad=None)
    data = record.summary(r)
    assert [data[k] for k in ("board", "schematic", "kicad", "notes")] == [None] * 4
    assert "kicad-review" in record.report(r)


def test_both_files_are_utf8_without_the_line_ends_of_windows(tiny):
    pro = recorded(tiny, findings=[finding(title="0.5 µm of “Ω”")])
    for name in ("summary.json", "report.md"):
        data = (pro.record / name).read_bytes()
        assert b"\r" not in data and data.endswith(b"\n") and "0.5 µm of “Ω”" in data.decode("utf-8")


def test_no_folder_of_this_computer_is_in_the_record(tiny):
    r = review(tiny, messages=[f"{tiny / 'x.txt'} is not there", f"{Path.home() / 'lib' / 'a.kicad_sym'} neither",
                               f"{Path(tempfile.gettempdir(), 'a.svg')} is empty"],
               checked=[Checked("DRC", "failed", f"KiCad has not written {tiny / 'drc.json'}")])
    record.write(r, tiny / "out")
    for f in (tiny / "out").iterdir():
        text = f.read_text(encoding="utf-8")
        assert str(tiny) not in text and str(Path.home()) not in text and "x.txt is not there" in text
        assert tempfile.gettempdir() not in text and "a.svg is empty" in text
    r = review(tiny, messages=["C:\\work\\motor\\x.txt and C:/work/motor/y.txt are not there"])
    r.project.folder = PureWindowsPath("C:/work/motor")
    assert record.summary(r)["messages"] == ["x.txt and y.txt are not there"]


# ---------------------------------------------------------------- where it goes
def test_a_new_record_takes_the_place_of_the_old_one(tiny):
    recorded(tiny, findings=[finding(title="first")])
    pro = recorded(tiny, findings=[finding(title="second")])
    text = (pro.record / "report.md").read_text(encoding="utf-8")
    assert "second" in text and "first" not in text


@pytest.mark.parametrize("name, text", [("report.md", "# Review of the power supply, 12 March\nwritten by hand\n"),
                                        ("summary.json", '{"schema": 1, "tool": {"name": "kicad-physics"}}')])
def test_a_file_of_somebody_else_is_left_as_it_is(tiny, name, text):
    (tiny / "docs").mkdir()
    (tiny / "docs" / name).write_text(text, encoding="utf-8")
    with pytest.raises(ReviewError, match="name another folder"):
        record.write(review(tiny), tiny / "docs")
    assert [f.name for f in (tiny / "docs").iterdir()] == [name]
    assert (tiny / "docs" / name).read_text(encoding="utf-8") == text


def test_an_empty_file_in_its_place_is_written_over(tiny):
    """A copy that failed may leave one."""
    pro = recorded(tiny)
    (pro.record / "summary.json").write_text("", encoding="utf-8")
    assert recorded(tiny) and status(tiny)[0] == 0


def test_a_folder_that_cannot_be_made_is_said_in_one_line(tiny):
    with pytest.raises(ReviewError, match="cannot be written"):
        record.write(review(tiny), tiny / "tiny.kicad_pro")


# ---------------------------------------------------------------- report.md
def test_the_report_says_first_whether_the_design_may_be_released(tiny):
    def first(**more):
        return record.report(review(tiny, **more)).splitlines()[:3]
    assert first() == ["# Review of tiny", "", "**✓ Nothing that was checked stands in the way of a release.**"]
    assert first(findings=[finding(severity="high")])[2] == "**✗ 1 finding blocks a release.**"
    assert first(checked=[DONE, LEFT_OUT])[2] == "**✗ Not checked, although it is needed: Electrical rules (ERC).**"
    assert first(variant="lite")[0] == "# Review of tiny, variant lite"


def test_what_is_not_checked_is_said_beside_an_answer_that_is_yes(tiny):
    old = Checked("Supply rails (kicad-physics)", "stale", "the board changed", False)
    text = record.report(review(tiny, checked=[DONE, Checked(LEFT_OUT.what, LEFT_OUT.state, LEFT_OUT.text, False), old]))
    assert "stands in the way of a release. Not checked: Electrical rules (ERC), Supply rails (kicad-physics).**" in text
    assert "| Electrical rules (ERC) | missing | there is no KiCad to run it |" in text


def test_the_report_and_the_review_agree_on_what_is_needed(tiny):
    for state in ("stale", "failed", "missing", "skipped"):
        text = record.report(review(tiny, checked=[Checked("DRC", state, "why")]))
        assert "**✗ Not checked, although it is needed: DRC.**" in text and f"| DRC | {state} | why |" in text
        assert "✓" not in text and text.count("why") == 1, "the reason is told once"


def test_what_blocks_is_listed_with_its_id_and_what_to_do(tiny):
    many = [finding(f"DRC-clearance-{i}", "high", "drc", "clearance", "Clearance violation", advice="Move one.")
            for i in range(14)]
    text = record.report(review(tiny, findings=[finding("N-1", "high", "note", advice="Turn it round."), *many]))
    assert "**✗ 15 findings block a release.**" in text and "- N-1 is wrong `N-1`\n  Turn it round." in text
    assert "`DRC-clearance-0`\n  Move one.\n" in text and text.count("Move one.") == 1, "the same advice is said once"
    assert "`DRC-clearance-9`" in text and "`DRC-clearance-10`" not in text
    assert "- and 4 more: Clearance violation" in text


def test_what_blocks_and_has_the_same_title_is_told_apart_by_its_place(tiny):
    vias = [finding(f"DRC-drill-{i}", "high", "drc", "drill", "Hole", title="Via of GND: 0.1 mm", places=[Place(i, 5)])
            for i in range(2)]
    text = record.report(review(tiny, findings=vias))
    assert "- Via of GND: 0.1 mm at 0, 5 mm `DRC-drill-0`" in text and "at 1, 5 mm `DRC-drill-1`" in text


def test_what_will_be_fixed_still_blocks(tiny):
    text = record.report(review(tiny, findings=[signed("X-1", "next week", decision="fix", severity="high"),
                                                signed("X-2", "", decision="fix", severity="high")]))
    assert "`X-1`, to be fixed: next week" in text and "`X-2`, to be fixed: no reason given" in text
    assert "signed off" not in text


def test_what_was_signed_off_says_why_by_whom_and_when(tiny):
    some = [*(signed(f"X-{i}", said=f"X-{i} is wrong") for i in range(5)), signed("Y-1", "flat part", by="")]
    text = record.report(review(tiny, findings=some))
    assert "| medium | X-0 is wrong `X-0`; X-1 is wrong `X-1`; X-2 is wrong `X-2`; and 2 more " \
           "| it is meant so | Ada | 2026-12-31 |" in text
    assert "| medium | Y-1 is wrong `Y-1` | flat part | – | 2026-12-31 |" in text and "would block" not in text


def test_every_finding_that_would_block_and_was_signed_off_is_named(tiny):
    some = [signed("A-1"), *(signed(f"X-{i}", severity="high") for i in range(5))]
    pro = recorded(tiny, findings=some)
    text = (pro.record / "report.md").read_text(encoding="utf-8")
    assert text.splitlines()[2] == "**✓ Nothing that was checked stands in the way of a release. " \
                                   "5 findings that would block were signed off, see below.**"
    rows = [f"| high | X-{i} is wrong `X-{i}` | it is meant so | Ada | 2026-12-31 |" for i in range(5)]
    assert "\n".join([*rows, "| medium | A-1 is wrong `A-1` |"]) in text
    code, text = status(tiny)
    assert code == 0 and f"5 findings that would block were signed off, see `{pro.record / 'report.md'}`." in text
    assert " 1 finding that would block was signed off, see below." in record.report(review(tiny, findings=some[:2]))


def test_the_report_has_the_words_that_were_signed(tiny):
    some = [signed("A-1", said="GND too close to VIN: 0.1 mm", title="VIN too close to GND: 0.1 mm", severity="high"),
            signed("A-2", said="A-2 is wrong", severity="high"), signed("B-1", said="", title="H1 is plated")]
    text = record.report(review(tiny, findings=some))
    assert "| GND too close to VIN: 0.1 mm (in this check: VIN too close to GND: 0.1 mm) `A-1` |" in text
    assert "| A-2 is wrong `A-2` |" in text and "| H1 is plated `B-1` |" in text


def test_the_rest_is_told_by_its_kind(tiny):
    some = [finding(f"A-{i}", title=f"H{i} is plated") for i in range(4)] + [
        finding("B-1", "low", rule="example", group="Example text", title="Fill in the title"),
        finding("N-2", "high", "note", status="fixed", title="Swap P1")]
    text = record.report(review(tiny, findings=some))
    assert "| medium | 4 | Plated hole | H0 is plated; H1 is plated; H2 is plated; and 1 more |" in text
    assert "| low | 1 | Example text | Fill in the title |" in text and "- Swap P1 `N-2`" in text
    assert "would block" not in text, "what was fixed is not signed off"


def test_the_kinds_of_the_rest_say_nothing_twice(tiny):
    """KiCad finds the same thing at several places, and some titles begin with the name of their kind."""
    ends = ["Plated hole: H1", "H2 is plated", "H2 is plated", "H3 is plated", "H4 is plated", "H4 is plated"]
    text = record.report(review(tiny, findings=[finding(f"A-{i}", title=title) for i, title in enumerate(ends)]))
    assert "| medium | 6 | Plated hole | H1; H2 is plated (2 times); H3 is plated; and 2 more |" in text


def test_what_somebody_will_fix_is_told_although_it_does_not_block(tiny):
    some = [finding("A-1"), signed("A-2", "next week", decision="fix"), finding("A-3"), signed("A-4", "", decision="fix")]
    text = record.report(review(tiny, findings=some))
    assert "| medium | 2 | Plated hole | A-1 is wrong; A-3 is wrong |\n" \
           "| medium | 1 | Plated hole | A-2 is wrong, to be fixed: next week |\n" \
           "| medium | 1 | Plated hole | A-4 is wrong, to be fixed: no reason given |\n" in text


def test_an_open_note_is_told_in_full_and_once(tiny):
    full = {"author": "Grace", "date": datetime.date(2026, 12, 30), "text": "It fits\nboth ways round.",
            "suggestion": "Print it on the board."}
    plug = note("N-1", **full)
    plug.parts, plug.nets = [1], ["/VIN"]
    lines = "N-1 is wrong `N-1` (medium, by Grace, 2026-12-30, about J1, /VIN)\n  - It fits both ways round.\n" \
            "  - Suggestion: Print it on the board.\n"
    text = record.report(review(tiny, findings=[plug, note("N-2", "low"), finding("A-1")]))
    assert f"## What people have noted\n\n- {lines}- N-2 is wrong `N-2` (low)\n\n## What else was found" in text
    assert text.count("N-1 is wrong") == text.count("N-2 is wrong") == 1
    some = [note(f"N-{i}", "high", **full) for i in range(12)]
    some[0].decision = {"decision": "fix", "reason": "next week"}
    text = record.report(review(tiny, findings=some))
    assert "- N-0 is wrong `N-0` (high, by Grace, 2026-12-30), to be fixed: next week\n  - It fits" in text
    assert text.count("both ways round.") == text.count("Suggestion: ") == 12 and "##" not in text.split("N-11")[0]


@pytest.mark.parametrize("settings", ["tiny.physics.toml", "tiny.loops.toml"])              # the second is its older name
def test_the_report_says_which_settings_and_notes_were_read(tiny, settings):
    """A file with another name, such as "tiny.review (1).toml" from a browser, is not read."""
    assert "| Notes | none: there is no `tiny.review.toml` |" in record.report(review(tiny))
    for name in (settings, "tiny.review.toml"):
        (tiny / name).write_text("format = 1\n", encoding="utf-8")
    assert f"| Settings | `tiny.kicad_pro` |\n| Settings | `{settings}` |\n" \
           "| Notes | `tiny.review.toml` |" in record.report(review(tiny))


def test_the_report_says_what_was_asked_for(tiny):
    assert "| Asked for | drc, erc |" in record.report(review(tiny))
    assert "| Asked for | nothing |" in record.report(review(tiny, need=[]))


def test_a_text_of_the_project_cannot_break_the_report(tiny):
    nasty = 'a | b\n## <img src=x> [here](http://example.org)'
    some = [finding(title=nasty), finding("X-1", "high", title=nasty)]
    text = record.report(review(tiny, findings=some, messages=[nasty]))
    assert "<img" not in text and "](" not in text and "\n## &lt;" not in text
    row, = [line for line in text.splitlines() if line.startswith("| medium")]
    assert row.replace("\\|", "").count("|") == 5


def test_codes_for_a_terminal_do_not_come_into_the_report(tiny):
    """People read it with `cat` too."""
    file = recorded(tiny, findings=[finding(title="a\x1b[2Jb\x9b\u202e\ud800")]).record / "report.md"
    assert "a\ufffd[2Jb\ufffd\ufffd\ufffd" in file.read_text(encoding="utf-8")


# ---------------------------------------------------------------- status
def test_a_design_without_a_record_does_not_pass(tiny):
    code, text = status(tiny)
    assert code == 1 and "| review | – | – | NO RECORD |" in text
    assert text.endswith("Run `kicad-review check` to make one.")


def test_a_record_that_passed_holds_as_long_as_nothing_changes(tiny):
    recorded(tiny)
    code, text = status(tiny)
    assert code == 0 and "| ok | current |" in text


@pytest.mark.parametrize("name", [
    "tiny.kicad_pcb", "tiny.kicad_sch", "light.kicad_sch", "tiny.kicad_dru", "tiny.review.toml"])
def test_every_file_of_the_review_counts(tiny, name):
    for f in ("tiny.kicad_dru", "tiny.review.toml"):
        (tiny / f).write_text("# x\n", encoding="utf-8")
    recorded(tiny)
    whole = (tiny / name).read_bytes()
    (tiny / name).write_bytes(whole + b"\n= x")         # so the notes cannot be read any more, which is a change as well
    code, text = status(tiny)
    assert code == 1 and f"STALE: {name} has changed |" in text and "up to date" in text
    (tiny / name).write_bytes(whole)
    assert status(tiny)[0] == 0


def with_line_ends(folder, end):
    """As KiCad on Windows writes its files, or as git has changed them on the way to another computer."""
    for file in folder.rglob("*"):
        if file.is_file():
            file.write_bytes(file.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", end))


@pytest.mark.parametrize("first, then", [(b"\n", b"\r\n"), (b"\r\n", b"\n")])
def test_other_line_ends_are_no_change(tiny, first, then):
    for f in ("tiny.kicad_dru", "tiny.review.toml"):
        (tiny / f).write_text("# one\n# two\n", encoding="utf-8")
    with_line_ends(tiny, first)
    recorded(tiny)
    with_line_ends(tiny, then)
    assert status(tiny)[0] == 0
    (tiny / "tiny.kicad_dru").write_bytes(b"# one" + then + b"# three" + then)
    assert "STALE: tiny.kicad_dru has changed |" in status(tiny)[1]


@pytest.mark.parametrize("name", [
    "tiny.kicad_pcb", "tiny.kicad_pro", "light.kicad_sch", "tiny.kicad_dru", "tiny.review.toml"])
def test_a_file_that_is_new_or_gone_counts(tiny, name):
    for f in ("tiny.kicad_dru", "tiny.review.toml"):
        (tiny / f).write_text("# x\n", encoding="utf-8")
    recorded(tiny)
    (tiny / name).rename(tiny / "away")
    assert (1, True) == (status(tiny)[0], f"{name} is not there" in status(tiny)[1])
    if name != "light.kicad_sch":                       # without its file a sheet is no part of the design
        recorded(tiny)
        (tiny / "away").rename(tiny / name)
        assert (1, True) == (status(tiny)[0], f"{name} is new" in status(tiny)[1])


def test_rules_that_were_changed_while_KiCad_was_checking_are_not_those_that_it_checked(tiny):
    rules = tiny / "tiny.kicad_dru"
    rules.write_text("(version 1)\n", encoding="utf-8")
    r = review(tiny)
    rules.write_text("(version 1) # another limit\n", encoding="utf-8")
    record.write(r, r.project.record)
    code, text = status(tiny)
    assert code == 1 and "STALE: tiny.kicad_dru has changed" in text


def test_looking_at_the_board_and_exporting_it_changes_no_rule(tiny):
    settings = tiny / "tiny.kicad_pro"
    data = json.loads(settings.read_text(encoding="utf-8"))
    recorded(tiny)
    data.setdefault("pcbnew", {})["last_paths"] = {"step": "out/tiny.step"}
    data.setdefault("board", {}).update({"viewports": [{"name": "left"}], "3dviewports": [], "layer_presets": [{}]})
    data.setdefault("schematic", {}).update({"bom_settings": {"exclude_dnp": True}, "plot_directory": "out/",
                                             "net_format_name": "OrcadPCB2"})
    settings.write_text(json.dumps(data), encoding="utf-8")
    assert status(tiny)[0] == 0
    data["text_variables"] = {"viewports": "2"}         # only a name that is the same
    settings.write_text(json.dumps(data), encoding="utf-8")
    assert "tiny.kicad_pro has changed" in status(tiny)[1]


@pytest.mark.parametrize("more, words", [
    ({"findings": [finding("X-1", "high")]}, ["| FAIL | current |", "✗ 1 finding blocks a release."]),
    ({"checked": [LEFT_OUT]}, ["| NOT CHECKED | current |", "although it is needed: Electrical rules (ERC)."]),
    ({"checked": [Checked("Sheets", "failed", "")]}, ["| NOT CHECKED | current |", "although it is needed: Sheets."])])
def test_a_record_that_did_not_pass_says_again_why(tiny, more, words):
    recorded(tiny, **more)
    code, text = status(tiny)
    assert code == 1 and all(x in text for x in (*words, f"Read more in `{tiny / 'tiny.review' / 'report.md'}`"))


@pytest.mark.parametrize("now, was, words", [
    (None, [], "drc and erc were not asked for"), (["drc", "erc", "physics"], ["erc", "drc"], "physics was not asked for"),
    (["drc"], ["drc"], ""), (["erc"], ["drc", "erc"], "")])
def test_a_record_holds_only_if_all_was_asked_for_that_is_needed_now(tiny, now, was, words):
    if now:
        (tiny / "tiny.review.toml").write_text(f"[check]\nneed = {json.dumps(now)}\n", encoding="utf-8")
    recorded(tiny, need=was)
    code, text = status(tiny)
    assert (code, "✓" in text) == ((1, False) if words else (0, True))
    assert f"| {f'NOT CHECKED: {words}' if words else 'ok'} | current |" in text


@pytest.mark.parametrize("asked, was, words", [("lite", "", "the default variant"), ("", "lite", "the variant lite"),
                                               ("Lite", "lite", "the variant lite")])
def test_a_record_of_another_variant_is_no_answer(tiny, asked, was, words):
    """With --out the last check that wrote there can have been one of another variant."""
    code, text, _ = record.status(project.find(tiny, asked), recorded(tiny, variant=was).record)
    assert code == 1 and f"| STALE: it is about {words} |" in text


def test_the_status_as_data_is_like_that_of_the_other_tools(tiny):
    pro = project.find(tiny)
    assert record.status(pro, pro.record)[2] == {"schema": 1, "check": "status", "status": "fail",
                                                 "records": {"review": {"record": None}}}
    recorded(tiny, variant="lite")
    (tiny / "tiny.kicad_dru").write_text("(version 1)\n", encoding="utf-8")
    code, text, data = record.status(project.find(tiny, "lite"), pro.record)
    one = data["records"]["review"]
    assert (one["variant"], one["status"], one["stale"]) == ("lite", "pass", ["tiny.kicad_dru is new"])
    assert data["status"] == "fail"
    assert "| review of variant lite |" in text
    recorded(tiny, need=["drc"])
    one = record.status(project.find(tiny), pro.record)[2]["records"]["review"]
    assert (one["status"], one["stale"], one["not_asked_for"]) == ("unchecked", [], ["erc"])


@pytest.mark.parametrize("damage", [
    lambda text: text[:200], lambda text: "", lambda text: "[]", lambda text: "{}", lambda text: '{"schema": 1}',
    lambda text: text.replace('"studies"', '"study"'), lambda text: text.replace('"findings"', '"found"'),
    lambda text: text.replace('"messages"', '"message"'),
    lambda text: "<<<<<<< HEAD\n" + text, lambda text: "[" * 100_000,
    lambda text: text.replace('"findings": []', '"findings": 3'),
    lambda text: text.replace('"variant": ""', '"variant": [1]'),
    lambda text: text.replace('"result": "pass"', '"result": {}'), lambda text: text.replace('"file": "tiny.', '"file": "/'),
    lambda text: text.replace('"file": "tiny.kicad_pro"', f'"file": "{"x" * 5000}"')])
def test_a_damaged_record_is_no_answer(tiny, damage):
    file = recorded(tiny).record / "summary.json"
    file.write_text(damage(file.read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(ReviewError, match="tiny.review/summary.json is damaged"):
        status(tiny)


def test_a_sheet_on_another_drive_of_windows_is_looked_for_there(tiny):
    """There is no way to it from the folder of the project, so its whole path is in the record."""
    file = recorded(tiny).record / "summary.json"
    text = file.read_text(encoding="utf-8").replace('"tiny.kicad_sch"', '"Q:/blocks/psu.kicad_sch"')
    file.write_text(text, encoding="utf-8")
    assert "Q:/blocks/psu.kicad_sch is not there" in status(tiny)[1]


def test_no_other_computer_is_asked_for_a_file_that_a_record_names(tiny, monkeypatch):
    """Windows tells a foreign server who asks."""
    file, asked, is_file = recorded(tiny).record / "summary.json", [], Path.is_file
    file.write_text(file.read_text(encoding="utf-8").replace('"tiny.kicad_pro"', '"//server/share/x"'), encoding="utf-8")
    monkeypatch.setattr(Path, "is_file", lambda f, **more: asked.append(f.as_posix()) or is_file(f, **more))
    with pytest.raises(ReviewError, match="tiny.review/summary.json is damaged"):
        status(tiny)
    assert not any("server" in name for name in asked)


@pytest.mark.parametrize("more, change", [
    ({"findings": [finding("X-1", "high")]}, {"result": "pass"}), ({"checked": [LEFT_OUT]}, {"result": "pass"}),
    ({"findings": [finding("X-1", "high")]}, {"result": "pass", "blocks": 0}),
    ({}, {"blocks": 1}), ({}, {"result": "ok"})])
def test_a_record_whose_answer_does_not_follow_from_the_rest_is_no_answer(tiny, more, change):
    """As after a merge of two branches that was put right by hand."""
    file = recorded(tiny, **more).record / "summary.json"
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), **change}), encoding="utf-8")
    with pytest.raises(ReviewError, match="tiny.review/summary.json is damaged"):
        status(tiny)


def test_the_record_of_a_newer_version_is_not_guessed_at(tiny):
    file = recorded(tiny).record / "summary.json"
    file.write_text(file.read_text(encoding="utf-8").replace('"schema": 1', '"schema": 2'), encoding="utf-8")
    with pytest.raises(ReviewError, match="newer kicad-review"):
        status(tiny)


# ---------------------------------------------------------------- status and the studies
@pytest.fixture(params=["passed/pic_programmer", "circuits/complex_hierarchy"])
def studied(request, tmp_path):
    """A folder with real records of studies, made to fit a stand-in for their board or schematic, and with a record."""
    where, name = request.param.split("/")
    folder = Path(shutil.copytree(RECORDS / where, tmp_path / where))
    design = folder / f"{name}{'.kicad_pcb' if where == 'passed' else '.kicad_sch'}"
    design.write_text("(stands for the real one)\n", encoding="utf-8")
    settings, = folder.glob("*.toml")
    for f in folder.glob("*/*/summary.json"):
        data = json.loads(f.read_text(encoding="utf-8"))
        data["board" if where == "passed" else "schematic"]["sha256"] = project.sha256(design)
        data["sidecar"]["sha256"] = project.sha256(settings)
        f.write_text(json.dumps(data, indent=1), encoding="utf-8")
    some = recorded_with_studies(folder)
    assert len(some) > 5 and not any(s.stale for s in some)
    return folder


def recorded_with_studies(folder):
    """Write the record of a folder with studies, and give them."""
    r = review(folder)
    if r.schematic:
        r.schematic.sha256, *r.schematic.alike = project.sums(r.schematic.path.read_bytes())
    r.studies = studies.read(r.project, r.board, r.schematic)
    record.write(r, r.project.record)
    return r.studies


def test_studies_that_are_as_they_were_leave_the_record_as_it_is(studied):
    assert status(studied)[0] == 0
    with_line_ends(studied, b"\r\n")
    assert status(studied)[0] == 0


def test_a_study_that_was_made_on_another_system_than_the_record(studied):
    """It has the checksum of the same files with other line ends, and the record that of the files as they are here."""
    design, = (f for f in studied.iterdir() if f.suffix in (".kicad_pcb", ".kicad_sch"))
    here, _, there = project.sums(design.read_bytes())
    for file in studied.glob("*/*/summary.json"):
        file.write_text(file.read_text(encoding="utf-8").replace(here, there), encoding="utf-8")
    assert not any(s.stale for s in recorded_with_studies(studied)) and status(studied)[0] == 0


def test_a_study_that_was_run_again_changes_the_record(studied):
    file = sorted(studied.glob("*/*/summary.json"))[-1]
    file.write_text(file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    code, text = status(studied)
    assert code == 1 and text.count("has changed") == 1 and "STALE: the study " in text


def test_a_study_that_is_judged_in_another_way_now_changes_the_record(studied):
    """As by a newer version of this tool: all files are as they were."""
    file = project.find(studied).record / "summary.json"
    file.write_text(file.read_text(encoding="utf-8").replace('"state": "passed"', '"state": "failed"', 1), encoding="utf-8")
    code, text = status(studied)
    assert code == 1 and text.count("has changed") == 1 and "STALE: the study " in text


def test_other_settings_of_the_studies_change_the_record(studied):
    """All studies are out of date then, but none of them has changed."""
    settings, = studied.glob("*.toml")
    still_out_of_date(studied, settings, settings.name)


@pytest.mark.parametrize("studied", ["circuits/complex_hierarchy"], indirect=True)
def test_another_SPICE_model_changes_the_record(studied):
    still_out_of_date(studied, studied / "models" / "dual_opamp.lib", "a SPICE model of Filter and amplifier")


@pytest.mark.parametrize("studied", ["circuits/complex_hierarchy"], indirect=True)
def test_a_SPICE_model_that_is_not_here_does_not_change_the_record(studied):
    """Many makers let nobody pass their models on, so they are in no repository. Status guards a release there as well."""
    shutil.rmtree(studied / "models")
    assert status(studied)[0] == 0


def still_out_of_date(folder, file, what):
    """Change a file, write the record again with the studies that are out of date now, and change it once more."""
    for _ in range(2):
        file.write_bytes(file.read_bytes() + b"\n# x\n")
        assert f"| STALE: {what} has changed |" in status(folder)[1]
        assert any(s.stale for s in recorded_with_studies(folder)) and status(folder)[0] == 0


def test_a_study_whose_record_is_gone_changes_the_record(studied):
    shutil.rmtree(sorted(studied.glob("*/*/summary.json"))[0].parent)
    code, text = status(studied)
    assert code == 1 and "the study " in text
