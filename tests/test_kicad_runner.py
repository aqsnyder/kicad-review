"""Finding KiCad, and working with what it says and writes. A function stands in for kicad-cli here. It does what KiCad
9, 10 and 11 do; that they still do it is looked at in test_pictures_kicad.py."""
import errno
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import link

from kicad_review import kicad, model
from kicad_review.errors import ReviewError


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """fake(does) is a KiCad with a project x. For every command line, does(args, out, file) gives the exit code, or
    that and what KiCad prints and what it prints as an error. out: where the command writes to. file: the project's."""
    (tmp_path / "project").mkdir()
    for name in ("x.kicad_pcb", "x.kicad_sch"):
        (tmp_path / "project" / name).write_text("(x)", encoding="utf-8")

    def make(does=None, version="10.0.9"):
        calls = []

        def run(args, limit):
            _, *args = args
            if args == ["version"]:
                return subprocess.CompletedProcess(args, 0, version + "\n", "")
            calls.append(args)
            done = does(args, Path(args[args.index("-o") + 1]), Path(args[-1]))
            code, said, complained = done if isinstance(done, tuple) else (done, "", "")
            return subprocess.CompletedProcess(args, code, said, complained)

        monkeypatch.setattr(kicad, "_run", run)
        k = kicad.KiCad("kicad-cli")
        k.calls, k.board, k.root = calls, tmp_path / "project" / "x.kicad_pcb", tmp_path / "project" / "x.kicad_sch"
        return k
    return make


def after(args, option):
    return args[args.index(option) + 1]


# ---------------------------------------------------------------- finding it
@pytest.fixture
def installs(monkeypatch, tmp_path):
    """installs({folder: version}) puts a kicad-cli into each folder. No other one is found in this test."""
    versions = {}

    def run(args, limit):
        return subprocess.CompletedProcess(args, 0, versions[Path(args[0]).parent] + "\n", "")

    def make(some):
        for folder, version in some.items():
            (tmp_path / folder).mkdir(parents=True)
            for name in ("kicad-cli", "kicad-cli.exe"):
                (tmp_path / folder / name).touch(mode=0o755)
            versions[tmp_path / folder] = version
        return tmp_path

    monkeypatch.setattr(kicad, "_run", run)
    monkeypatch.setattr(kicad, "_installed", list)
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    monkeypatch.delenv("KICAD_CLI", raising=False)
    return make


def test_the_command_line_comes_before_the_setting_and_the_setting_before_the_path(installs, monkeypatch):
    at = installs({"path": "9.0.1", "setting": "9.0.2", "option": "9.0.3"})
    assert kicad.find() is None
    monkeypatch.setenv("PATH", str(at / "path"))
    assert kicad.find().version == "9.0.1"
    monkeypatch.setenv("KICAD_CLI", str(at / "setting" / "kicad-cli.exe"))
    assert kicad.find().version == "9.0.2"
    found = kicad.find(str(at / "option" / "kicad-cli.exe"))
    assert (found.version, found.major, found.exe) == ("9.0.3", 9, at / "option" / "kicad-cli.exe")


def test_a_program_can_be_named_by_its_name(installs, monkeypatch):
    at = installs({"path": "10.0.9"})
    monkeypatch.setenv("PATH", str(at / "path"))
    monkeypatch.setenv("KICAD_CLI", "kicad-cli.exe")
    assert kicad.find().exe.parent == at / "path"


@pytest.mark.parametrize("option, setting, message", [
    ("no-such-kicad", "", "--kicad-cli names no-such-kicad, and there is no such program"),
    ("", "no-such-kicad", "the setting KICAD_CLI names no-such-kicad, and there is no such program")])
def test_a_program_that_is_not_there_is_an_error_even_if_another_is(installs, monkeypatch, option, setting, message):
    monkeypatch.setenv("PATH", str(installs({"path": "10.0.9"}) / "path"))
    monkeypatch.setenv("KICAD_CLI", setting)
    with pytest.raises(ReviewError, match=f"^{message}$"):
        kicad.find(option)


