"""How a review is put together when KiCad is there but does not do everything. A stand-in plays KiCad, so these tests need
none: whatever fails must be said, must not stop the rest, and must never end as an OK."""
import datetime
import os
import sys
import time
from pathlib import Path

import pytest
from test_gate import write
from test_project import git

from kicad_review import cli, project, review, simple
from kicad_review.errors import ReviewError

SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="297.0000mm" height="210.0000mm"
 viewBox="0.0000 0.0000 297.0000 210.0000">
<g style="fill:none; stroke:#C83434; stroke-width:0.2000; stroke-opacity:1; stroke-linecap:round; stroke-linejoin:round;">
<path d="M100.0000 100.0000 L120.0000 100.0000" /></g></svg>"""
EMPTY = SVG[:SVG.index("<g")] + "</svg>"


class KiCad:
    """Does what is asked of it, but for the jobs in `broken`: {job: what it says}."""
    exe, version, major = Path("/usr/bin/kicad-cli"), "10.0.9", 10

    def __init__(self, broken=(), **more):
        self.broken, self.asked = dict(broken), []
        self.__dict__.update(more)

    def _do(self, job, variant=""):
        self.asked.append((job, variant))
        if job in self.broken:
            raise ReviewError(self.broken[job])

    def _report(self, kind, variant="", **more):
        self._do(kind, variant)
        now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        return {"coordinate_units": "mm", "date": now, "kicad_version": self.version, "ignored_checks": [],
                "included_severities": ["error", "exclusion", "warning"], **more}

    def drc(self, board, variant=""):
        variant = variant if self.major > 10 else ""
        return {**self._report("drc", variant, source=board.name, violations=[], unconnected_items=[], schematic_parity=[]),
                "variant": variant}

    def erc(self, root):
        return self._report("erc", source=root.name, sheets=[])

    def netlist(self, root):
        self._do("netlist")
        return getattr(self, "xml", "")

    def reads_rules(self, rules):
        self._do("rules")
        return getattr(self, "reads", True)

    def layers(self, board, names, folder, variant=""):
        self._do("layers", variant)
        folder.mkdir()
        drawn = {**dict.fromkeys(getattr(self, "damaged", ()), "<nothing"),
                 **dict.fromkeys(getattr(self, "empty", ()), EMPTY)}
        for i, name in enumerate(names):
            (folder / f"{i}.svg").write_text(drawn.get(name, SVG), encoding="utf-8", errors="surrogateescape")
        return {name: folder / f"{i}.svg" for i, name in enumerate(names)}

    def sheets(self, root, folder, variant=""):
        self._do("sheets", variant)
        folder.mkdir()
        for name in "tiny", "tiny-Light":
            (folder / f"{name}.svg").write_text(SVG, encoding="utf-8", errors="surrogateescape")
        return {name: folder / f"{name}.svg" for name in ("tiny", "tiny-Light")}

    def sheet_file(self, schematic, sheet):
        return "" if sheet.path in getattr(self, "unsure", ()) else "tiny" if sheet.up < 0 else "tiny-Light"

    def glb(self, board, file, variant=""):
        self._do("glb", variant)
        file.write_bytes(getattr(self, "body", b"glTF"))
        return file


def lines(r):
    return {c.what: (c.state, c.needed) for c in r.checked}


def text(r, what):
    return next(c.text for c in r.checked if c.what == what)


def said(r):
    return " | ".join(r.project.warnings)


@pytest.mark.parametrize("command, terminal, told", [("check", True, True), ("build", True, True),
                                                    ("inspect", True, False), ("check", False, False)])
def test_who_waits_at_the_terminal_is_told_why(tiny, monkeypatch, capsys, command, terminal, told):
    monkeypatch.setattr(cli.kicad, "find", lambda given: KiCad())
    monkeypatch.setattr(sys.stderr, "isatty", lambda: terminal)
    assert cli.main([command, str(tiny)]) == 0
    assert capsys.readouterr().err.startswith("KiCad 10.0.9 works on tiny. A large board takes minutes.\n") == told


# ---------------------------------------------------------------- KiCad's checks
def test_when_all_goes_well(tiny):
    r = review.make(project.find(tiny), KiCad())
    assert r.result == "pass"
    assert lines(r)[review.DRC] == lines(r)[review.ERC] == lines(r)[review.PARITY] == ("done", True)
    assert "KiCad 10.0.9" in text(r, review.DRC)


@pytest.mark.parametrize("job, what", [("drc", review.DRC), ("erc", review.ERC)])
def test_a_check_that_KiCad_could_not_do_is_no_ok(tiny, job, what):
    r = review.make(project.find(tiny), KiCad({job: "KiCad 10.0.9 (pcb drc tiny.kicad_pcb) crashed (exit code 139)"}))
    assert r.result == "unchecked" and lines(r)[what] == ("failed", True)
    assert "crashed" in text(r, what)
    assert review.PARITY not in lines(r) if job == "drc" else lines(r)[review.PARITY] == ("done", True)


def test_a_check_that_is_not_needed_may_fail(tiny):
    r = review.make(project.find(tiny), KiCad({"drc": "crashed"}), need=["erc"])
    assert r.result == "pass" and lines(r)[review.DRC] == ("failed", False)


def test_KiCad_is_not_asked_for_what_nobody_wants(tiny):
    asked = KiCad()
    r = review.make(project.find(tiny), asked, check=False)
    assert r.result == "unchecked" and {job for job, _ in asked.asked} == {"netlist"}
    assert "left out" in text(r, review.DRC)


def test_KiCad_is_not_asked_for_a_report_that_is_given(tiny):
    write(tiny)
    asked = KiCad()
    review.make(project.find(tiny), asked, tiny / "drc.json", tiny / "erc.json")
    assert {job for job, _ in asked.asked} == {"netlist"}


def test_after_a_stop_KiCad_begins_nothing_more(tiny):
    """As after Ctrl+C. Three jobs run at a time, and the drawings are the last ones."""
    class Stopped(KiCad):
        def _do(self, job, variant=""):
            super()._do(job, variant)
            time.sleep(.1 if job == "drc" else .3)
            if job == "drc":
                raise KeyboardInterrupt

    kicad = Stopped()
    with pytest.raises(KeyboardInterrupt):
        review.make(project.find(tiny), kicad, draw=True)
    assert "sheets" not in [job for job, _ in kicad.asked]


def test_net_names_without_a_netlist(tiny):
    """KiCad's names are not to be had: ours are taken, and the review says so."""
    r = review.make(project.find(tiny), KiCad({"netlist": "KiCad says no"}))
    assert "KiCad says no" in said(r) and r.result == "pass"
    assert "GND" in r.nets


