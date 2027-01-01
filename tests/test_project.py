"""Finding a project and what belongs to it: a review of the wrong board is worse than none."""
import hashlib
import os
import re
import subprocess
from contextlib import nullcontext
from pathlib import Path, PureWindowsPath

import pytest
from conftest import link

from kicad_review import project
from kicad_review.errors import ReviewError


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t", "-c", "commit.gpgsign=false",
                    *args], check=True, capture_output=True)


def files(folder, *names, text="x"):
    for name in names:
        p = folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}" if name.endswith(".kicad_pro") else text, encoding="utf-8")


def names(pro):
    return [p and p.name for p in (pro.pro, pro.board, pro.schematic, pro.rules)]


@pytest.mark.parametrize("target", ["tag.kicad_pro", "tag.kicad_pcb", "tag.kicad_sch", "."])
def test_every_file_of_a_project_names_the_whole_project(tmp_path, target):
    files(tmp_path, "tag.kicad_pro", "tag.kicad_pcb", "tag.kicad_sch", "tag.kicad_dru", "power.kicad_sch")
    pro = project.find(tmp_path / target)
    assert names(pro) == ["tag.kicad_pro", "tag.kicad_pcb", "tag.kicad_sch", "tag.kicad_dru"]
    assert pro.name == "tag" and pro.folder == tmp_path.resolve()
    assert [p.name for p in (pro.notes, pro.record, pro.page)] == ["tag.review.toml", "tag.review", "tag_review.html"]


@pytest.mark.parametrize("variant, own", [("Lite", "tag_Lite"), ('1/2: "cheap"', "tag_1_2_ _cheap_")])
def test_each_design_variant_has_a_page_and_a_record_of_its_own(tmp_path, variant, own):
    """The notes are for all of them."""
    files(tmp_path, "tag.kicad_pcb")
    for target in tmp_path, tmp_path / "tag.kicad_pcb":
        pro = project.find(target, variant)
        assert [p.name for p in (pro.notes, pro.record, pro.page)] == ["tag.review.toml", f"{own}.review",
                                                                      f"{own}_review.html"]


def test_a_board_never_gets_the_sheets_of_the_board_beside_it(tmp_path):
    files(tmp_path, "a.kicad_pcb", "b.kicad_pcb", "b.kicad_sch", "b.kicad_pro")
    assert names(project.find(tmp_path / "a.kicad_pcb")) == [None, "a.kicad_pcb", None, None]


def test_a_name_in_other_letters_means_the_file_as_it_is_called(tmp_path):
    """Windows and macOS find it. Else its record would be out of date for who names the folder."""
    files(tmp_path, "Board.kicad_pcb")
    if not (tmp_path / "bOARD.kicad_pcb").exists():
        pytest.skip("for this disk that is another name")
    assert project.find(tmp_path / "bOARD.kicad_pcb").name == project.find(tmp_path).name == "Board"


def test_the_home_folder_of_nobody_does_not_exist():
    with pytest.raises(ReviewError, match="nobody-here does not exist$"):
        project.find("~nobody-here")


def test_a_folder_with_two_boards_is_refused_with_their_names(tmp_path):
    files(tmp_path, "a.kicad_pcb", "b.kicad_pro", "b.kicad_pcb")
    with pytest.raises(ReviewError, match=r"holds 2 boards or projects.*a\.kicad_pcb, b\.kicad_pro"):
        project.find(tmp_path)


def test_a_repository_with_one_board_is_enough(tmp_path):
    files(tmp_path, "hw/tag/tag.kicad_pro", "hw/tag/tag.kicad_pcb", "hw/tag/_autosave-tag.kicad_pcb", ".git/old.kicad_pcb",
          "hw/tag-backups/tag.kicad_pcb", "README.md")
    assert project.find(tmp_path).board == (tmp_path / "hw" / "tag" / "tag.kicad_pcb").resolve()


def test_two_boards_below_a_folder_are_refused_with_their_places(tmp_path):
    files(tmp_path, "hw/a/a.kicad_pcb", "hw/b/b.kicad_pcb")
    with pytest.raises(ReviewError, match="hw/a/a.kicad_pcb, hw/b/b.kicad_pcb"):
        project.find(tmp_path)


