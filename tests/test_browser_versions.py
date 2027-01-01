"""Notes that several people, windows and files have changed, in a real browser: the newer one of two versions is used, what
was deleted does not come back, and what two people have changed at the same time is put to somebody who can decide."""
import re
from importlib import resources

import pytest
from test_browser import browser, choose, download, file, show  # noqa: F401
from test_browser_notes import (CLEARANCE, NOTE, OTHER, accept, again, badge, built, change, do, leave, load,  # noqa: F401
                                save, state, titles, window, write)
from test_diff import git

from kicad_review import cli, notes
from kicad_review.errors import ReviewError

OPEN = ("open", "", "")


def send(p, folder, name):
    """The notes file of somebody, under a name of its own."""
    return save(p, folder / name).rename(folder / f"{name}.toml")


def beside(p, path):
    """Another window of this browser, with the page that lies there now."""
    new = p.context.new_page()
    new.goto(path.as_uri())
    new.evaluate("window.kicadReview.ready.then(() => 1)")
    return new


def by_hand(path, *names):
    """A notes file with these notes, as somebody would write it."""
    path.write_text("".join(f'[[note]]\nid = "{name}"\ntitle = "{name}"\nseverity = "low"\n' for name in names),
                    encoding="utf-8")
    return path


def fuse(folder):
    path = by_hand(folder / "fuse.toml", "N-1")
    path.write_text(path.read_text(encoding="utf-8").replace('title = "N-1"', 'title = "Which fuse?"'), encoding="utf-8")
    return path


def without(path, name):
    """The same notes file after somebody has taken this note out of it with an editor."""
    text = path.read_text(encoding="utf-8")
    left = re.sub(rf'\[\[note\]\]\nid = "{name}"\n.*?\n\n', "", text, flags=re.S)
    assert left != text and f"note {name} " in left
    path.write_text(left, encoding="utf-8")
    return path


def delete(p, name):
    choose(p, name)
    p.click("#about >> text=Delete")


def take_back(p, name):
    p.evaluate("id => window.kicadReview.selectFinding(id)", name)
    p.click("#about >> text=Open again")


def words(p, name=NOTE):
    return p.evaluate("id => window.kicadReview.findings.find(f => f.id === id).text", name)


def toast(p):
    return p.inner_text("#toast") if p.locator("#toast").is_visible() else ""


def hears(p, test, *args):
    """Wait until this window has what another one wrote."""
    p.wait_for_function(f"([id, ...more]) => {{ const f = window.kicadReview.findings.find(f => f.id === id); {test} }}",
                        arg=[*args])