def test_a_program_in_the_current_folder_is_only_taken_if_it_is_named_with_its_path(installs, monkeypatch):
    """Windows finds it there, and the folder may be a project from anybody."""
    monkeypatch.chdir(installs({"project": "10.0.9"}) / "project")
    monkeypatch.setenv("PATH", "." if os.name != "nt" else "")
    assert kicad.find() is None
    assert kicad.find(os.path.join(".", "kicad-cli.exe")).version == "10.0.9"


def test_an_old_kicad_on_the_path_does_not_hide_a_newer_one(installs, monkeypatch):
    at = installs({"path": "8.0.4", "new": "10.0.9"})
    monkeypatch.setenv("PATH", str(at / "path"))
    with pytest.raises(ReviewError, match="is KiCad 8.0.4, which is too old: KiCad 9, 10 or 11 is needed"):
        kicad.find()
    monkeypatch.setattr(kicad, "_installed", lambda: [at / "new" / "kicad-cli.exe"])
    assert kicad.find().version == "10.0.9"


def test_on_windows_the_newest_install_comes_first(monkeypatch, tmp_path):
    for folder in ("all/KiCad/9.0", "all/KiCad/10.0", "mine/Programs/KiCad/11.0", "mine/Programs/KiCad/8.0"):
        (tmp_path / folder / "bin").mkdir(parents=True)
        (tmp_path / folder / "bin" / "kicad-cli.exe").touch()
    (tmp_path / "all" / "KiCad" / "12.0").mkdir()               # taken off again, but for its folder
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "all"))
    monkeypatch.setenv("ProgramW6432", str(tmp_path / "all"))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "mine"))
    assert [f.parts[-3] for f in kicad._installed()] == ["11.0", "10.0", "9.0", "8.0"]


def test_a_program_that_is_not_kicad_is_named(monkeypatch):
    monkeypatch.setattr(kicad, "_run", lambda args, limit: subprocess.CompletedProcess(args, 0, "hello\n", ""))
    with pytest.raises(ReviewError, match="^other does not work as KiCad's kicad-cli: hello$"):
        kicad.KiCad("other")


def test_the_version_is_found_behind_other_words(fake):
    assert fake(version="Warning: no display\n11.0.0-rc1").version == "11.0.0-rc1"


# ---------------------------------------------------------------- one call
def test_a_real_program_gets_no_keyboard_and_prints_any_letters(fake, monkeypatch):
    k = fake()
    monkeypatch.undo()
    k.exe = sys.executable
    run = k._call(["-c", r"import sys; sys.stdout.buffer.write(b'\xc2\xb5m \xff'); input()"], "Python")
    assert run.stdout == "µm \ufffd" and run.returncode == 1 and "EOFError" in run.stderr
    k.exe = "no-such-program"
    with pytest.raises(ReviewError, match="^no-such-program cannot be run: "):
        k._call([], "")


def test_the_time_limit_stops_kicad(fake, monkeypatch):
    k = fake()
    monkeypatch.undo()
    k.exe, k.limit, started = sys.executable, 0.5, time.time()
    with pytest.raises(ReviewError, match="^KiCad was stopped after 0.5 seconds. The setting KICAD_REVIEW_TIMEOUT "):
        k._call(["-c", "import time; time.sleep(30)"], "KiCad")
    assert time.time() - started < 20


def test_the_time_limit_is_a_setting(fake, monkeypatch):
    assert fake().limit == 600
    monkeypatch.setenv("KICAD_REVIEW_TIMEOUT", "90")
    assert fake().limit == 90
    for wrong in ("ten", "0", "-5", "nan", "inf"):
        monkeypatch.setenv("KICAD_REVIEW_TIMEOUT", wrong)
        with pytest.raises(ReviewError, match=f"^the setting KICAD_REVIEW_TIMEOUT is the time .*, not {wrong}$"):
            fake()


def test_a_failure_says_what_kicad_said_without_folders(fake):
    k = fake(lambda args, out, file: (3, "Loading\n", (
        f"12:01:59: Warning: no font\n\nFailed to load board: Expecting ''('' in '{file}', line 3, offset 1.\n"
        f"See {out.parent / 'log'} or /usr/share/kicad/help.txt\n")))
    with pytest.raises(ReviewError) as e:
        k.drc(k.board)
    folder = Path(after(k.calls[0], "-o")).parent.name
    assert str(e.value) == ("KiCad 10.0.9 (pcb drc x.kicad_pcb) failed: Warning: no font Failed to load board: "
                            f"Expecting '(' in 'x.kicad_pcb', line 3, offset 1. See {folder}/log or help.txt")


