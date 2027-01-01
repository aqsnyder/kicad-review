"""A project can come from anybody: as an archive, by mail or from git. Looking at it runs no program that it names, reads
and writes nothing outside of it, waits for nothing for ever, and loses no file of a person."""
import os
import subprocess
import sys

import pytest
import sample
from conftest import link, read_page
from test_page import DOT
from test_project import git

from kicad_review import cli, diff, kicad, model, notes, page, pagedata, project, review, rules, studies
from kicad_review.errors import ReviewError

INSPECT = ["inspect", "--no-kicad"]
BUILD = ["build", "--no-kicad"]
CHECK = ["check", "--no-kicad", "--need", "nothing"]


# ---------------------------------------------------------------- programs
def test_git_runs_no_program_that_a_repository_names(tiny, tmp_path, monkeypatch):
    ran = tmp_path / "ran"
    git(tiny, "init", "-q")
    git(tiny, "add", ".")
    git(tiny, "commit", "-qm", "one")
    for setting in ("core.fsmonitor", "filter.x.clean", "filter.x.smudge"):
        git(tiny, "config", setting, f"echo {setting} >> '{ran.as_posix()}'; cat")
    (tiny / ".git" / "info" / "attributes").write_text("* filter=x", encoding="utf-8")
    (tmp_path / "old").mkdir()
    pro, run, asked = project.find(tiny), subprocess.run, []
    os.utime(pro.board)                                             # git looks into a file that is newer than it was
    monkeypatch.setattr(subprocess, "run", lambda args, **more: asked.append((args, more["env"])) or run(args, **more))
    assert project.git(tiny, [pro.board, pro.schematic])["dirty"] is False
    assert diff.version(pro, "HEAD", tmp_path / "old").review.board.footprints
    assert not ran.exists()
    # The git of this computer can have been made careful already, so the commands are looked at too
    for (exe, *args), env in asked:
        assert os.path.isabs(exe) and tuple(args[:6]) == project.CAREFUL
        assert args[6] == "-C" and args[8] in ("rev-parse", "ls-tree", "cat-file", "show")
        assert (env["GIT_NO_LAZY_FETCH"], env["GIT_ALLOW_PROTOCOL"], env["LC_ALL"]) == ("1", "none", "C")


def test_a_git_that_lies_in_the_project_is_not_run(tiny, monkeypatch):
    """Windows looks for a program in the current folder first."""
    for name in ("git", "git.bat"):
        (tiny / name).write_text("#!/bin/sh\necho x > ran\n", encoding="utf-8")
        (tiny / name).chmod(0o755)
    monkeypatch.chdir(tiny)
    monkeypatch.setenv("PATH", ".")
    assert project.git(tiny, []) is None and not (tiny / "ran").exists()


# ---------------------------------------------------------------- files outside of the project
def test_no_file_from_outside_comes_into_a_page_as_a_picture(tmp_path):
    """A page is given to others, and a repository can hold links."""
    secret, folder = tmp_path / "secret", tmp_path / "tag.physics" / "rails"
    secret.mkdir()
    (secret / "own.png").write_bytes(DOT)
    folder.mkdir(parents=True)
    link(folder / "a.png", secret / "own.png")
    link(folder.parent / "thermal", secret)
    (folder / "b.png").write_bytes(DOT + bytes(20_000_000))
    some = [(name, folder.parent / name) for name in ("rails/a.png", "thermal/own.png", "rails/b.png")]
    study, = read_page(page.html(pagedata.make(sample.review(studies=[
        model.Study("kicad-physics", "rails", "Supply rails", "passed", notes=["Guessed"], pictures=some)]))))["studies"]
    assert study["pictures"] == [] and study["notes"] == ["Guessed", "The picture a.png is left out: it is a link.",
        "The picture own.png is left out: it is a link.", "The picture b.png is left out: it is larger than 20 MB."]