@pytest.mark.parametrize("refs, result", [(("J1", "R1", "D1"), "pass"), (("J1",), "unchecked"), (("J1", "D1"), "pass")])
def test_a_sheet_that_KiCad_leaves_out(tiny, refs, result):
    """It says nothing about a sheet that it cannot read. Of a part with units on two sheets it names the ids of one only,
    so a reference that it knows is enough."""
    parts = "".join(f'<comp ref="{ref}"><value>x</value><tstamps>{ref}</tstamps></comp>' for ref in refs)
    xml = f"<export><design><tool>Eeschema 10.0.9</tool></design><components>{parts}</components><nets/></export>"
    r = review.make(project.find(tiny), KiCad(xml=xml))
    assert r.result == result and ("Sheets" in lines(r)) == (result == "unchecked")
    if result == "unchecked":
        assert text(r, "Sheets") == "KiCad 10.0.9 cannot read light.kicad_sch and has left out what is on it"


@pytest.mark.parametrize("name", ["tiny.kicad_pro", "tiny.kicad_pcb", "tiny.kicad_dru", "light.kicad_sch"])
def test_a_file_that_is_saved_while_KiCad_checks(tiny, name):
    """KiCad has perhaps read the old one, and this tool the new one. A time that is still to come is no sign of that."""
    def made(ahead=0, **more):
        def netlist(root):
            time.sleep(.05)                     # the clock of a file system can be a little slow
            os.utime(tiny / name, (time.time() + ahead,) * 2)
        return review.make(project.find(tiny), KiCad(netlist=netlist), **more)
    (tiny / name).touch()
    what, r = "The design as it is now", made()
    assert r.result == "unchecked" and text(r, what) == f"{name} changed while the check was running, so run it again"
    assert made(need=[]).result == "pass"
    assert not any(what in lines(r) for r in (made(ahead=3600), made(check=False)))