def test_a_file_that_kicad_cannot_load_may_be_damaged_or_too_new(fake):
    k = fake(lambda *_: (3, "", "Failed to load schematic\n"))
    with pytest.raises(ReviewError, match="load schematic: the file is damaged, or a newer KiCad has saved it$"):
        k.erc(k.root)


def test_a_file_that_is_not_there(fake, tmp_path):
    k = fake()
    for work in (lambda: k.erc("gone.kicad_sch"), lambda: k.glb("gone.kicad_pcb", tmp_path / "x.glb")):
        with pytest.raises(ReviewError, match="^gone.kicad_... does not exist$"):
            work()
    assert not k.calls


@pytest.mark.parametrize("code", [139, -11, 3221225477])
def test_a_crash_is_called_one(fake, code):
    k = fake(lambda *_: code)
    with pytest.raises(ReviewError, match=re.escape(f"KiCad 10.0.9 (sch erc x.kicad_sch) crashed (exit code {code})")):
        k.erc(k.root)


@pytest.mark.parametrize("does", [lambda *_: 0, lambda args, out, file: out.touch() or 0])
def test_a_command_that_writes_nothing_has_failed(fake, does):
    k = fake(does)
    old = k.board.parent / "old.glb"
    old.write_bytes(b"old")
    for work in (lambda: k.netlist(k.root), lambda: k.glb(k.board, old)):
        with pytest.raises(ReviewError, match="^KiCad says that it is done with x.kicad_..., but it has written not"):
            work()
    assert not old.exists() or not old.read_bytes()                 # an old file must not pass as the new one


# ---------------------------------------------------------------- the project stays as it is
def writes_settings(code=0, meet=None):
    """KiCad 10 and 11 write the view settings with every command. A crash leaves KiCad's lock behind."""
    def does(args, out, file):
        file.with_suffix(".kicad_prl").write_text(f"new, by {args[0]}", encoding="utf-8")
        if code:
            file.with_name(f"~{file.stem}.kicad_pro.lck").touch()
        if meet:
            meet.wait(10)
        out.write_text("{}", encoding="utf-8")
        return code
    return does


@pytest.mark.parametrize("before", [None, b"old\r\n"])
def test_the_view_settings_are_put_back_when_the_last_run_is_over(fake, monkeypatch, before):
    monkeypatch.setattr(kicad, "TAKE_TURNS", False)
    k = fake(writes_settings(meet=threading.Barrier(2)))            # both runs are at work at the same time
    settings = k.root.with_suffix(".kicad_prl")
    if before:
        settings.write_bytes(before)
    assert kicad.together([lambda: k.erc(k.root), lambda: k.netlist(k.root)]) == [{}, "{}"]
    assert (settings.read_bytes() if settings.exists() else None) == before
    assert not kicad._projects


def test_on_windows_only_one_kicad_at_a_time_reads_the_schematic(fake, monkeypatch):
    """If two do so at once there, one of them can miss a sheet, and it does not say so."""
    monkeypatch.setattr(kicad, "TAKE_TURNS", True)
    at_work, most = [], []

    def does(args, out, file):
        at_work.append(args)
        most.append(len(at_work))
        time.sleep(0.02)
        at_work.remove(args)
        return checks(*FOUND)(args, out, file)

    k = fake(does)
    kicad.together([lambda: k.drc(k.board), lambda: k.erc(k.root), lambda: k.netlist(k.root)])
    assert most == [1, 1, 1]


def test_a_board_without_a_schematic_waits_for_nobody(fake, monkeypatch):
    monkeypatch.setattr(kicad, "TAKE_TURNS", True)
    k = fake(writes_settings(meet=threading.Barrier(2)))
    board = k.board.with_name("alone.kicad_pcb")
    board.touch()
    assert kicad.together([lambda: k.erc(k.root), lambda: k.drc(board)]) == [{}, {"variant": ""}]