def test_what_is_written_follows_no_link_of_the_project(tiny, tmp_path, capsys):
    """Also none that leads to nothing yet. Who names a link with -o means the place that it leads to."""
    for name in ("tiny_review.html", "tiny.review"):
        link(tiny / name, tmp_path / "outside")
        assert cli.main([*(BUILD if "html" in name else CHECK), str(tiny)]) == 2
        assert f"{name} in the project is a link to another place. Take" in capsys.readouterr().err
    assert cli.main([*CHECK, str(tiny), "--no-record"]) == 0            # it writes nothing
    (tiny / "tiny.review").unlink()
    (tiny / "tiny.review").mkdir()
    link(tiny / "tiny.review" / "report.md", tmp_path / "outside")
    assert cli.main([*CHECK, str(tiny)]) == 0 and not (tiny / "tiny.review" / "report.md").is_symlink()
    assert [f.name for f in tmp_path.iterdir()] == ["tiny"]
    assert cli.main([*BUILD, str(tiny), "-o", str(tiny / "tiny_review.html")]) == 0 and (tmp_path / "outside").is_file()


# ---------------------------------------------------------------- what a person has
@pytest.mark.parametrize("command", [BUILD, CHECK])
def test_a_disk_that_is_full_leaves_the_older_page_and_record_as_they_were(tiny, capsys, command):
    def files():
        return {f: f.read_bytes() for f in tiny.rglob("*") if f.is_file()}

    resource = pytest.importorskip("resource")                          # Windows has none
    limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    assert cli.main([*BUILD, str(tiny)]) == cli.main([*CHECK, str(tiny)]) == 0
    before = files()
    resource.setrlimit(resource.RLIMIT_FSIZE, (1000, limit[1]))
    try:
        assert cli.main([*command, str(tiny)]) == 2
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limit)
    assert "cannot be written" in capsys.readouterr().err and files() == before


def test_who_may_read_or_change_a_page_stays_as_it_was(tiny, capsys):
    page = tiny / "tiny_review.html"
    assert cli.main([*BUILD, str(tiny)]) == 0
    for rights in (0o600, 0o400):
        page.chmod(rights)
        rights, free = page.stat().st_mode, os.access(page, os.W_OK)        # root may always write
        assert cli.main([*BUILD, str(tiny)]) == (0 if free else 2)
        assert page.stat().st_mode == rights and free != ("cannot be written" in capsys.readouterr().err)


# ---------------------------------------------------------------- what the tool says
def test_a_name_in_a_design_gives_no_orders_to_the_terminal(tiny, capsys):
    """These wipe the screen and turn words round: a net could write an answer of its own in the place of the true one."""
    board, codes = tiny / "tiny.kicad_pcb", "\x1b[2J\x9b1;1H\u202e"
    board.write_text(board.read_text(encoding="utf-8").replace("/Light/LED_A", f"/Light/{codes}"), encoding="utf-8")
    for command in ([*CHECK, "--no-record"], INSPECT, [*INSPECT, "--json"], [*INSPECT, "--notes", codes]):
        cli.main([*command, str(tiny)])
    out, err = capsys.readouterr()
    assert out.count("\ufffd[2J\ufffd1;1H\ufffd") > 2 and "the notes file \ufffd[2J" in err
    assert not set("\x1b\x9b\u202e") & set(out + err)


# ---------------------------------------------------------------- what takes for ever
@pytest.mark.parametrize("read", [
    project.sha256, page.is_page, notes.load, rules.custom, lambda f: rules.load(f, "drc"), diff._content, diff._nodes,
    lambda f: review._has_rules(project.Project("x", f.parent, rules=f)), kicad._bytes, kicad._trial,
    lambda f: kicad._with_step_models(f, f.parent), lambda f: studies._text(f, f.parent)])
def test_every_file_of_a_project_is_read_in_one_way(tmp_path, read):
    """With read_file(), which waits for no pipe and fills no memory. A file that Git LFS keeps elsewhere shows that."""
    (tmp_path / "x").write_bytes(project.STAND_IN)
    with pytest.raises((OSError, ReviewError), match="Git LFS keeps it elsewhere"):
        read(tmp_path / "x")


def test_a_pipe_in_the_place_of_a_sheet_is_not_waited_for(tiny):
    if not hasattr(os, "mkfifo"):
        pytest.skip("Windows has no such files")
    (tiny / "light.kicad_sch").unlink()
    os.mkfifo(tiny / "light.kicad_sch")
    done = subprocess.run([sys.executable, "-m", "kicad_review", *INSPECT, str(tiny)], capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    assert "the sheet file light.kicad_sch cannot be read: it is not a file" in done.stdout