def test_a_sheet_below_the_root_sheet_stands_for_its_project(tmp_path):
    files(tmp_path, "tag.kicad_pro", "tag.kicad_sch", "power.kicad_sch")
    assert project.find(tmp_path / "power.kicad_sch").schematic.name == "tag.kicad_sch"


def test_a_sheet_beside_two_projects_belongs_to_neither(tmp_path):
    files(tmp_path, "a.kicad_pro", "a.kicad_sch", "b.kicad_pro", "b.kicad_sch", "power.kicad_sch")
    assert names(project.find(tmp_path / "power.kicad_sch")) == [None, None, "power.kicad_sch", None]


def test_a_schematic_alone_is_a_project(tmp_path):
    files(tmp_path, "idea.kicad_sch")
    assert names(project.find(tmp_path)) == [None, None, "idea.kicad_sch", None]


@pytest.mark.parametrize("target, words", [
    ("nothing.kicad_pcb", "does not exist"), ("notes.txt", "is not a KiCad project"), ("empty", "there is no KiCad project"),
    ("alone.kicad_pro", "has no board and no schematic")])
def test_what_cannot_be_reviewed(tmp_path, target, words):
    files(tmp_path, "notes.txt", "alone.kicad_pro")
    (tmp_path / "empty").mkdir()
    with pytest.raises(ReviewError, match=words):
        project.find(tmp_path / target)


@pytest.mark.parametrize("name", ["a.kicad_dru", "a.review.toml", "a.physics.toml", "a.spice"])
def test_a_link_to_a_file_that_is_not_there_is_not_passed_over(tmp_path, name):
    """Boards can share their rules in a submodule, and a clone can be without it. KiCad says nothing then."""
    files(tmp_path, "a.kicad_pcb")
    link(tmp_path / name, f"common/{name}")
    with pytest.raises(ReviewError, match=f"^{name} is a link, and there is nothing where it leads to"):
        project.find(tmp_path)
    files(tmp_path, f"common/{name}")
    link(tmp_path / "a.pdf", "plots/a.pdf")             # it is not made yet, and no part of a review
    assert project.find(tmp_path)


@pytest.mark.parametrize("name", [b"Ger\xe4t.kicad_pcb", b"Ger\xe4t/a.kicad_pcb"])
def test_a_name_that_is_not_in_utf_8_is_refused(tmp_path, name):
    """KiCad cannot open such files: it says that they are damaged, and KiCad 10 writes a new one or a folder beside them."""
    try:
        files(tmp_path, os.fsdecode(name))
    except (OSError, UnicodeError) as e:
        pytest.skip(f"no such names on this computer: {e}")
    with pytest.raises(ReviewError, match="^the name Ger\udce4t is not in UTF-8.* rename it$"):
        project.find(tmp_path)


@pytest.mark.parametrize("text", ["{", "[]", '{"text_variables": 3}', "\xff", "[" * 100_000])
def test_a_damaged_project_file(tmp_path, text):
    files(tmp_path, "a.kicad_pcb")
    (tmp_path / "a.kicad_pro").write_bytes(text.encode("latin-1"))
    with pytest.raises(ReviewError, match="a.kicad_pro cannot be read"):
        project.find(tmp_path)


def test_the_variables_of_the_project(tmp_path):
    files(tmp_path, "a.kicad_pcb")
    (tmp_path / "a.kicad_pro").write_text('\ufeff{"text_variables": {"REV": "B", "N": 3}, "erc": {}}', encoding="utf-8")
    assert project.find(tmp_path).variables == {"REV": "B", "N": "3"}