def test_where_nothing_can_be_written_there_is_nothing_to_put_back(fake, monkeypatch):
    def refuse(*_, **__):
        raise OSError(errno.EROFS, "Read-only file system")

    k = fake(checks())
    for name in ("unlink", "write_bytes"):
        monkeypatch.setattr(Path, name, refuse)
    assert k.erc(k.root) == {}


@pytest.mark.parametrize("name", ["x.kicad_prl", "~x.kicad_pro.lck"])
def test_kicad_is_not_run_where_it_would_write_to_the_place_that_a_link_leads_to(fake, tmp_path, name):
    k = fake(checks())
    link(k.root.with_name(name), tmp_path / "outside")
    with pytest.raises(ReviewError, match=f"{name} in the project is a link to another place. Take the link away$"):
        k.erc(k.root)
    assert not k.calls


@pytest.mark.parametrize("open_in_kicad", [False, True])
def test_after_a_crash_only_our_own_lock_is_taken_away(fake, open_in_kicad):
    k = fake(writes_settings(code=139))
    lock = k.root.with_name("~x.kicad_pro.lck")
    if open_in_kicad:
        lock.touch()
    with pytest.raises(ReviewError, match="crashed"):
        k.erc(k.root)
    assert lock.exists() == open_in_kicad and not k.root.with_suffix(".kicad_prl").exists()


# ---------------------------------------------------------------- layers and sheets
TITLES = {"F.Cu": "GND/top", "In1.Cu": "same", "In2.Cu": "same", "In3.Cu": "Power", "In4.Cu": "POWER", "In5.Cu": "x?y",
          "In6.Cu": "x.y", "In7.Cu": "Ä 100%", "B.Cu": "B.Cu", "F.SilkS": "F.Silkscreen", "User.1": "it's"}


def draws_layers(titles, says="Plotted to '{}'.\n", one_case=False):
    """KiCad's way: files named after the titles, the later over the earlier one, not a word about unknown layers.
    one_case: on a disk that takes "a" and "A" as one name."""
    def does(args, out, file):
        said = ""
        for layer in after(args, "-l").split(","):
            if layer in titles:
                to = out
                if "--mode-multi" in args:
                    to = out / f"{file.stem}-{re.sub(r'[/:*?<>|%.]', '_', titles[layer])}.svg"
                    alike = [f for f in out.iterdir() if f.name.lower() == to.name.lower()] if one_case else []
                    (alike or [to])[0].write_text(layer, encoding="utf-8")
                else:
                    to.write_text(layer, encoding="utf-8")
                said += says.format(to)
        return 0, said + "Done.\n", ""
    return does


@pytest.mark.parametrize("one_case", [False, True])
@pytest.mark.parametrize("says", ["Plotted to '{}'.\n", "Geplottet nach „{}“.\n", "nothing\n"])
def test_every_layer_gets_its_own_drawing_whatever_its_title_is(fake, tmp_path, says, one_case):
    k = fake(draws_layers(TITLES, says, one_case))
    found = k.layers(k.board, list(TITLES), tmp_path / "out")
    assert {name: file.read_text(encoding="utf-8") for name, file in found.items()} == {name: name for name in TITLES}
    again = {after(args, "-l") for args in k.calls[1:]}
    if says != "nothing\n":                                         # only what cannot be told apart is drawn again
        assert again == {"In1.Cu", "In2.Cu", "In5.Cu", "In6.Cu"} | (
            {"In3.Cu", "In4.Cu"} if one_case or tmp_path.with_name(tmp_path.name.upper()).exists() else set())


def test_a_layer_that_kicad_does_not_draw_is_an_error(fake, tmp_path):
    k = fake(draws_layers({"F.Cu": "F.Cu"}))
    with pytest.raises(ReviewError, match="^KiCad 10.0.9 drew nothing for the layer User.9 of x.kicad_pcb$"):
        k.layers(k.board, ["F.Cu", "User.9"], tmp_path / "out")