def test_a_sheet_on_another_drive_of_windows_that_is_saved_while_KiCad_checks(tiny, tmp_path, monkeypatch):
    """There is no way from one drive to another, so the sheet is known by its whole path."""
    top, sheet, way = tiny / "tiny.kicad_sch", tmp_path / "light.kicad_sch", os.path.relpath
    (tiny / sheet.name).rename(sheet)
    top.write_text(top.read_text(encoding="utf-8").replace(f'"{sheet.name}"', f'"{sheet.as_posix()}"'), encoding="utf-8")

    def relpath(path, *start):
        if Path(path) == sheet:
            raise ValueError("path is on mount 'N:', start on mount 'C:'")
        return way(path, *start)

    def netlist(root):
        time.sleep(.05)
        sheet.touch()
    monkeypatch.setattr(os.path, "relpath", relpath)
    r = review.make(project.find(tiny), KiCad(netlist=netlist))
    assert text(r, "The design as it is now").startswith("light.kicad_sch changed while the check was running")


def test_a_file_that_goes_away_while_KiCad_checks_is_no_crash(tiny):
    pro = project.find(tiny)
    pro.pro.unlink()
    assert review.make(pro, KiCad()).result == "pass"


def test_settings_of_the_studies_that_cannot_be_opened_are_a_finding(tiny, monkeypatch):
    settings, opened = tiny / "tiny.physics.toml", Path.open
    settings.touch()

    def refuse(path, *args, **kwargs):
        if path == settings:
            raise PermissionError(13, "Permission denied", str(path))
        return opened(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", refuse)
    r = review.make(project.find(tiny), KiCad())
    assert r.result == "fail" and "Files of kicad-physics: cannot be read" in [f.title for f in r.findings]


def test_a_notes_file_with_a_wrong_name_is_named(tiny):
    for name in ("tiny.review (1).toml", "tiny.review.toml.txt", "tiny.review.toml.bak", "tiny.toml"):
        (tiny / name).write_text("format = 1\n", encoding="utf-8")
    r = review.make(project.find(tiny), KiCad())
    assert said(r) == ("tiny.review (1).toml is not read: the notes of this board are in tiny.review.toml | "
                       "tiny.review.toml.txt is not read: the notes of this board are in tiny.review.toml")
    r = review.make(project.find(tiny), KiCad(), notes_file=str(tiny / "tiny.review (1).toml"))
    assert said(r) == "tiny.review.toml.txt is not read: the notes of this board are in tiny.review (1).toml"
    assert not said(review.make(project.find(tiny), KiCad(), notes_file=None))          # an older version to compare with


@pytest.mark.parametrize("name", ["tiny.review.toml", "tiny.physics.toml", "tiny.spice.toml"])
def test_notes_and_settings_that_are_not_committed_are_a_change(tiny, name):
    """The record then does not name its commit as if it held all that the answer rests on."""
    (tiny / name).write_text("", encoding="utf-8")
    for words in (["init"], ["add", "."], ["commit", "-m", "one"]):
        git(tiny, *words)
    assert review.make(project.find(tiny)).git["dirty"] is False
    (tiny / name).write_text("# x\n", encoding="utf-8")
    assert review.make(project.find(tiny)).git["dirty"] is True


# ---------------------------------------------------------------- the project's own design rules
@pytest.mark.parametrize("version, reads, broken, state, result", [
    ("9.0.9", True, {}, "done", "pass"), ("10.0.9", True, {}, "done", "pass"),
    ("9.0.9", False, {}, "failed", "unchecked"), ("10.0.9", False, {}, "failed", "unchecked"),
    ("10.0.9", True, {"rules": "it crashed"}, "failed", "unchecked"),
    ("11.0.0", False, {}, None, "pass"),        # KiCad 11 itself refuses to check with a file it cannot read
])
def test_custom_rules_that_KiCad_skips(tiny, version, reads, broken, state, result):
    (tiny / "tiny.kicad_dru").write_text('(version 1)\n(rule "wide"\n  (constraint track_width (min 0.2mm)))\n',
                                         encoding="utf-8")
    r = review.make(project.find(tiny), KiCad(broken, version=version, major=int(version.split(".")[0]), reads=reads))
    assert lines(r).get("Custom rules", (None,))[0] == state and r.result == result
    if state == "failed" and not broken:
        assert "tiny.kicad_dru" in text(r, "Custom rules")


def test_the_name_of_a_file_in_the_place_of_custom_rules(tiny):
    """So git on Windows writes a link."""
    (tiny / "tiny.kicad_dru").write_text("../common/jlc.kicad_dru", encoding="utf-8")
    r = review.make(project.find(tiny), KiCad(reads=False))
    assert r.result == "unchecked" and "KiCad has skipped rules in tiny.kicad_dru" in text(r, "Custom rules")


@pytest.mark.parametrize("text", [None, "", "(version 1)\n", "# (rule x)\n(version 1)\n"])
def test_a_project_without_custom_rules_has_no_line_about_them(tiny, text):
    if text is not None:
        (tiny / "tiny.kicad_dru").write_text(text, encoding="utf-8")
    asked = KiCad()
    assert "Custom rules" not in lines(review.make(project.find(tiny), asked)) and "rules" not in {job for job,
        _ in asked.asked}


# ---------------------------------------------------------------- the pictures
def test_pictures_are_only_made_if_they_are_wanted(tiny):
    asked = KiCad()
    assert not review.make(project.find(tiny), asked).pictures
    assert not {"layers", "sheets", "glb"} & {job for job, _ in asked.asked}


def test_KiCads_pictures(tiny):
    r = review.make(project.find(tiny), KiCad({"glb": "no models"}), draw=True)
    assert r.pictures["by"] == "kicad" and list(r.pictures["layers"]) == [x.name for x in r.board.layers]
    assert len(r.pictures["sheets"]) == len(r.schematic.sheets) == 2
    assert not any(p.get("simple") for p in (*r.pictures["layers"].values(), *r.pictures["sheets"]))


@pytest.mark.parametrize("major, pages", [(9, ["1", "1"]), (10, ["1", "2"])])
def test_the_sheets_have_the_page_numbers_that_this_KiCad_draws(tiny, major, pages):
    """KiCad 9 leaves a number that two sheets have, and the newer ones give the second sheet another one."""
    root = tiny / "tiny.kicad_sch"
    root.write_text(root.read_text(encoding="utf-8").replace('(page "2")', '(page "1")'), encoding="utf-8")
    assert [s.page for s in review.make(project.find(tiny), KiCad(major=major)).schematic.sheets] == pages


@pytest.mark.parametrize("job, what", [("layers", "the board"), ("sheets", "the schematic")])
def test_what_KiCad_cannot_draw_is_drawn_simplified_and_said(tiny, job, what):
    r = review.make(project.find(tiny), KiCad({job: "it ran out of ink"}), draw=True)
    simple = {"layers": all(p.get("simple") for p in r.pictures["layers"].values()),
              "sheets": all(p.get("simple") for p in r.pictures["sheets"])}
    assert simple.pop(job) and not any(simple.values()) and r.pictures["by"] == "simple"
    assert what in said(r) and "it ran out of ink" in said(r) and "simplified" in said(r)
    assert r.result == "pass"                   # a picture is no check


def test_one_damaged_drawing_does_not_spoil_the_others(tiny):
    r = review.make(project.find(tiny), KiCad(damaged=["B.Cu"]), draw=True)
    assert [name for name, p in r.pictures["layers"].items() if p.get("simple")] == ["B.Cu"] and "the layer B.Cu" in said(r)


def test_a_drawing_that_shows_the_folders_of_this_computer_is_named(tiny, monkeypatch):
    """The page may be given to others, and KiCad draws the whole path for the variable ${FILEPATH}."""
    pro = project.find(tiny.rename(tiny.with_name("a & b")))
    text = f"{pro.folder}{os.sep}x".replace("&", "&amp;")
    monkeypatch.setitem(globals(), "SVG", SVG.replace("</g>", f"<desc>{text}</desc></g>"))
    drawn = said(review.make(pro, KiCad(empty=["B.Cu"]), draw=True))
    assert all(f"{name} shows the folders of this computer" in drawn for name in ("the layer F.Cu", "the sheet /Light/"))
    assert "B.Cu" not in drawn


@pytest.mark.parametrize("name, old, what", [("tiny.kicad_pcb", '"Tiny A"', "the board"),
                                             ("light.kicad_sch", '"LED_A"', "the schematic")])
def test_a_drawing_that_can_show_the_folders_of_this_computer_is_named(tiny, name, old, what):
    """KiCad breaks a text in a box at a space, and draws one in an outline font on a board only as shapes."""
    text = (tiny / name).read_text(encoding="utf-8")
    (tiny / name).write_text(text.replace(old, '"${FILEPATH}"', 1), encoding="utf-8")
    drawn = said(review.make(project.find(tiny), KiCad(), draw=True))
    assert f"{what} can show the folders of this computer, because a text in {name} has the variable" in drawn


def test_signs_that_xml_does_not_allow_spoil_no_drawing(tiny, monkeypatch):
    """Nor does half of a letter, as some programs write it."""
    monkeypatch.setitem(globals(), "SVG", SVG.replace("</g>", "<desc>1k\x0b \udced</desc></g>"))
    assert review.make(project.find(tiny), KiCad(), draw=True).pictures["by"] == "kicad"


def test_a_layer_with_nothing_on_it_has_its_colour_too(tiny):
    made = review.make(project.find(tiny), KiCad(empty=["B.Cu"]), draw=True).pictures["layers"]["B.Cu"]
    assert not made["runs"] and not made.get("simple") and made["color"] == simple.LAYERS["B.Cu"]


def test_a_sheet_whose_drawing_is_not_sure(tiny):
    r = review.make(project.find(tiny), KiCad(unsure=["/Light/"]), draw=True)
    assert [bool(p.get("simple")) for p in r.pictures["sheets"]] == [False, True] and "the sheet /Light/" in said(r)


@pytest.mark.parametrize("kicad", [KiCad({"glb": "it cannot load a model"}), KiCad(body=b"no model at all")])
def test_a_board_without_its_3D_models(tiny, kicad):
    r = review.make(project.find(tiny), kicad, draw=True)
    assert r.pictures["solid"] is None and "3D view" in said(r) and r.pictures["by"] == "kicad"


def test_without_KiCad_all_is_drawn_here(tiny):
    r = review.make(project.find(tiny), None, draw=True)
    assert r.pictures["by"] == "simple" and r.pictures["solid"] is None and r.result == "unchecked"
    assert all(p["simple"] for p in (*r.pictures["layers"].values(), *r.pictures["sheets"])) and not r.project.warnings


# ---------------------------------------------------------------- design variants
def vary(folder, ref, name, change="(dnp yes)"):
    """Let a part be another one in a design variant, as KiCad 10 writes it."""
    sheet, old = folder / "light.kicad_sch", f'(reference "{ref}") (unit 1)'
    whole = sheet.read_text(encoding="utf-8")
    assert whole.count(old) == 1
    sheet.write_text(whole.replace(old, f'{old} (variant (name "{name}") {change})'), encoding="utf-8")


def test_a_variant_that_the_design_does_not_have(tiny):
    with pytest.raises(ReviewError, match=r"no variant Cheap \(its variants: none\)"):
        review.make(project.find(tiny), KiCad(), variant="Cheap")


def test_a_variant_changes_what_is_fitted(tiny):
    """The resistor is another part in one variant, and the LED is not fitted there."""
    other = {"Value": "4k7", "MPN": "CHEAP-R", "Footprint": "R:R_0402", "Datasheet": "r.pdf", "Description": "Cheap"}
    vary(tiny, "R1", "Cheap", " ".join(f'(field (name "{k}") (value "{v}"))' for k, v in other.items()))
    vary(tiny, "D1", "Cheap")
    parts = {}
    for variant in "", "Cheap":
        asked = KiCad()
        r = review.make(project.find(tiny), asked, variant=variant, draw=True)
        parts[variant] = {p.ref: p for p in r.parts}
        assert r.variant == variant and [dict(asked.asked)[x] for x in ("layers", "sheets", "glb")] == [variant] * 3
    assert not parts[""]["D1"].dnp and parts["Cheap"]["D1"].dnp and parts[""]["J1"] == parts["Cheap"]["J1"]
    usual, r1 = parts[""]["R1"], parts["Cheap"]["R1"]
    its = {"Value": r1.value, "Footprint": r1.lib, "Datasheet": r1.datasheet, "Description": r1.description, **r1.fields}
    assert its == {**usual.fields, **other} and not r1.dnp and usual.value != "4k7" and usual.lib != "R:R_0402"
    with pytest.raises(ReviewError, match=r"no variant cheap \(its variants: Cheap\)"):
        review.make(project.find(tiny), KiCad(), variant="cheap")


def test_the_variants_that_were_not_looked_at_are_named(tiny):
    assert "Design variants" not in lines(review.make(project.find(tiny), KiCad()))
    vary(tiny, "R1", "Cheap")
    vary(tiny, "D1", "Low cost")
    for variant, words in (
            ("", 'this is the default one. Not looked at: Cheap (--variant Cheap), Low cost (--variant "Low cost")'),
            ("Cheap", 'this is Cheap. Not looked at: the default one, Low cost (--variant "Low cost")')):
        r = review.make(project.find(tiny), KiCad(), variant=variant)
        assert lines(r)["Design variants"] == ("skipped", False) and text(r, "Design variants") == words
        assert r.result == "pass"


@pytest.mark.parametrize("major, drc", [(10, ""), (11, "Cheap")])
def test_which_variant_KiCad_has_checked(tiny, major, drc):
    """KiCad 11 can check the design rules for a variant, no KiCad the electrical ones: what was checked is said."""
    vary(tiny, "R1", "Cheap")
    asked, rows = KiCad(major=major), (review.ERC, review.DRC, review.PARITY)
    r = review.make(project.find(tiny), asked, variant="Cheap")
    assert dict(asked.asked)["drc"] == drc
    assert text(r, review.ERC) == "KiCad 10.0.9, run for the default variant: no violations"
    assert ["the default variant" in text(r, x) for x in rows] == [True, not drc, not drc]
    r = review.make(project.find(tiny), KiCad(major=major))
    assert not any("the default variant" in text(r, x) for x in rows)


def test_the_studies_are_about_the_default_variant(tiny):
    """kicad-physics and kicad-spice know no others, and a circuit that passed can have other values in one of them."""
    vary(tiny, "R1", "Cheap")
    (tiny / "tiny.physics.toml").write_text("", encoding="utf-8")
    said = [text(review.make(project.find(tiny), KiCad(), variant=x), "Design variants") for x in ("", "Cheap")]
    assert said == ["this is the default one. Not looked at: Cheap (--variant Cheap)",
                    "this is Cheap. Not looked at: the default one. The studies are about the default one"]