# ---------------------------------------------------------------- files of colleagues
def test_an_older_file_takes_nothing_back_that_came_from_somebody_else(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    ada, bob, cleo = leave(path), leave(path), leave(path)
    name = write(cleo, "Which fuse?", "Cleo")
    accept(cleo, CLEARANCE, "Fine, I think", "Cleo")
    cleos = send(cleo, tmp_path, "cleo")
    load(bob, cleos)
    change(bob, name, text="2 A, measured")
    take_back(bob, CLEARANCE)
    do(bob, "#about >> text=To be fixed", ("reason", "It arcs over"), ("by", "Bob"), "dialog footer .main")
    load(ada, send(bob, tmp_path, "bob"))
    assert load(ada, cleos) == "There is nothing new in cleo.toml."
    assert state(ada, CLEARANCE) == ("open", "It arcs over", "Bob")


def test_all_of_many_sign_offs_are_taken(leave, tmp_path):  # noqa: F811
    """No two things may be taken for one, and the page must stay quick."""
    some, path = [f"DRC-clearance-{n * 2654435:08x}" for n in range(3000)], tmp_path / "many.toml"
    path.write_text('[[decision]]\ndecision = "accept"\nreason = "Seen"\nby = "Ada"\n\n[decision.findings]\n'
                    + "".join(f'{name} = "Clearance"\n' for name in some), encoding="utf-8")
    p = leave(built(tmp_path))
    assert "3000 changes taken from many.toml." in load(p, path)
    read = notes.load(save(p, tmp_path / "downloads"))
    assert {*some} < {name for d in read.decisions for name in d["findings"]}
    assert load(p, path) == "There is nothing new in many.toml."


def test_a_file_with_very_many_versions_can_be_saved_again(leave, tmp_path):  # noqa: F811
    path = tmp_path / "many.toml"
    path.write_text("[versions]\nseen = [\n" + "".join(f'  "note N-{n:08x} 0000000a",\n' for n in range(130000)) + "]\n",
                    encoding="utf-8")
    assert len(notes.load(save(leave(built(tmp_path, path)), tmp_path / "downloads")).seen) >= 130000


def test_a_file_that_is_not_saved_as_utf_8_is_not_taken(leave, tmp_path):  # noqa: F811
    """As an editor on Windows may save it. Its spoilt letters would count as newer than the good ones."""
    p, path, title = leave(built(tmp_path)), tmp_path / "bob.toml", "Überlast prüfen: 22 µF ±5 %"
    text = f'[[note]]\nid = "N-1"\ntitle = "{title}"\nseverity = "low"\n'
    path.write_text(text, encoding="utf-8")
    load(p, path)
    path.write_bytes(text.encode("cp1252"))
    assert load(p, path) == "bob.toml was not taken: it is not saved as UTF-8. Save it as UTF-8 in your editor"
    assert title in titles(p)


def test_undo_takes_back_only_what_came_from_the_file(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    p, bob = leave(path), leave(path)
    write(bob, "New of Bob", "Bob")
    load(p, save(bob, tmp_path / "bob"))
    accept(p, CLEARANCE)
    p.click("#toast >> text=Undo")
    assert "New of Bob" not in titles(p) and state(p, CLEARANCE)[0] == "accepted" and badge(p) == "1"


def test_a_file_that_was_undone_can_be_loaded_again_and_so_can_the_next_one(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    p, bob = leave(path), leave(path)
    accept(bob, CLEARANCE, "Seen", "Bob")
    first = send(bob, tmp_path, "first")
    load(p, first)
    p.click("#toast >> text=Undo")
    assert state(p, CLEARANCE) == OPEN
    assert "1 change taken from first.toml." in load(p, first)
    take_back(bob, CLEARANCE)
    accept(bob, CLEARANCE, "Measured", "Bob")
    assert "1 change taken from next.toml." in load(p, send(bob, tmp_path, "next"))
    assert state(p, CLEARANCE) == ("accepted", "Measured", "Bob") and "two places" not in window_of_saving(p)


def window_of_saving(p):
    p.click("#saving")
    text = window(p)
    p.click("dialog footer >> text=Close")
    return text


def test_a_question_stays_until_somebody_answers_it(leave, tmp_path):  # noqa: F811
    """Also if a third person has taken the version that is asked about, or if it is loaded again."""
    path = built(tmp_path)
    ada, bob, cleo = leave(path), leave(path), leave(path)
    change(ada, NOTE, text="2 A")
    change(bob, NOTE, text="3 A")
    bobs = send(bob, tmp_path, "bob")
    assert "another version of 1 note or decision. What was here stays." in load(ada, bobs)
    load(cleo, bobs)
    write(cleo, "New of Cleo", "Cleo")
    for name in "bob", "cleo":
        load(ada, bobs if name == "bob" else send(cleo, tmp_path, "cleo"))
        ada.click("#saving")
        ada.click("dialog >> text=Look")
        assert window(ada).count("Used now") == 1 and "2 A" in window(ada) and "3 A" in window(ada)
        ada.click("dialog footer >> text=Close")
    ada.click("#saving")
    do(ada, "dialog >> text=Look", "dialog >> text=Use this one instead", "dialog >> text=Throw the others away")
    assert load(ada, bobs) == "There is nothing new in bob.toml." and "two places" not in window_of_saving(ada)


def test_a_question_shows_what_is_different(leave, tmp_path):  # noqa: F811
    """Also if that is what the note is about or its place, and not its words."""
    path = built(tmp_path, fuse(tmp_path))
    p, bob = leave(path), leave(path)
    name = write(p, "Too near to the edge")
    load(bob, send(p, tmp_path, "mine"))
    choose(bob, name)
    do(bob, "#about >> text=Edit", "[name=place]", "dialog footer >> text=Save")                # without its place
    for one, part in (p, "R1"), (bob, "U1"):
        change(one, "N-1", parts=part)
        change(one, name, text="Move it")
    assert "another version of 2 notes or decisions" in load(p, send(bob, tmp_path, "bob"))
    p.click("#toast >> text=Look")
    shown = {x.locator("h3").inner_text(): x.locator("dd").all_inner_texts() for x in p.locator("dialog section").all()}
    (fuse1, fuse2), (edge1, edge2) = shown["Which fuse?"], shown["Too near to the edge"]
    assert "About R1" in fuse1 and "About U1" in fuse2
    assert "Placed at x " in edge1 and "Placed" not in edge2


def test_a_note_with_two_other_versions_is_one_note(leave, tmp_path):  # noqa: F811
    """And the next page does not blame the notes file for what came from colleagues."""
    path = built(tmp_path)
    ada, bob, cleo = leave(path), leave(path), leave(path)
    for p, text in (ada, "2 A"), (bob, "3 A"), (cleo, "4 A"):
        change(p, NOTE, text=text)
    for p, name in (bob, "bob"), (cleo, "cleo"):
        load(ada, send(p, tmp_path, name))
    assert "1 note or decision changed in two places." in window_of_saving(ada)
    built(tmp_path)
    again(ada)
    assert words(ada) == "2 A" and toast(ada) == ("1 change from this browser is not in the notes file yet. "
                                                  "1 note or decision changed in two places.\nLook")
    built(tmp_path, save(ada, tmp_path / "ada"))
    again(ada)
    assert words(ada) == "2 A" and toast(ada) == "1 note or decision changed in two places.\nLook"


def test_the_same_question_again_is_nothing_new(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    accept(ada, CLEARANCE, "Fine", "Ada")
    for n, said in (1, "first.toml has another version of 1 note or decision."), (2, "There is nothing new in second.toml."):
        accept(bob, CLEARANCE, "Measured", "Bob")
        assert load(ada, send(bob, tmp_path, ["first", "second"][n - 1])).startswith(said)
        take_back(bob, CLEARANCE)


def test_of_two_questions_the_newer_one_stays(leave, tmp_path):  # noqa: F811
    """Or both if none is newer, because each of them knows the other one. That is so if git has joined two files."""
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    change(ada, NOTE, text="1 A")
    change(bob, NOTE, text="2 A")
    first = send(bob, tmp_path, "first")
    change(bob, NOTE, text="3 A")
    second = send(bob, tmp_path, "second")
    for path in first, second:
        assert "another version of 1 note or decision" in load(ada, path)
    ada.click("#toast >> text=Look")
    assert "3 A" in window(ada) and "2 A" not in window(ada)
    ada.click("dialog footer >> text=Close")
    one, other = first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8")
    first.write_text(one[:one.index("[versions]")] + other[other.index("[versions]"):], encoding="utf-8")
    assert "another version of 1 note or decision" in load(ada, first)          # back to the words before, by hand
    ada.click("#toast >> text=Look")
    assert "2 A" in window(ada) and "3 A" not in window(ada)
    do(ada, "dialog section:has-text('2 A') >> text=Use this one instead", "dialog[open] >> text=Throw the others away")
    change(bob, NOTE, text="4 A")
    assert "another version of 1 note or decision" in load(ada, send(bob, tmp_path, "third"))


def test_a_question_that_a_third_person_has_answered(leave, tmp_path):  # noqa: F811
    """If that is undone, it is open again."""
    path = built(tmp_path)
    ada, bob, cleo = leave(path), leave(path), leave(path)
    change(ada, NOTE, text="2 A")
    change(bob, NOTE, text="3 A")
    bobs = send(bob, tmp_path, "bob")
    load(cleo, send(ada, tmp_path, "ada"))
    for p in ada, cleo:
        assert "another version of 1 note or decision" in load(p, bobs)

    def the_other_one(name):
        cleo.click("#saving")
        do(cleo, "dialog >> text=Look", "dialog >> text=Use this one instead", "dialog[open] footer >> text=Close")
        return send(cleo, tmp_path, name)
    with_bobs = the_other_one("first")
    accept(cleo, CLEARANCE)
    with_adas = the_other_one("second")
    assert load(ada, with_bobs) == "There is nothing new in first.toml." and words(ada) == "2 A"
    assert "1 note or decision changed in two places" in window_of_saving(ada)
    assert load(ada, with_adas) == "1 change taken from second.toml.\nUndo"
    ada.click("#toast >> text=Undo")
    assert "1 note or decision changed in two places" in window_of_saving(ada)
    change(cleo, NOTE, text="4 A")
    assert load(ada, send(cleo, tmp_path, "third")) == "2 changes taken from third.toml.\nUndo"
    assert words(ada) == "4 A" and "two places" not in window_of_saving(ada)
    assert load(bob, with_bobs) == "There is nothing new in first.toml." and words(bob) == "3 A"
    assert load(bob, with_adas) == "2 changes taken from second.toml.\nUndo" and words(bob) == "2 A"


def test_who_uses_the_version_of_somebody_else_has_said_nothing_new(leave, tmp_path):  # noqa: F811
    """Ada has decided against it already, and is not asked again."""
    path = built(tmp_path)
    ada, bob, cleo = leave(path), leave(path), leave(path)
    delete(bob, NOTE)
    change(cleo, NOTE, text="2 A")
    bobs = send(bob, tmp_path, "bob")
    for p, answer in (ada, "Throw the others away"), (cleo, "Use this one instead"):
        assert "another version of 1 note or decision" in load(p, bobs)
        do(p, "#toast >> text=Look", f"dialog[open] >> text={answer}")
    cleo.click("dialog[open] footer >> text=Close")
    assert load(ada, send(cleo, tmp_path, "cleo")) == "There is nothing new in cleo.toml." and len(titles(ada)) == 1


def test_what_was_used_here_stays_a_question_beside_an_answer_to_it_that_is_open(leave, tmp_path):  # noqa: F811
    """Bob has taken back what Ada has said, and Ada has not decided about that yet. Then a notes file comes from Cleo."""
    path = built(tmp_path, fuse(tmp_path))
    ada, bob, cleo = leave(path), leave(path), leave(path)
    accept(ada, CLEARANCE, "Measured on the bench", "Ada")
    change(ada, "N-1", text="2 A")
    load(bob, send(ada, tmp_path, "ada"))
    take_back(bob, CLEARANCE)
    change(bob, "N-1", text="2 A, measured")
    bobs = without(send(bob, tmp_path, "bob"), "N-1")
    assert "another version of 2 notes or decisions. What was here stays." in load(ada, bobs)
    accept(cleo, CLEARANCE, "As on the last board", "Cleo")
    change(cleo, "N-1", text="3 A")
    built(tmp_path, save(cleo, tmp_path / "cleo"))
    again(ada)
    assert state(ada, CLEARANCE) == ("accepted", "As on the last board", "Cleo") and words(ada, "N-1") == "3 A"
    ada.click("#toast >> text=Look")
    assert all(text in window(ada) for text in ("Measured on the bench", "Nothing is decided", "2 A", "The note is deleted"))


def test_a_colleague_who_takes_back_a_sign_off_that_was_adopted_here_is_heard(leave, tmp_path):  # noqa: F811
    """Something else had been decided here before, and was taken back. That does not stand for what the colleague does."""
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    accept(ada, CLEARANCE, "As on the last board", "Ada")
    take_back(ada, CLEARANCE)
    accept(bob, CLEARANCE, "Measured", "Bob")
    assert "another version of 1 note or decision" in load(ada, send(bob, tmp_path, "yes"))
    do(ada, "#toast >> text=Look", "dialog >> text=Use this one instead", "dialog footer >> text=Close")
    assert state(ada, CLEARANCE) == ("accepted", "Measured", "Bob")
    take_back(bob, CLEARANCE)
    assert "another version of 1 note or decision" in load(ada, send(bob, tmp_path, "no"))
    ada.click("#toast >> text=Look")
    assert "Nothing is decided" in window(ada)


def test_two_who_both_know_what_the_other_one_says_and_do_not_agree_are_asked(leave, tmp_path):  # noqa: F811
    """Each has taken what the other one had said. Neither version is newer by its history."""
    path = built(tmp_path)
    p, bob = leave(path), leave(path)
    change(p, NOTE, text="2 A")
    change(bob, NOTE, text="3 A")
    first, second = send(p, tmp_path, "first"), send(bob, tmp_path, "second")
    for who, other in (p, second), (bob, first):
        load(who, other)
        do(who, "#toast >> text=Look", "dialog >> text=Use this one instead", "dialog footer >> text=Close")
    third = send(bob, tmp_path, "third")
    assert load(p, third).startswith("third.toml has another version of 1 note or decision. What was here stays.")
    assert words(p) == "3 A"
    built(tmp_path, third)                                                      # but beside the board the file counts
    again(p)
    assert words(p) == "2 A" and toast(p) == "" and badge(p) == ""


def test_two_deletions_of_a_note_count_as_two(leave, tmp_path):  # noqa: F811
    """Ada has deleted other words than Bob. Who has only heard of Bob does not bring the note back without a word."""
    path = built(tmp_path, fuse(tmp_path))
    ada, bob, cleo = leave(path), leave(path), leave(path)
    change(ada, "N-1", text="2 A")
    for p in ada, bob:
        delete(p, "N-1")
    bobs = send(bob, tmp_path, "bob")
    load(ada, bobs)
    load(cleo, bobs)
    do(cleo, "#toast >> text=Look", "dialog >> text=Throw the others away")
    assert "another version of 1 note or decision. What was here stays." in load(ada, send(cleo, tmp_path, "cleo"))
    assert titles(ada) == []


@pytest.mark.parametrize("first", ["the deletion", "the sign-off"])
def test_the_sign_off_of_a_note_goes_with_the_note(leave, tmp_path, first):  # noqa: F811
    """Else every check says that something is accepted that is not there, and nobody can take it out in the page."""
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    if first == "the sign-off":                                                 # then Bob deletes what Ada has signed
        accept(ada, NOTE, "We live with it", "Ada")
        load(bob, send(ada, tmp_path, "ada"))
    else:                                                                       # else Bob signs what Ada has deleted
        accept(bob, NOTE, "We live with it", "Bob")
    delete(bob if first == "the sign-off" else ada, NOTE)
    load(ada, send(bob, tmp_path, "bob"))
    if first == "the sign-off":
        ada.click("#toast >> text=Look")
        ada.locator("section.two", has_text="The note is deleted").locator("text=Use this one instead").click()
        ada.click("dialog footer >> text=Throw the others away")
    path = save(ada, tmp_path / "downloads")
    assert titles(ada) == [] and "We live with it" not in path.read_text(encoding="utf-8")
    built(tmp_path, path)
    again(ada)
    assert badge(ada) == "" and "change" not in toast(ada) and "two places" not in window_of_saving(ada)


def test_the_sign_off_of_a_deleted_note_is_still_there_after_the_next_build(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    ada, cleo = leave(path), leave(path)
    delete(ada, NOTE)
    change(cleo, NOTE, text="2 A")
    accept(cleo, NOTE, "We live with it", "Cleo")
    load(ada, send(cleo, tmp_path, "cleo"))
    assert badge(ada) == "1"
    ada.click("#saving")
    copied = download(ada, lambda: ada.click("text=Save this page with the notes"), tmp_path / "copy")
    notes_file = save(ada, tmp_path / "ada")
    built(copied.parent, notes_file, copied.name)                               # it has nothing that is not in the file
    built(tmp_path, notes_file)
    again(ada)
    assert badge(ada) == "" and toast(ada) == "1 note or decision changed in two places.\nLook"
    do(ada, "#toast >> text=Look", "dialog >> text=Use this one instead", "dialog[open] >> text=Throw the others away")
    assert state(ada, NOTE) == ("accepted", "We live with it", "Cleo")


def test_who_deletes_a_note_that_is_signed_off_asks_one_question(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    accept(ada, NOTE, "We live with it", "Ada")
    load(bob, send(ada, tmp_path, "ada"))
    delete(bob, NOTE)
    assert "another version of 1 note or decision." in load(ada, send(bob, tmp_path, "bob"))
    ada.click("#toast >> text=Look")
    assert "The note is deleted" in window(ada) and "Nothing is decided" not in window(ada)
    ada.click("dialog >> text=Throw the others away")
    assert state(ada, NOTE) == ("accepted", "We live with it", "Ada")


def test_a_note_that_was_signed_off_stays_if_its_file_is_undone(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    name = write(bob, "By Bob", "Bob")
    write(bob, "Another one", "Bob")
    load(ada, send(bob, tmp_path, "bob"))
    accept(ada, name, "Fine", "Ada")
    ada.click("#toast >> text=Undo")
    assert state(ada, name) == ("accepted", "Fine", "Ada") and "Another one" not in titles(ada)


def test_a_question_says_if_an_acceptance_does_not_count_any_more(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    accept(ada, NOTE, "Wide enough", "Ada")
    change(bob, NOTE, title="0.05 mm")
    accept(bob, NOTE, "The board house can do it", "Bob")
    built(tmp_path, save(bob, tmp_path / "bob"))
    again(ada)
    ada.click("#toast >> text=Look")
    used, other = ada.locator("dialog dd").all_inner_texts()
    assert used.endswith("The board house can do it")
    assert "Wide enough (about “Move R1" in other and other.endswith("so it does not count now)")


def test_a_question_about_what_is_gone_says_what_it_was(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    ada, bob = leave(path, viewport={"width": 380, "height": 700}), leave(path)
    delete(ada, NOTE)
    change(bob, NOTE, title="Turn R1 round")
    load(ada, send(bob, tmp_path, "motor-controller-rev-b.review (1)"))
    by_hand = tmp_path / "need.toml"
    for need in '["drc"]', "[]":
        by_hand.write_text(f"[check]\nneed = {need}\n[versions]\nseen = []\n", encoding="utf-8")
        load(ada, by_hand)
    ada.click("#toast >> text=Look")
    assert ada.locator("dialog h3").all_inner_texts() == ["[check] need", "Turn R1 round"]
    assert ada.locator("dialog dd").all_inner_texts()[:2] == ["drc", "Nothing"]
    assert "does that for all 2" in window(ada)
    assert ada.locator("dialog dd").last.bounding_box()["width"] > 200          # so that it can be read on a small screen


def test_nobody_is_asked_about_the_sign_off_of_a_deleted_note(leave, tmp_path):  # noqa: F811
    """But it is still there if somebody takes the note back."""
    path = built(tmp_path)
    ada, bob, cleo = leave(path), leave(path), leave(path)
    delete(ada, NOTE)
    change(cleo, NOTE, text="2 A")
    accept(cleo, NOTE, "We live with it", "Cleo")
    cleos = send(cleo, tmp_path, "cleo")
    load(ada, cleos)
    load(bob, send(ada, tmp_path, "ada"))
    do(bob, "#toast >> text=Look", "dialog >> text=Use this one instead", "dialog >> text=Throw the others away")
    assert load(ada, send(bob, tmp_path, "bob")) == "There is nothing new in bob.toml." and titles(ada) == []
    ada.click("#saving")
    do(ada, "dialog >> text=Look", "dialog >> text=Use this one instead", "dialog >> text=Throw the others away")
    assert state(ada, NOTE) == ("accepted", "We live with it", "Cleo") and words(ada) == "2 A"


ODD = {
    "nothing about the status": 'id = "N-1"\ntitle = "x"\nseverity = "low"',
    "its status": 'id = "N-1"\ntitle = "x"\nseverity = "low"\nstatus = "open"',
    "no id": 'title = "x"\nseverity = "low"',
    "another order and other words": 'severity = "Critical"\ntitle = "x"\nid = "N-1"\nx = 12.0\ny = 1_0\nside = "FRONT"',
    "a date as a text, and empty fields": 'id = "N-1"\ntitle = "x"\nseverity = "low"\ndate = "May"\ntext = ""\nparts = []',
    "a date": 'id = "N-1"\ntitle = "x"\nseverity = "low"\ndate = 2026-12-31',
    "a date with a time": 'id = "N-1"\ntitle = "x"\nseverity = "low"\ndate = 2026-12-31T10:00:00Z',
    "a time after a blank": 'id = "N-1"\ntitle = "x"\nseverity = "low"\ndate = 2026-12-31 10:00:00.5',
    "a long title": f'id = "N-1"\ntitle = "{"x" * 300}"\nseverity = "low"',
    "signs that nobody sees": 'id = "N-1"\ntitle = "a\\u0000b\\u202a"\nseverity = "low"\ntext = "a\\fb"',
    "a sign-off without what it said": 'id = "N-1"\ntitle = "x"\nseverity = "low"\n\n[[decision]]\n'
                                       'findings = ["N-1"]\ndecision = "accept"\nreason = " a "\nby = "Ada"',
    "a sign-off of a long title": f'id = "N-1"\ntitle = "{"y" * 300}"\nseverity = "low"\n\n[[decision]]\n'
                                  f'decision = "accept"\nreason = "a"\nby = "Ada"\n[decision.findings]\nN-1 = "{"y" * 300}"',
    "blanks in the name of a table": 'id = "N-1"\ntitle = "x"\nseverity = "low"\n\n[[ decision ]]\ndecision = "accept"\n'
                                     'reason = "a"\nby = "Ada"\n[ decision . findings ]\nN-1 = "x"',
    "what a release needs": 'id = "N-1"\ntitle = "x"\nseverity = "low"\n\n[check]\nneed = ["DRC", "erc "]',
    "a distance": 'id = "N-1"\ntitle = "x"\nseverity = "low"\n\n[check]\ncapacitor_distance = 5.0',
}


@pytest.mark.parametrize("text", ODD.values(), ids=ODD.keys())
def test_the_file_that_the_page_was_built_with_has_nothing_new(leave, tmp_path, text):  # noqa: F811
    """notes.py and the page must read every file in the same way, or the page finds changes where nobody made any."""
    path = tmp_path / "hand.toml"
    path.write_text(f"[[note]]\n{text}\n", encoding="utf-8")
    p = leave(built(tmp_path, path))
    assert load(p, path) == "There is nothing new in hand.toml."
    saved = save(p, tmp_path / "downloads")
    assert load(p, saved) == f"There is nothing new in {saved.name}."
    built(tmp_path, saved)
    again(p)
    assert toast(p) == "" and badge(p) == "" and "two places" not in window_of_saving(p)


def test_the_numbers_of_the_versions_stay_as_they_are(leave, tmp_path):  # noqa: F811
    """They stand in everybody's notes files. With other numbers, the same words would be a change that nobody has made."""
    p = leave(built(tmp_path, by_hand(tmp_path / "hand.toml", "N-4")))
    change(p, "N-4", text="2 A")
    change(p, "N-4")                                                            # with the same words: that is no change
    do(p, "#about >> text=Fixed", "#about >> text=Open again", *["#about >> text=Delete", "#toast >> text=Undo"] * 2)
    text = save(p, tmp_path / "downloads").read_text(encoding="utf-8")
    assert '\n\n[board]\nfile = "sample.kicad_pcb"\nsha256 = "' in text and "[check]" not in text
    assert text.endswith('''
[versions]
seen = [
  "note N-4 -0011a22e59a",
  "note N-4 -002b5dd8bdf",
  "note N-4 05acda66",
  "note N-4 6ac1f4dd",
  "note N-4 a518f725",
  "note N-4 bc949caf",
  "note N-4 cfe5c2eb",
  "note N-4 2b719288",
]
''')


def test_a_file_without_versions_was_made_from_this_page_if_it_shares_something_with_it(leave, tmp_path):  # noqa: F811
    path = tmp_path / "hand.toml"
    note, need = '[[note]]\nid = "N-1"\ntitle = "a"\nseverity = "low"\n', '[check]\nneed = ["drc"]\n'
    decision = f'[[decision]]\nfindings = ["{CLEARANCE}"]\ndecision = "accept"\nreason = "Seen"\nby = "Ada"\n'
    path.write_text(note + decision + need, encoding="utf-8")
    page = built(tmp_path, path)
    for text, said in (
            (note.replace('"a"', '"b"') + decision + need.replace('"drc"', '"erc"'), "2 changes taken from hand.toml."),
            (decision, "hand.toml has another version of 2 notes or decisions. What was here stays."),     # it has no note
            (decision.replace("Seen", "Fine"), "hand.toml has another version of 1 note or decision. What was here stays."),
            (need, "There is nothing new in hand.toml."),
            (note.replace('"a"', '"b"') + "[versions]\nseen = []", "hand.toml has another version of 1 note or decision.")):
        path.write_text(text, encoding="utf-8")
        assert load(leave(page), path).startswith(said)
    p = leave(page)
    change(p, "N-1", text="2 A")                                                # of that the writer knows nothing
    path.write_text(note + decision + need, encoding="utf-8")
    assert load(p, path) == "There is nothing new in hand.toml."


def test_what_a_hand_wrote_is_read_as_notes_py_reads_it(leave, tmp_path):  # noqa: F811
    """Notes without an id: also two of the same title, one whose id another note has, and a title of 250 signs that count
    twice in a browser. Two decisions for the same reason, of which one counts whatever the finding says. The folder of the
    board does not matter. But a decision must say what was decided."""
    path = by_hand(tmp_path / "hand.toml", "N-c76e67")                          # it would be that of the title "Taken"
    some = [f'[[note]]\ntitle = "{title}"\nseverity = "low"\n' for title in ("Same", "Same", "Taken", "\U0001f50c" * 250)]
    some += [f'[[decision]]\ndecision = "accept"\nreason = "Seen"\nby = "Ada"\n{what}\n' for what in
             (f'findings = ["{OTHER}"]', f'[decision.findings]\n{CLEARANCE} = "0.12 0.2 1"')]
    path.write_text('[board]\nfile = "hw/sample.kicad_pcb"\n' + path.read_text(encoding="utf-8") + "".join(some),
                    encoding="utf-8")
    p = leave(built(tmp_path, path))
    for its in path, save(p, tmp_path / "downloads"):
        assert load(p, its) == f"There is nothing new in {its.name}." and len(titles(p)) == 5
    path.write_text('[[decision]]\nfindings = ["a"]\n', encoding="utf-8")
    assert load(p, path) == "hand.toml was not taken: decision 1 does not say whether to accept or to fix"


def test_saving_without_a_change_moves_no_note_in_the_file(leave, tiny, capsys):  # noqa: F811
    """The findings are sorted for the page. git would show every note that moves in the file, and a conflict where somebody
    else has changed something."""
    names = ["Zener", "Fuse", "Antenna", "Hole"]
    (tiny / "tiny.review.toml").write_text("".join(
        f'[[note]]\nid = "N-{n}"\ntitle = "{title}"\nseverity = "{severity}"\n\n'
        for n, (title, severity) in enumerate(zip(names, ["low", "high", "low", "medium"]))), encoding="utf-8")
    assert cli.main(["build", str(tiny), "--no-kicad", "-o", str(tiny / "a_review.html")]) == 0
    p = leave(tiny / "a_review.html")
    write(p, "Below")
    saved = save(p, tiny.parent / "downloads")
    assert re.findall('^title = "(.*)"', saved.read_text(encoding="utf-8"), re.M) == [*names, "Below"]


# ---------------------------------------------------------------- the file beside the board
def test_signs_that_nobody_sees_are_no_change(leave, tmp_path):  # noqa: F811
    p = leave(built(tmp_path))
    change(p, NOTE, text="page 1\x0cpage 2")
    accept(p, CLEARANCE, "\u202aC:\\data.csv")
    built(tmp_path, save(p, tmp_path / "downloads"))
    again(p)
    assert toast(p) == "" and badge(p) == ""


def test_the_answer_to_a_page_with_notes_is_no_question_beside_the_board(leave, tmp_path):  # noqa: F811
    p = leave(built(tmp_path))
    name = write(p, "Which side is up?")
    p.click("#saving")
    bob = leave(download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / "copy"))
    change(bob, name, text="The one with the dot")
    built(tmp_path, save(bob, tmp_path / "bob"))
    again(p)
    assert toast(p) == "" and badge(p) == ""


def test_a_page_with_notes_knows_what_is_gone_and_what_is_new(leave, tmp_path):  # noqa: F811
    p, silk = leave(built(tmp_path)), "DRC-silk_overlap-44444444"               # that one is accepted in the notes file
    older, hand = send(p, tmp_path, "older"), tmp_path / "hand.toml"
    delete(p, NOTE)
    take_back(p, silk)
    name = write(p, "Which side is up?")
    p.click("#saving")
    bob = leave(download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / "copy"))
    assert load(bob, older) == "There is nothing new in older.toml."
    assert titles(bob) == ["Which side is up?"] and state(bob, silk) == OPEN and badge(bob) == ""
    hand.write_text(f'[[note]]\nid = "{name}"\ntitle = "Which is pin 1?"\nseverity = "low"\n', encoding="utf-8")
    assert load(bob, hand) == "1 change taken from hand.toml.\nUndo"            # it was made from the notes of this page


def test_words_that_a_hand_has_set_back_are_new_in_a_page_with_notes_too(leave, tmp_path):  # noqa: F811
    """Of the versions of the note, that page names the one in use last, although it has heard of another one later."""
    path, hand = built(tmp_path, fuse(tmp_path)), fuse(tmp_path)
    ada, bob = leave(path), leave(path)
    for p, text in (bob, "1 A"), (bob, "3 A"), (ada, "2 A"):
        change(p, "N-1", text=text)
    load(ada, send(bob, tmp_path, "bob"))
    change(ada, "N-1", text="3 A")                                              # as Bob says: his versions are known now
    ada.click("#saving")
    cleo = leave(download(ada, lambda: ada.click("text=Save this page with the notes"), tmp_path / "copy"))
    hand.write_text(hand.read_text(encoding="utf-8") + 'text = "1 A"\n', encoding="utf-8")
    assert load(cleo, hand) == "1 change taken from fuse.toml.\nUndo" and words(cleo, "N-1") == "1 A"


@pytest.mark.parametrize("who", ["somebody else has changed the same note", "the same person has gone on"])
def test_a_page_that_was_sent_back_is_not_written_over_while_something_is_only_in_it(leave, tmp_path, who):  # noqa: F811
    path = built(tmp_path, name="first.html")
    bob = leave(path)
    change(bob, NOTE, text="3 A")
    if who == "the same person has gone on":
        notes_file = save(bob, tmp_path / "bob")
        change(bob, NOTE, text="3 A, and slow")
    else:
        ada = leave(path)
        change(ada, NOTE, text="2 A")
        notes_file = save(ada, tmp_path / "ada")
    bob.click("#saving")
    back = download(bob, lambda: bob.click("text=Save this page with the notes"), tmp_path / "copy")
    with pytest.raises(ReviewError, match="changed 1 note in"):
        built(back.parent, notes_file, name=back.name)
    change(bob, NOTE, text="4 A")                                               # a file that knows it need not say the same
    assert built(back.parent, save(bob, tmp_path / "last"), name=back.name) == back


def test_a_conflict_in_git_is_solved_as_the_guide_says(leave, tmp_path):  # noqa: F811
    """Two people have each saved their notes, on branches of their own."""
    file, page = tmp_path / "hw" / "sample.review.toml", built(tmp_path)
    guide = resources.files("kicad_review").joinpath("guide.md").read_text(encoding="utf-8")
    theirs, ours = re.findall(r"`git (checkout --\w+) <board>\.review\.toml`", guide)
    (tmp_path / ".gitattributes").write_text(re.search(r"`(.* -merge)`", guide)[1] + "\n", encoding="utf-8")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".gitattributes")
    git(tmp_path, "commit", "-qm", "start")
    start = git(tmp_path, "rev-parse", "HEAD")
    for who in "ada", "bob":
        git(tmp_path, "checkout", "-q", "-b", who, start)
        p = leave(page)
        write(p, f"Of {who}", who)
        file.parent.mkdir(exist_ok=True)                                        # git takes an empty folder away
        save(p, tmp_path / who).replace(file)
        git(tmp_path, "add", "hw")
        git(tmp_path, "commit", "-qm", who)
    with pytest.raises(AssertionError):
        git(tmp_path, "merge", "ada")
    assert "Of bob" in file.read_text(encoding="utf-8")
    git(file.parent, *theirs.split(), file.name)
    other = file.rename(file.parent / "theirs.toml")
    git(file.parent, *ours.split(), file.name)
    p = leave(built(tmp_path, file))
    assert "1 change taken from theirs.toml." in load(p, other)
    assert {"Of ada", "Of bob"} < {n["title"] for n in notes.load(save(p, tmp_path / "joined")).notes}


def test_git_does_not_make_a_new_note_a_fixed_one(leave, tmp_path):  # noqa: F811
    """On one branch a new note takes the place of the last one, on the other one that is marked as fixed. git goes by the
    lines, so this must be a conflict."""
    first = leave(built(tmp_path))
    name = write(first, "Which fuse?")
    base = send(first, tmp_path, "base")
    path = built(tmp_path, base)
    ada, bob = leave(path), leave(path)
    delete(ada, name)
    choose(bob, name)
    bob.click("#about >> text=Fixed")
    write(ada, "No ground around the crystal")
    with pytest.raises(AssertionError):
        git(tmp_path, "merge-file", send(ada, tmp_path, "ada"), base, send(bob, tmp_path, "bob"))
    text = (tmp_path / "ada.toml").read_text(encoding="utf-8")
    assert "<<<<<<<" in text[:text.index("[versions]")]


def test_a_file_that_was_edited_by_hand_before_the_build_is_no_question(leave, tmp_path):  # noqa: F811
    p = leave(built(tmp_path))
    write(p, "First words")
    path = save(p, tmp_path / "downloads")
    path.write_text(path.read_text(encoding="utf-8").replace("First words", "Better words"), encoding="utf-8")
    built(tmp_path, path)
    again(p)
    assert toast(p) == "" and "Better words" in titles(p) and "First words" not in titles(p)


def test_a_note_that_was_taken_out_of_the_file_by_hand_stays_out(leave, tmp_path):  # noqa: F811
    """Until it is put back, with an editor or by another branch in git."""
    p = leave(built(tmp_path))
    write(p, "Keep this")
    accept(p, CLEARANCE)
    path = save(p, tmp_path / "downloads")
    before = path.read_text(encoding="utf-8")
    for _ in range(2):
        built(tmp_path, without(path, NOTE))
        again(p)
        assert titles(p) == ["Keep this"] and toast(p) == "" and badge(p) == ""
        path.write_text(before, encoding="utf-8")
        built(tmp_path, path)
        again(p)
        assert len(titles(p)) == 2 and toast(p) == "" and badge(p) == ""
    assert NOTE in {n["id"] for n in notes.load(save(p, tmp_path / "last")).notes}


@pytest.mark.parametrize("who", ["I", "a colleague", "somebody in the file beside the board"])
def test_what_one_takes_out_by_hand_and_the_other_one_changes_is_a_question(leave, tmp_path, who):  # noqa: F811
    """Taken out of a file by hand is as good as deleted in the page."""
    path = built(tmp_path, fuse(tmp_path))
    p, other = leave(path), leave(path)
    hand = without(send(other, tmp_path, "hand"), "N-1")
    if who == "I":
        change(other, "N-1", text="2 A")
        p = leave(built(tmp_path, hand))
        said = load(p, send(other, tmp_path, "bob"))
    else:
        change(p, "N-1", text="2 A")
        if who == "a colleague":
            said = load(p, hand)
        else:
            built(tmp_path, hand)
            again(p)
            said = toast(p)
    assert "1 note or decision" in said and titles(p) == (["Which fuse?"] if who == "a colleague" else [])
    p.click("#toast >> text=Look")
    assert "The note is deleted" in window(p) and "2 A" in window(p)
    p.click("dialog >> text=Throw the others away")
    if who == "a colleague":
        assert load(p, hand) == "There is nothing new in hand.toml."


@pytest.mark.parametrize("how", ["loaded", "beside the board"])
def test_a_note_that_was_opened_again_by_hand_and_changed_here_is_a_question(leave, tmp_path, how):  # noqa: F811
    """What it says in the file is what it had said before. Nevertheless somebody says it now."""
    p = leave(built(tmp_path))
    name = write(p, "Which fuse?")
    p.click("#about button:text-is('Fixed')")
    path = send(p, tmp_path, "bob")
    path.write_text(path.read_text(encoding="utf-8").replace('"fixed"', '"open"'), encoding="utf-8")
    change(p, name, text="2 A")
    if how == "loaded":
        assert load(p, path).startswith("bob.toml has another version of 1 note or decision. What was here stays.")
    else:
        built(tmp_path, path)
        again(p)
        assert "1 note or decision changed in the notes file and in this browser. The page shows the file." in toast(p)
    assert state(p, name)[0] == ("fixed" if how == "loaded" else "open") and "two places" in window_of_saving(p)


def test_a_number_that_was_changed_by_hand_is_the_newer_one(leave, tmp_path):  # noqa: F811
    path = tmp_path / "hand.toml"
    path.write_text("[check]\ncapacitor_distance = 8.0\n", encoding="utf-8")
    p = leave(built(tmp_path, path))
    bobs = send(p, tmp_path, "bob")
    bobs.write_text(bobs.read_text(encoding="utf-8").replace("distance = 8", "distance = 5"), encoding="utf-8")
    assert "1 change taken from bob.toml." in load(p, bobs)
    assert notes.load(save(p, tmp_path / "downloads")).capacitor_distance == 5


@pytest.mark.parametrize("odd", ["-zzz12345678", "-fff12345678"])
def test_an_odd_number_in_the_file_does_not_stand_for_what_is_deleted_here(leave, tmp_path, odd):  # noqa: F811
    path = by_hand(tmp_path / "odd.toml", "N-1")
    path.write_text(path.read_text(encoding="utf-8") + f'[versions]\nseen = ["note N-1 {odd}"]\n', encoding="utf-8")
    p = leave(built(tmp_path, path))
    delete(p, "N-1")
    again(p)
    assert titles(p) == [] and badge(p) == "1"


def test_a_sign_off_that_was_taken_back_does_not_return_with_an_older_file(leave, tmp_path):  # noqa: F811
    p = leave(built(tmp_path))
    accept(p, CLEARANCE)
    path = save(p, tmp_path / "downloads")
    take_back(p, CLEARANCE)
    built(tmp_path)                                                             # the file that was saved is not there yet
    again(p)
    built(tmp_path, path)
    again(p)
    assert state(p, CLEARANCE) == OPEN and "1 change from this browser" in toast(p)


def test_who_goes_back_to_an_older_notes_file_goes_back_in_the_history_too(leave, tmp_path):  # noqa: F811
    bob = leave(built(tmp_path, by_hand(tmp_path / "hand.toml", "N-1", "N-2")))
    older = send(bob, tmp_path, "older")
    change(bob, "N-2", text="2 A")
    delete(bob, "N-1")
    p = leave(built(tmp_path, send(bob, tmp_path, "newer")))
    accept(p, CLEARANCE)                                                        # so the browser keeps what it had
    built(tmp_path, older)
    again(p)
    assert titles(p) == ["N-1", "N-2"] and words(p, "N-2") == "" and badge(p) == "1"
    assert toast(p) == "1 change from this browser is not in the notes file yet.\nSave …"


def test_what_was_changed_back_does_not_come_again_with_an_older_file(leave, tmp_path):  # noqa: F811
    hand = by_hand(tmp_path / "hand.toml", "N-1")
    path = built(tmp_path, hand)
    ada, bob = leave(path), leave(path)
    change(ada, "N-1", text="2 A")
    accept(ada, CLEARANCE)
    older = send(ada, tmp_path, "older")
    change(ada, "N-1", text="")
    take_back(ada, CLEARANCE)
    change(bob, "N-1", text="3 A")
    accept(bob, CLEARANCE, "Measured", "Bob")
    for path, text in (send(bob, tmp_path, "bob"), "3 A"), (tmp_path / "bob.toml", "3 A"), (hand, ""):
        built(tmp_path, path)
        again(ada)
        assert toast(ada) == "" and badge(ada) == ""
        assert load(ada, older) == "There is nothing new in older.toml." and words(ada, "N-1") == text


def test_the_file_beside_the_board_counts_also_if_it_was_a_question_before(leave, tmp_path):  # noqa: F811
    """Only the page that was built with it says so, and not an older one that is opened again. And until then the question
    stays, also if the page is loaded again."""
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    change(ada, NOTE, text="2 A")
    change(bob, NOTE, text="3 A")
    bobs = send(bob, tmp_path, "bob")
    load(ada, bobs)
    again(ada)
    assert words(ada) == "2 A" and "1 note or decision changed in two places" in window_of_saving(ada)
    path.rename(tmp_path / "yesterday.html")
    built(tmp_path, bobs)
    again(ada)
    assert words(ada) == "3 A" and badge(ada) == "" and toast(ada) == (
        "1 note or decision changed in the notes file and in this browser. The page shows the file.\nLook")
    ada.click("#toast >> text=Look")
    assert "From this browser" in window(ada) and "2 A" in window(ada)
    old = beside(ada, tmp_path / "yesterday.html")
    assert toast(old) == "" and words(old) == "3 A" and "1 note or decision changed in two places" in window_of_saving(old)


@pytest.mark.parametrize("seen", [False, True], ids=["nobody has seen it", "a colleague has built on it"])
def test_what_was_changed_and_changed_back_is_a_question_only_if_it_was_answered(leave, tmp_path, seen):  # noqa: F811
    path = built(tmp_path, fuse(tmp_path))
    ada, bob = leave(path), leave(path)
    change(ada, "N-1", text="2 A")
    if seen:
        load(bob, send(ada, tmp_path, "ada"))
    change(ada, "N-1", text="")
    change(bob, "N-1", text="2 A, and slow")
    built(tmp_path, save(bob, tmp_path / "bob"))
    again(ada)
    assert ("1 note or decision changed in the notes file and in this browser" in toast(ada)) is seen
    assert words(ada, "N-1") == "2 A, and slow"