def draws_sheets(drawings):
    """drawings: {name: (file, path) in KiCad's title block, or None if the project's own one does not say them}"""
    def does(args, out, file):
        for name, title in drawings.items():
            text = "<text>File: {}</text> <text>Sheet: {}</text>".format(*title) if title else "<text>Page 3</text>"
            (out / f"{name}.svg").write_text(f"<svg> {text} <text>File: box.kicad_sch</text> </svg>", encoding="utf-8")
        return 0
    return does


def schematic(k, *sheets):
    """A model of (name, path, file, number of the sheet above)."""
    return model.Schematic(k.root, [model.Sheet(name, path, file=file, up=up) for name, path, file, up in sheets])


def test_the_title_block_says_which_sheet_a_drawing_shows(fake, tmp_path):
    k = fake(draws_sheets({
        "x": ("x.kicad_sch", "/"), "x-A-B": ("a.kicad_sch", "/A-B/"), "x-A-B-C": ("c.kicad_sch", "/A-B/C/"),
        "x-two": ("two.kicad_sch", "/two/"), "x-a{slash}b": ("ab.kicad_sch", "/a&amp;/b/"),
        "x-pad": ("pad.kicad_sch", "/pad/"), "x-In 1": ("in.kicad_sch", "/In 1/"), "x-top": ("x.kicad_sch", "/top/")}))
    s = schematic(k, ("x", "/", "x.kicad_sch", -1), ("A-B", "/A-B/", "sub/a.kicad_sch", 0),
                  ("C", "/A-B/C/", "c.kicad_sch", 1), ("B-C", "/A/B-C/", "bc.kicad_sch", 0),    # C was drawn over it
                  ("two", "/two/", "two.kicad_sch", 0), ("two", "/two/", "two.kicad_sch", 0),   # nobody can tell
                  ("a&/b", "/a&/b/", "ab.kicad_sch", 0), (" pad ", "/ pad /", "pad.kicad_sch", 0),
                  ("In 1", "/In 1/", "in.kicad_sch", 0),
                  ("top", "/top/", "top.kicad_sch", -1))        # KiCad 10 can draw the root sheet instead of such a one
    assert k.sheets(k.root, tmp_path / "out")["x-A-B"].name == "x-A-B.svg"
    assert [k.sheet_file(s, sheet) for sheet in s.sheets] == [
        "x", "x-A-B", "x-A-B-C", "", "", "", "x-a{slash}b", "x-pad", "x-In 1", ""]


def test_half_a_letter_in_a_sheet_does_not_keep_its_drawing_from_being_read(fake, tmp_path):
    def does(args, out, file):
        return (out / "x.svg").write_bytes(b"<text>File: x.kicad_sch</text><text>Sheet: /</text><text>\xed</text>") and 0

    k = fake(does)
    k.sheets(k.root, tmp_path / "out")
    assert k.sheet_file(schematic(k, ("x", "/", "x.kicad_sch", -1)), model.Sheet("x", "/", file="x.kicad_sch")) == "x"


def test_without_kicads_title_block_the_name_of_the_drawing_counts(fake, tmp_path):
    k = fake(draws_sheets(dict.fromkeys(["x", "x-A-B", "x-A-B-C", "second", "second-a{slash}b", "x- pad ", "x-two",
                                         "x-t", "x- t"])))
    s = schematic(k, ("x", "/", "x.kicad_sch", -1), ("A-B", "/A-B/", "a.kicad_sch", 0),
                  ("C", "/A-B/C/", "c.kicad_sch", 1), ("A", "/A/", "a.kicad_sch", 0),
                  ("B-C", "/A/B-C/", "bc.kicad_sch", 3),                                        # the same name as C
                  ("Top 2", "/Top 2/", "sub/second.kicad_sch", -1), ("a/b", "/Top 2/a/b/", "ab.kicad_sch", 5),
                  ("pad", "/pad/", "pad.kicad_sch", 0), ("t", "/t/", "t.kicad_sch", 0),
                  ("two", "/two/", "2.kicad_sch", 0), ("TWO", "/TWO/", "3.kicad_sch", 0))       # one file on Windows
    k.sheets(k.root, tmp_path / "out")
    assert [k.sheet_file(s, sheet) for sheet in s.sheets] == [
        "x", "x-A-B", "", "", "", "second", "second-a{slash}b", "x- pad ", "", "", ""]