def test_what_is_open_or_unsaved_in_kicad_is_said(tmp_path):
    files(tmp_path, "a.kicad_pcb", "a.kicad_sch")
    assert project.find(tmp_path).warnings == []
    files(tmp_path, "~a.kicad_pcb.lck", "_autosave-a.kicad_sch")
    os.utime(tmp_path / "a.kicad_sch", (1, 1))
    said = project.find(tmp_path / "a.kicad_pcb").warnings
    assert len(said) == 2 and "board is open in KiCad" in said[0]
    assert "changes of the schematic that were never saved" in said[1]
    os.utime(tmp_path / "a.kicad_sch")                                                      # it was saved since
    assert project.find(tmp_path / "a.kicad_pcb").warnings == said[:1]


# ---------------------------------------------------------------- files
def test_what_is_too_large_or_kept_elsewhere_is_not_read(tmp_path):
    (tmp_path / "large").write_bytes(bytes(2_000_001))
    (tmp_path / "away").write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 5\n")
    for name, why in (("large", "^it is larger than 2 MB$"), ("away", "^Git LFS keeps it elsewhere. Check this version")):
        with pytest.raises(OSError) as e:
            project.read_file(tmp_path / name, 2_000_000)
        assert re.search(why, e.value.strerror)
    endless = Path("/proc/self/environ")                    # Linux says that it has no bytes. Others like it never end
    assert not endless.exists() or project.read_file(endless) == b""


def test_files_are_written_whole_and_together_or_not_at_all(tmp_path):
    old, new, wrong = tmp_path / "old", tmp_path / "folder" / "new", tmp_path / "old" / "x"
    files(tmp_path, "old")
    with pytest.raises(OSError):
        project.write_files({old: b"new", wrong: b"a file is no folder"})
    assert [(f.name, f.read_text(encoding="utf-8")) for f in tmp_path.iterdir()] == [("old", "x")]
    project.write_files({old: b"new", new: b"new"})
    assert sorted(f.relative_to(tmp_path).as_posix() for f in tmp_path.rglob("*")) == ["folder", "folder/new", "old"]
    assert old.read_bytes() == new.read_bytes() == b"new" and old.stat().st_mode == new.stat().st_mode


def test_a_disk_that_lets_nobody_change_the_rights_of_a_file_is_written_to(tmp_path, monkeypatch):
    """As a network drive that was mounted for everybody: only root owns its files."""
    def refuse(*_, **__):
        raise PermissionError(1, "Operation not permitted")

    files(tmp_path, "page")
    monkeypatch.setattr(os, "chmod", refuse)
    project.write_files({tmp_path / "page": b"new"})
    assert [(f.name, f.read_bytes()) for f in tmp_path.iterdir()] == [("page", b"new")]


@pytest.mark.parametrize("times", [3, 4])
def test_a_file_that_another_program_has_open_for_a_moment_is_written_after_it(tmp_path, monkeypatch, times):
    """On Windows a virus scanner or a cloud folder does so with a file that has just been written."""
    held, replace = [None] * times, os.replace

    def refuse_at_first(*names):
        if held:
            raise held.pop() or PermissionError(13, "Access is denied")
        replace(*names)

    files(tmp_path, "page")
    monkeypatch.setattr(project, "AGAIN", (0, 0, 0))
    monkeypatch.setattr(os, "replace", refuse_at_first)
    with pytest.raises(PermissionError) if times > 3 else nullcontext():
        project.write_files({tmp_path / "page": b"new"})
    assert [(f.name, f.read_bytes()) for f in tmp_path.iterdir()] == [("page", b"x" if times > 3 else b"new")]


@pytest.mark.parametrize("folder, name, other", [
    ("C:/work", "sheet.kicad_sch", False), ("C:/work", "D:/lib/sheet.kicad_sch", False),
    ("C:/work", "//server/share/sheet.kicad_sch", True), ("C:/work", "//?/UNC/server/share/sheet.kicad_sch", True),
    ("//Server/share/work", "//server/SHARE/sheet.kicad_sch", False), ("//server/share/work", "../x.kicad_sch", False),
    ("//server/share/work", "//other/share/x.kicad_sch", True)])
def test_a_name_on_windows_can_lead_to_another_computer(folder, name, other):
    """Only to ask for such a file sends the name of the user there."""
    folder = PureWindowsPath(folder)
    assert project.foreign(folder / name, folder) is other