def test_without_a_drawing_there_is_an_error_and_no_sheet_has_one(fake, tmp_path):
    k = fake(draws_sheets({}))
    s = schematic(k, ("x", "/", "x.kicad_sch", -1))
    with pytest.raises(ReviewError, match="^KiCad 10.0.9 drew no sheet of x.kicad_sch$"):
        k.sheets(k.root, tmp_path / "out")
    assert k.sheet_file(s, s.sheets[0]) == ""


def test_a_variant_is_drawn_by_kicad_10_and_newer(fake, tmp_path):
    k = fake(draws_sheets({"x": None}))
    k.sheets(k.root, tmp_path / "out", "Lite")
    assert after(k.calls[0], "--variant") == "Lite"
    k = fake(version="9.0.9")
    with pytest.raises(ReviewError, match="^KiCad 9.0.9 knows no design variants, KiCad 10 and newer do$"):
        k.sheets(k.root, tmp_path / "out", "Lite")


# ---------------------------------------------------------------- reports
def checks(*printed, report="{}"):
    def does(args, out, file):
        out.write_text(report, encoding="utf-8")
        return 0, "\n".join(printed).format(out=out), ""
    return does


FOUND = ("Found 2 violations", "Found 0 unconnected items", "Found 1 schematic parity issues",
         "Saved DRC Report to {out}")


def test_a_board_is_compared_with_the_schematic_beside_it(fake):
    k = fake(checks(*FOUND, report='{"violations": [{}]}'))
    assert k.drc(k.board) == {"violations": [{}], "variant": ""}
    assert {"--schematic-parity", "--severity-all"} < set(k.calls[0]) and after(k.calls[0], "--units") == "mm"
    k.root.unlink()
    k.drc(k.board)
    assert "--schematic-parity" not in k.calls[1]


@pytest.mark.parametrize("name", ["abcdefgh", "abcd1fgh", "1bc2e33h"])
def test_a_board_is_compared_whatever_the_folder_of_the_report_is_called(fake, name):
    k = fake(checks(*FOUND[:3], f"Saved DRC Report to /tmp/kicad-review-{name}/out"))
    assert k.drc(k.board) == {"variant": ""}
    with pytest.raises(ReviewError, match="could not compare"):
        fake(checks(*FOUND[:2], f"Saved DRC Report to /tmp/kicad-review-{name}/out")).drc(k.board)


def test_a_board_is_checked_in_a_design_variant_if_kicad_and_the_board_know_it(fake):
    """KiCad 10 always checks the default one. KiCad 11 gives up if the board was not updated since the variant was drawn."""
    def does(args, out, file):
        if "--variant" in args and after(args, "--variant") != "Cheap":
            return 1, "", "The board has no variant named 'New'."
        return checks(*FOUND)(args, out, file)
    k = fake(does, version="11.0.0-rc1")
    assert k.drc(k.board, "Cheap")["variant"] == "Cheap" and after(k.calls[0], "--variant") == "Cheap"
    assert k.drc(k.board, "New")["variant"] == "" and "--variant" not in k.calls[2]
    k = fake(does)
    assert k.drc(k.board, "Cheap")["variant"] == "" and "--variant" not in k.calls[0]


def test_a_comparison_that_kicad_left_out_is_an_error(fake):
    """KiCad 10 and 11 end with exit code 0 then, and their report holds no difference."""
    k = fake(checks("22:50:18: Warning: 1 font is missing", *FOUND[:2], FOUND[3]))
    with pytest.raises(ReviewError, match="^KiCad 10.0.9 could not compare x.kicad_pcb with its schematic: "):
        k.drc(k.board)


def test_the_folder_of_the_project_is_not_in_a_report(fake, tmp_path):
    """KiCad writes the whole path for the variable ${FILEPATH} in a text, and in a label, so in the name of a net too."""
    path = tmp_path / "project" / "x.kicad_sch"
    k = fake(checks(report=json.dumps({"text": f"See {path}", "net": f"/{path.as_posix().replace('/', '{slash}')}"})))
    assert k.erc(k.root)["text"] == "See x.kicad_sch"
    if os.sep == "/":                                                           # how KiCad names it on Windows is not known
        assert k.erc(k.root)["net"] == "/x.kicad_sch"


def test_half_a_letter_in_a_report_is_no_reason_to_stop(fake):
    k = fake(lambda args, out, file: out.write_bytes(b'{"text": "1k \xed"}') and 0)
    assert k.erc(k.root) == {"text": "1k \ufffd"}


def test_a_report_that_is_no_json_is_an_error(fake):
    k = fake(checks(report="{"))
    with pytest.raises(ReviewError, match="^KiCad's report cannot be read: "):
        k.erc(k.root)


# ---------------------------------------------------------------- custom rules
@pytest.mark.parametrize("found, read", [(["Assertion failure (rule 'kicad-review-trial')"], True),
                                         (["Text 'trial' is too thin"], False), ([], False)])
def test_rules_were_read_to_the_end_if_kicad_finds_what_breaks_the_last_one(fake, found, read):
    seen = []

    def does(args, out, file):
        seen.append((file, file.read_text(encoding="utf-8"), file.with_suffix(".kicad_dru").read_bytes()))
        out.write_text(json.dumps({"violations": [{"description": text} for text in found]}), encoding="utf-8")
        return 0
    k = fake(does)
    layers = '(layers\n\t\t(0 "F.Cu" signal "TOP (parts)")\n\t\t(2 "B.Cu" signal)\n\t)'
    k.board.write_text(f'(kicad_pcb (version 20221018)\n\t(paper "A4")\n\t{layers}\n'
                       '\t(footprint "a" (pad "1" smd rect (layers "B.Cu" "B.Mask"))))', encoding="utf-8")
    rules = k.board.with_suffix(".kicad_dru")
    rules.write_bytes(b"(version 1)\r\n# \xb5m, as an old editor writes it")
    assert k.reads_rules(rules) is read
    (file, board, both), = seen
    assert "(version 20221018)" in board and layers in board and '(at 100 100) (layer "F.Cu")' in board
    assert both.startswith(rules.read_bytes() + b'\n(rule "kicad-review-trial" ')
    assert file.name == "x.kicad_pcb" and file.parent != k.board.parent and not file.parent.exists()


def test_rules_without_a_board_that_can_be_read(fake):
    k = fake()
    rules = k.board.with_suffix(".kicad_dru")
    with pytest.raises(ReviewError, match="^x.kicad_dru does not exist$"):
        k.reads_rules(rules)
    rules.touch()
    with pytest.raises(ReviewError, match="^x.kicad_pcb has no list of its layers$"):
        k.reads_rules(rules)
    k.board.unlink()
    with pytest.raises(ReviewError, match="^x.kicad_pcb does not exist$"):
        k.reads_rules(rules)


# ---------------------------------------------------------------- 3D models
MODELS = {                                                          # what the board names, and what KiCad is asked for
    "${KICAD6_3DMODEL_DIR}/R.3dshapes/R 0402.wrl": "${KICAD6_3DMODEL_DIR}/R.3dshapes/R 0402.step",
    "$(KISYS3DMOD)/R.WRL": "$(KISYS3DMOD)/R.step",
    ":KICAD6_3DMODEL_DIR:R.3dshapes/R.wrl": ":KICAD6_3DMODEL_DIR:R.3dshapes/R.step",
    "R.3dshapes/R.wrl": "R.3dshapes/R.step",                        # no file of the project, so of the library
    "own/a.wrl": "${KIPRJMOD}/own/a.wrl",                           # a file of the project
    **{name: name for name in ("${KIPRJMOD}/own/a.wrl", "${MINE}/a.wrl", "../3d/a.wrl", "/shared/a.wrl",
                               "C:/shared/a.wrl", "kicad-embed://a.wrl", "${KICAD10_3DMODEL_DIR}/a.stp")}}