# ---------------------------------------------------------------- git
def test_the_state_in_git(tmp_path):
    here = tmp_path / "repository"

    def dirty(*some):
        return project.git(here, some)["dirty"]

    files(here, "a.kicad_pcb", "other.txt", "left out.kicad_dru")
    files(tmp_path, "shared.kicad_sch")
    board = here / "a.kicad_pcb"
    assert project.git(here, [board]) is None
    (here / ".gitignore").write_text("*.kicad_dru", encoding="utf-8")
    git(here, "init", "-q")
    git(here, "add", ".")
    git(here, "commit", "-qm", "one")
    assert len(project.git(here, [board, None])["commit"]) == 40 and dirty(board, None) is False
    (here / "other.txt").write_text("changed", encoding="utf-8")
    assert dirty(board) is False                                        # another file is not part of the review
    assert dirty(board, here / "left out.kicad_dru") and dirty(board, tmp_path / "shared.kicad_sch")
    board.write_text("changed", encoding="utf-8")
    assert dirty(board)


def test_what_is_no_change_for_git(tmp_path):
    """Other line ends, a file that is kept in Git LFS, and one that is a link."""
    files(tmp_path, "a.kicad_pcb", text="one\ntwo\n")
    files(tmp_path, "large.kicad_sch", text="version https://git-lfs.github.com/spec/v1\noid sha256:"
          f"{hashlib.sha256(b'large').hexdigest()}\nsize 5\n")
    link(tmp_path / "link.kicad_sch", "a.kicad_pcb")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    (tmp_path / "a.kicad_pcb").write_bytes(b"one\r\ntwo\r\n")
    (tmp_path / "large.kicad_sch").write_bytes(b"large")
    for name in ("a.kicad_pcb", "large.kicad_sch", "link.kicad_sch"):
        assert project.git(tmp_path, [tmp_path / name])["dirty"] is False, name
    (tmp_path / "large.kicad_sch").write_bytes(b"other")
    assert project.git(tmp_path, [tmp_path / "large.kicad_sch"])["dirty"] is True


def test_the_files_of_a_commit_are_not_mixed_up(tmp_path):
    """Git is asked for one in each line, and says itself what is wrong with a name."""
    files(tmp_path, "a.kicad_pcb")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    asked = ["b\na.kicad_sch", "b.kicad_sch", "a.kicad_pcb"]
    assert dict(project.committed(tmp_path, "HEAD", asked)) == {"b.kicad_sch": None, "a.kicad_pcb": b"x"}
    with pytest.raises(ReviewError, match="is outside repository"):
        dict(project.committed(tmp_path, "HEAD", ["../a.kicad_pcb"]))


def test_the_folder_of_another_user_is_read_if_its_own_settings_of_git_allow_it(tmp_path, monkeypatch):
    """As in KiCad's image on GitHub, which works as root in a folder that another user has checked out."""
    files(tmp_path, "work/a.kicad_pcb", "settings")
    git(tmp_path / "work", "init", "-q")
    git(tmp_path / "work", "add", ".")
    git(tmp_path / "work", "commit", "-qm", "one")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "settings"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")                      # on GitHub those of the computer allow every folder
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    for text, here in ("", False), ("[safe]\n\tdirectory = *\n", True):
        files(tmp_path, "settings", text=text)
        assert (project.git(tmp_path / "work", [tmp_path / "work" / "a.kicad_pcb"]) is not None) is here


def test_the_state_in_git_as_a_hook_sees_it(tmp_path, monkeypatch):
    """In a submodule or a second working tree git tells its hooks where the repository is, but not where its files are."""
    files(tmp_path, "hardware/a.kicad_pcb")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    board = tmp_path / "hardware" / "a.kicad_pcb"
    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))
    assert project.git(board.parent, [board])["dirty"] is False
    board.write_text("changed", encoding="utf-8")
    assert project.git(board.parent, [board])["dirty"] is True
    monkeypatch.setenv("GIT_DIR", str((tmp_path / ".git").rename(tmp_path / "elsewhere")))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))                  # who works so tells git both places
    assert project.git(board.parent, [board])["dirty"] is True