@pytest.fixture
def names_models(fake):
    """names_models(names, version, code of the first run) is a KiCad whose board names these 3D models. It keeps what
    it is asked to export: seen = [(board, names of the models, text variables, has it a table of footprints)]"""
    def make(names, version="10.0.9", code=0):
        def does(args, out, file):
            settings, table = file.with_suffix(".kicad_pro"), file.with_name("fp-lib-table")
            k.seen.append((file, re.findall(r'\(model "?([^"\n]+?)"?\n', file.read_text(encoding="utf-8")),
                           json.loads(settings.read_bytes())["text_variables"], table.is_file()))
            out.write_bytes(b"glTF")
            return code if len(k.seen) == 1 else 2                  # 2: some model is missing, and that is no failure
        k = fake(does, version)
        k.seen = []
        (k.board.parent / "own").mkdir()
        (k.board.parent / "own" / "a.wrl").touch()
        k.board.write_text("".join(f'(footprint "µ" (model "{name}"\n(offset (xyz 0 0 0))))' for name in names),
                           encoding="utf-8")
        k.board.with_suffix(".kicad_pro").write_text('{"text_variables": {"MINE": "x"}}', encoding="utf-8-sig")
        k.board.with_name("fp-lib-table").touch()
        return k
    return make


def test_the_models_of_kicads_library_are_asked_for_as_step(names_models, tmp_path):
    k = names_models(MODELS)
    before = k.board.read_bytes()
    assert k.glb(k.board, tmp_path / "x.glb").read_bytes() == b"glTF"
    (file, names, variables, table), = k.seen
    assert names == list(MODELS.values()) and table
    assert variables == {"MINE": "x", "KIPRJMOD": k.board.parent.as_posix()}
    assert file.name == "x.kicad_pcb" and file != k.board and k.board.read_bytes() == before


@pytest.mark.parametrize("names, version", [(MODELS, "9.0.9"), (["${KISYS3DMOD}/a.step", "own/a.step"], "10.0.9")])
def test_a_board_is_exported_as_it_is_if_no_name_must_change(names_models, tmp_path, names, version):
    """The library of KiCad 9 has VRML models, each with a STEP model beside it."""
    k = names_models(names, version)
    k.glb(k.board, tmp_path / "x.glb")
    assert [file for file, *_ in k.seen] == [k.board]


def test_after_a_crash_kicad_is_asked_for_step_models_only(names_models, tmp_path):
    k = names_models(["${KIPRJMOD}/own/a.wrl", "own/a.wrl", "${MINE}/a.WRZ"], "11.0.0", code=139)
    assert k.glb(k.board, tmp_path / "x.glb").read_bytes() == b"glTF"
    assert [names for _, names, *_ in k.seen] == [
        ["${KIPRJMOD}/own/a.wrl", "${KIPRJMOD}/own/a.wrl", "${MINE}/a.WRZ"],
        ["${KIPRJMOD}/own/a.step", "${KIPRJMOD}/own/a.step", "${MINE}/a.step"]]


def test_old_boards_name_models_without_quotes(names_models, tmp_path):
    k = names_models([])
    k.board.write_text("(module R (model ${KISYS3DMOD}/R.wrl\n(at (xyz 0 0 0))))", encoding="utf-8")
    k.glb(k.board, tmp_path / "x.glb")
    assert k.seen[0][1] == ["${KISYS3DMOD}/R.step"]


# ---------------------------------------------------------------- several at once
def test_calls_run_at_the_same_time_and_answer_in_order():
    meet = threading.Barrier(3)
    assert kicad.together([lambda n=n: (meet.wait(10), n)[1] for n in range(6)]) == [0, 1, 2, 3, 4, 5]
    assert kicad.together([]) == []


def test_the_first_error_in_order_is_the_one_that_is_told():
    later = threading.Event()

    def first():
        later.wait(10)
        raise ReviewError("first")

    def second():
        later.set()
        raise ReviewError("second")

    with pytest.raises(ReviewError, match="^first$"):
        kicad.together([first, second])


def test_after_an_error_nothing_new_is_begun():
    begun = []

    def call(n):
        begun.append(n)
        if not n:
            raise ReviewError("no")
        time.sleep(0.01)

    with pytest.raises(ReviewError):
        kicad.together([lambda n=n: call(n) for n in range(200)])
    assert len(begun) < 100
