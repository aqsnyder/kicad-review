"""Notes and sign-offs in a real browser: nothing that somebody has written may be lost, doubled or put under another name,
whatever happens to the page, the notes file and the browser meanwhile."""
import datetime
import json
import random
import re
from pathlib import Path

import pytest
from sample import EVIL, pictures, review
from test_browser import browser, choose, copied, download, file, seen, selected, show  # noqa: F401
from test_findings import NETS, SAID

from kicad_review import cli, findings, notes, page, pagedata
from kicad_review.errors import ReviewError
from kicad_review.model import Finding

CLEARANCE, OTHER, NOTE = "DRC-clearance-11111111", "DRC-clearance-22222222", "N-00000001"


def built(folder, notes_file=None, name="sample_review.html", **more):
    """The page as `build` makes it with this notes file beside the board."""
    r = review(**more)
    if notes_file:
        r.notes = notes.load(notes_file)
        r.findings = [f for f in r.findings if f.source != "note"]
        r.findings += notes.findings(r.notes, r.board, r.schematic, r.parts)
    data = pagedata.make(r, pictures())
    built.n = getattr(built, "n", 0) + 1
    data["made"] = f"2026-12-31T{built.n // 60:02}:{built.n % 60:02}:00Z"           # each page is made at another time
    return page.write(data, folder / name)


def again(p):
    p.reload()
    p.evaluate("window.kicadReview.ready.then(() => 1)")


def do(p, *steps):
    """Fill or press one after the other: ("reason", "Seen") fills the field, "text" presses the button."""
    for step in steps:
        p.fill(f"dialog [name={step[0]}]", step[1]) if isinstance(step, tuple) else p.click(step)


def test_a_sign_off_does_not_move_the_drawing(show, file):  # noqa: F811
    p = show(file)
    choose(p, OTHER)
    p.locator("#board .view").press("-")
    for _ in range(6):
        p.keyboard.press("-")                                                   # a hand has moved it
    before = seen(p)
    for button in "Accept", "To be fixed":
        do(p, f"#about >> text={button}", ("reason", "Seen"), ("by", "Grace"), "dialog footer .main")
        p.wait_for_selector("dialog", state="detached")
        assert seen(p) == before
        p.click("#about >> text=Open again")
        assert seen(p) == before


def test_the_page_ends_a_sign_off_when_the_check_does(browser):  # noqa: F811
    """Both have the same rule about what was accepted, and it must stay the same."""
    def rule(name, first, last):
        code = (Path(page.__file__).parent / "assets" / "js" / name).read_text(encoding="utf-8")
        return code[code.index(first):code.index(last)]
    words = ["Track of", "too close to", "0.12 mm", "pad 3 of U5", ",", "and", "(", ")", "0.2"] + [
        way for net in NETS for way in (findings.short(net), findings.readable(net))]
    chance = random.Random(1)
    titles = [" ".join(chance.choices(words, k=4)) for _ in range(60)] + [x for then, now, _ in SAID for x in (then, now)]
    numbered = pagedata.Nets({})
    some = [Finding(f"DRC-a-{n}", "drc", "a", "a", "high", title, nets=chance.sample(NETS, 6) if n < 60 else NETS)
            for n, title in enumerate(titles)]
    in_page = [{"source": "drc", "title": f.title, "nets": [*map(numbered, f.nets)]} for f in some]
    js = rule("20-data.js", "const netFull", "const netShort") + rule("75-notes.js", "const numbers", "function stateFrom")
    p = browser.new_page()
    here = p.evaluate(f"([D, some, titles]) => {{ {js} return some.map(f => titles.map(said => stillSays(f, said))); }}",
                      [{"nets": numbered.rows}, in_page, titles])
    p.close()
    there = [[findings._still_says(f, said) for said in titles] for f in some]
    assert here == there and 100 < sum(map(sum, there)) < len(titles) ** 2 / 2


def write(p, title, by="Ada"):
    p.evaluate("window.kicadReview.selectPart(0)")
    do(p, "#about >> text=Add note", ("title", title), ("author", by), "dialog >> text=Add the note")
    return selected(p)[1]


def accept(p, name, reason="Fine for this batch", by="Grace"):
    p.evaluate("id => window.kicadReview.selectFinding(id)", name)
    do(p, "#about >> text=Accept", ("reason", reason), ("by", by), "dialog footer >> text=Accept")


def change(p, name, **fields):
    p.evaluate("id => window.kicadReview.selectFinding(id)", name)
    do(p, "#about >> text=Edit", *fields.items(), "dialog footer >> text=Save")


def save(p, folder):
    p.click("#saving")
    return download(p, lambda: p.click(".act >> text=Save the notes file"), folder)


def load(p, path):
    p.evaluate("document.querySelector('#toast').textContent = ''")       # the one about saving names the same file
    p.click("#saving")
    with p.expect_file_chooser() as c:
        p.click("text=Load a notes file")
    p.evaluate("document.querySelector('#toast').replaceChildren()")        # what it said when it saved names the file too
    c.value.set_files(path)
    p.locator("#toast", has_text=Path(path).name).wait_for()
    return p.inner_text("#toast")


def titles(p):
    return sorted(p.evaluate("window.kicadReview.findings.filter(f => f.source === 'note').map(f => f.title)"))


def state(p, name):
    """What became of a finding: (its state, the reason, by whom)."""
    return tuple(p.evaluate("""id => { const f = window.kicadReview.findings.find(f => f.id === id), d = f.decision || {};
        return [f.status, d.reason || "", d.by || ""]; }""", name))


def window(p):
    return p.locator("dialog[open]").inner_text()


def badge(p):
    return p.inner_text("#saving .badge") if p.locator("#saving .badge").count() else ""


FIRST = "Move R1 " + EVIL


@pytest.fixture
def leave(show):
    """show, for pages that ask before they are left."""
    def one(*args, **options):
        p = show(*args, **options)
        p.on("dialog", lambda d: d.accept())
        return p
    return one


# ---------------------------------------------------------------- several places that change the same notes
def test_the_whole_round_with_the_real_command(show, tiny, capsys):
    """Build, look, sign off, write, save, put the file beside the board, and build again."""
    def run(command, *args):
        return cli.main([command, str(tiny), "--no-kicad", *args])

    (tiny / "tiny.kicad_pro").unlink()                                      # that blocks, and nothing else is wrong
    assert run("build", "-o", str(tiny / "a_review.html")) == 0 and run("check", "--need", "nothing", "--no-record") == 1
    p = show(tiny / "a_review.html")
    accept(p, "check-project", "KiCad's own settings are meant", "Ada")
    name = write(p, "Turn R1 round")
    assert save(p, tiny).name == "tiny.review.toml"
    assert run("build", "-o", str(tiny / "a_review.html")) == 0 and run("check", "--need", "nothing", "--no-record") == 0
    p.reload()
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    assert state(p, "check-project") == ("accepted", "KiCad's own settings are meant", "Ada")
    assert titles(p) == ["Turn R1 round"]
    assert state(p, name)[0] == "open" and p.locator("#saving .badge").count() == 0


def test_two_windows_of_a_page_always_show_the_same_notes(leave, tmp_path):
    path = built(tmp_path)
    one = leave(path)
    two = leave(path, context=one.context)
    write(one, "From window one")
    two.locator(".finding", has_text="From window one").wait_for()
    write(two, "From window two")
    accept(two, CLEARANCE)
    one.locator(".finding", has_text="From window two").wait_for()
    assert state(one, CLEARANCE) == ("accepted", "Fine for this batch", "Grace") and badge(one) == badge(two) == "3"
    for p in (one, two, leave(path, context=one.context)):
        again(p)
        assert len(titles(p)) == 3 and state(p, CLEARANCE)[0] == "accepted"
    save(one, tmp_path / "downloads")
    two.wait_for_selector("#saving .badge", state="detached")


def test_a_window_that_missed_what_the_other_one_wrote_does_not_overwrite_it(leave, tmp_path):
    one = leave(built(tmp_path))
    write(one, "Mine")
    store = one.evaluate("Object.keys(localStorage).find(k => k.startsWith('kicad-review:notes:'))")
    # what another window writes, without the message about it, as in a window that sleeps
    one.evaluate("""key => { const r = JSON.parse(localStorage.getItem(key)); r.stamp = "another";
        r.now.push(["note N-other", {id: "N-other", title: "Theirs", severity: "low", status: "open"}]);
        localStorage.setItem(key, JSON.stringify(r)); }""", store)
    write(one, "Mine too")
    assert {"Mine", "Mine too", "Theirs"} < set(titles(one))
    one.evaluate("""key => { const r = JSON.parse(localStorage.getItem(key)); r.stamp = "another one";
        r.now.find(([key]) => key === "note N-other")[1].title = "Theirs, changed";
        localStorage.setItem(key, JSON.stringify(r)); }""", store)
    one.click("#saving")
    copy = leave(download(one, lambda: one.click("text=Save this page with the notes"), tmp_path / "copy"))
    for p in one, again(one) or one, copy:
        assert {"Mine", "Mine too", "Theirs, changed"} < set(titles(p))


def test_a_note_that_was_changed_in_another_window_meanwhile_is_not_lost(leave, tmp_path):
    path = built(tmp_path)
    one = leave(path)
    two = leave(path, context=one.context)
    one.evaluate("id => window.kicadReview.selectFinding(id)", NOTE)
    one.click("#about >> text=Edit")
    change(two, NOTE, title="Words of window two")
    one.locator("#findings", has_text="Words of window two").wait_for()
    do(one, ("title", "Words of window one"), "dialog footer >> text=Save")
    two.wait_for_timeout(200)
    for p in one, two:                      # both use the same one and ask about the other one
        assert titles(p) == ["Words of window one"]
        do(p, "#saving", "dialog >> text=Look")
        assert "Words of window two" in window(p) and "another window" in window(p)


def test_a_saved_file_that_never_came_to_the_board_is_not_forgotten(leave, tmp_path):
    p = leave(built(tmp_path))
    accept(p, CLEARANCE)
    write(p, "On my list")
    save(p, tmp_path / "downloads")
    assert badge(p) == ""
    again(p)
    assert badge(p) == "" and p.locator("#toast").is_hidden()                 # the same page: all is well
    built(tmp_path)                                                         # built without the file that was saved
    again(p)
    assert state(p, CLEARANCE)[0] == "accepted" and "On my list" in titles(p) and badge(p) == "2"
    assert "2 changes from this browser are not in the notes file yet." in p.inner_text("#toast")


def test_the_page_asks_before_it_is_left_with_something_that_is_in_no_file(show, tmp_path):
    p, asked = show(built(tmp_path)), []
    p.on("dialog", lambda d: (asked.append(d.type), d.accept()))
    choose(p, NOTE)
    again(p)
    assert asked == []
    write(p, "Mine")
    again(p)
    assert asked == ["beforeunload"]
    write(p, "Mine too")
    save(p, tmp_path / "downloads")
    again(p)
    assert asked == ["beforeunload"]
    p.evaluate("window.kicadReview.selectPart(0)")
    p.click("#about >> text=Add note")
    again(p)
    assert asked == ["beforeunload"]                                            # nobody has typed anything yet
    p.evaluate("window.kicadReview.selectPart(0)")
    p.click("#about >> text=Add note")
    p.keyboard.type("Half an hour of work")
    again(p)
    assert asked == ["beforeunload"] * 2


def test_a_page_that_was_built_with_the_saved_file_has_nothing_to_tell(leave, tmp_path):
    p = leave(built(tmp_path))
    accept(p, CLEARANCE)
    name = write(p, "On my list")
    path = save(p, tmp_path / "downloads")
    built(tmp_path, path)
    again(p)
    assert badge(p) == "" and p.locator("#toast").is_hidden() and state(p, CLEARANCE)[0] == "accepted"
    p.keyboard.press("Escape")
    # what is taken out of the file later is out of the page as well
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(rf'\[\[note\]\]\nid = "{name}".*?\n\n', "", text, flags=re.S), encoding="utf-8")
    built(tmp_path, path)
    again(p)
    assert badge(p) == "" and "On my list" not in titles(p) and p.locator("#toast").is_hidden()


def test_what_was_changed_after_the_file_was_saved_goes_on_top_of_it(leave, tmp_path):
    p = leave(built(tmp_path))
    change(p, NOTE, title="First words")
    path = save(p, tmp_path / "downloads")
    change(p, NOTE, title="Second words")
    built(tmp_path, path)
    again(p)
    assert titles(p) == ["Second words"] and badge(p) == "1"
    assert "1 change from this browser is not in the notes file yet." in p.inner_text("#toast")


def test_what_was_changed_in_the_file_and_in_the_browser_is_put_side_by_side(leave, tmp_path):
    p = leave(built(tmp_path))
    change(p, NOTE, text="Ten more lines of mine")
    path = save(leave(built(tmp_path, name="other_review.html")), tmp_path / "downloads")
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('status = "open"', 'status = "fixed"', 1), encoding="utf-8")
    built(tmp_path, path)
    again(p)
    assert "1 note or decision changed in the notes file and in this browser" in p.inner_text("#toast")
    assert state(p, NOTE)[0] == "fixed" and badge(p) == ""                  # the file counts until somebody chooses
    p.click("#toast >> text=Look")
    assert "Ten more lines of mine" in window(p) and "From this browser" in window(p)
    p.click("dialog >> text=Use this one instead")
    assert state(p, NOTE)[0] == "open" and badge(p) == "1"
    again(p)
    p.click("#saving")
    p.click("dialog >> text=Look")
    p.click("dialog >> text=Use this one instead")                          # and back again
    assert state(p, NOTE)[0] == "fixed" and badge(p) == ""
    p.click("dialog >> text=Throw the others away")
    p.click("#saving")
    assert p.locator("dialog >> text=Look").count() == 0


def test_a_page_that_was_saved_with_its_notes_is_a_document_of_its_own(leave, tmp_path):
    path = built(tmp_path)
    p = leave(path)
    write(p, "Note A")
    accept(p, CLEARANCE)
    p.click("#saving")
    copied = download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / "copy")
    q = leave(copied, context=p.context)
    assert "Note A" in titles(q) and state(q, CLEARANCE) == ("accepted", "Fine for this batch", "Grace")
    write(q, "Note C")
    again(p)
    assert titles(p) == sorted([FIRST, "Note A"]) and state(p, CLEARANCE)[0] == "accepted" and badge(p) == "2"
    alone = save(q, tmp_path / "copy")
    assert "1 change taken" in load(p, alone)
    assert "Note C" in titles(p)
    other = leave(copied)                                                   # at a colleague's, who only looks at it
    assert titles(other) == sorted([FIRST, "Note A"])


def test_who_gets_a_page_with_notes_has_changed_nothing_yet_and_gives_back_all_of_them(leave, tmp_path):
    p = leave(built(tmp_path))
    write(p, "Note A")
    accept(p, CLEARANCE)
    p.click("#saving")
    q = leave(download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / "copy"))
    for _ in range(2):
        assert badge(q) == ""
        q.click("#saving")
        assert "This page was sent to you. When you are done, save the notes file and send it back." in window(q)
        assert "not saved" not in window(q) and "beside the board" not in window(q)
        q.keyboard.press("Escape")
        again(q)
    q.click("#verdict")
    assert "as they were when this page was saved, " in window(q)
    q.keyboard.press("Escape")
    untouched = notes.load(save(q, tmp_path / "untouched"))
    assert sorted(n["title"] for n in untouched.notes) == [FIRST, "Note A"]
    assert {id for d in untouched.decisions for id in d["findings"]} == {CLEARANCE, "DRC-silk_overlap-44444444"}
    write(q, "Note C", "Grace")
    assert badge(q) == "1"
    again(q)
    assert badge(q) == "1" and len(titles(q)) == 3
    back = notes.load(save(q, tmp_path / "back"))
    assert badge(q) == "" and "Now send sample.review.toml back" in q.inner_text("#toast")
    assert sorted(n["title"] for n in back.notes) == [FIRST, "Note A", "Note C"] and len(back.decisions) == 2


def test_a_page_that_is_saved_with_its_notes_has_a_name_of_its_own(show, tmp_path):
    """Or the next `build` would be in its way as soon as somebody sends it back."""
    p = show(built(tmp_path, variant="Light/2"))
    for folder in "one", "two":                                             # the second one is a copy of the first copy
        p.click("#saving")
        copy = download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / folder)
        assert copy.name == "sample_Light_2_review_with_notes.html"
        p = show(copy)


def test_the_link_to_a_note_works_only_where_the_note_is_in_the_page(show, tmp_path):
    p = show(built(tmp_path))
    choose(p, NOTE)
    everybody = "Link copied. It works for everybody who has the page"
    assert copied(p) == (f"sample_review.html#finding={NOTE}", everybody + ".")
    name = write(p, "Note A")
    assert copied(p) == (f"sample_review.html#finding={name}", everybody + " with this note in it.")
    p.click("#saving")
    q = show(download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / "copy"))
    choose(q, name)
    assert copied(q)[1] == everybody + "."


def test_building_again_does_not_take_the_place_of_a_page_that_comes_back(leave, tmp_path):
    def copy_of(p):
        p.click("#saving")
        download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / "copy").replace(path)

    path = built(tmp_path)
    copy_of(leave(path))
    built(tmp_path)                                                         # nobody has written anything into that one
    p = leave(path)
    write(p, "Note A")
    accept(p, CLEARANCE)
    copy_of(p)
    with pytest.raises(ReviewError, match="changed 1 note and 1 sign-off in sample_review.html"):
        built(tmp_path)
    assert built(tmp_path, save(leave(path), tmp_path / "downloads")) == path


# ---------------------------------------------------------------- the file of somebody else
def test_loading_the_file_that_was_just_saved_changes_nothing(show, tmp_path):
    p = show(built(tmp_path))
    for title in "ABC":
        write(p, title)
    accept(p, CLEARANCE)
    path = save(p, tmp_path)
    assert badge(p) == ""
    assert "There is nothing new in sample.review.toml" in load(p, path) and badge(p) == ""


def test_an_older_file_of_a_colleague_takes_nothing_back(show, tmp_path):
    p = show(built(tmp_path))
    older = save(p, tmp_path)
    text = older.read_text(encoding="utf-8")
    (tmp_path / "bob.toml").write_text(text + '[[note]]\nid = "N-2"\ntitle = "New of Bob"\nseverity = "low"\n',
                                       encoding="utf-8")
    change(p, NOTE, text="first words\nand the ten lines I wrote since")
    assert "1 change taken from bob.toml" in load(p, tmp_path / "bob.toml")
    its = p.evaluate("id => window.kicadReview.findings.find(f => f.id === id).text", NOTE)
    assert "ten lines I wrote since" in its and "New of Bob" in titles(p)
    p.click("#toast >> text=Undo")
    assert "New of Bob" not in titles(p) and badge(p) == "1"


def test_a_file_that_comes_back_does_not_undo_what_was_changed_meanwhile(leave, tmp_path):
    path = built(tmp_path)
    p, back = leave(path), []

    def bob(q):
        write(q, f"Bob {len(back)}", "Bob")
        back.append(save(q, tmp_path / "bob").rename(tmp_path / f"bob{len(back)}.toml"))

    bob(leave(path))                                                        # Bob has the page as it was built,
    change(p, NOTE, title="My second words")
    accept(p, CLEARANCE)
    window_two = leave(path, context=p.context)
    window_two.click("#saving")
    copy = download(window_two, lambda: window_two.click("text=Save this page with the notes"), tmp_path)
    bob(leave(copy))                                                        # the page with the notes,
    change(p, NOTE, title="My third words")
    q = leave(path)
    load(q, save(p, tmp_path / "third"))
    bob(q)                                                                  # and the notes file
    change(p, NOTE, title="My last words")
    p.evaluate("id => window.kicadReview.selectFinding(id)", CLEARANCE)
    p.click("#about >> text=Open again")                                    # it was a mistake to accept this
    built(tmp_path, save(p, tmp_path / "last"))
    again(p)
    for file in back:
        assert load(p, file) == f"1 change taken from {file.name}.\nUndo"
    assert titles(p) == ["Bob 0", "Bob 1", "Bob 2", "My last words"] and state(p, CLEARANCE)[0] == "open"


@pytest.mark.parametrize("how", ["Save this page with the notes", "Save the notes file"])
def test_the_answers_to_what_went_out_from_here_are_taken(leave, tmp_path, how):
    """Only if two have answered the same, somebody has to choose."""
    path = built(tmp_path)
    p = leave(path)
    which, who = write(p, "Which side is up?"), write(p, "Who closes JP1?")
    p.click("#saving")
    mine = download(p, lambda: p.click(f".act >> text={how}"), tmp_path / "mine")
    bob, cleo = [leave(mine if mine.suffix == ".html" else path) for _ in range(2)]
    if mine.suffix == ".toml":
        load(bob, mine), load(cleo, mine)
    change(bob, which, text="The one with the dot")
    change(cleo, which, text="The one with the fuse")
    change(cleo, who, text="The factory")
    bobs, cleos = (save(q, tmp_path / name).rename(tmp_path / f"{name}.toml") for q, name in ((bob, "bob"), (cleo, "cleo")))
    assert load(p, bobs) == "1 change taken from bob.toml.\nUndo"
    p.click("#toast >> text=Undo")
    assert load(p, bobs) == "1 change taken from bob.toml.\nUndo"
    again(p)
    save(p, tmp_path)
    assert load(p, cleos) == ("1 change taken from cleo.toml. cleo.toml has another version of 1 note or decision. "
                              "What was here stays.\nLook")
    texts = p.evaluate("ids => ids.map(id => window.kicadReview.findings.find(f => f.id === id).text)", [which, who])
    assert texts == ["The one with the dot", "The factory"]


def test_what_a_colleague_has_taken_away_stays_until_somebody_chooses(leave, tmp_path):
    p = leave(built(tmp_path))
    name = write(p, "Which side is up?")
    write(p, "Who closes JP1?")                                             # this shows that Bob had the page with the notes
    accept(p, CLEARANCE)
    p.click("#saving")
    bob = leave(download(p, lambda: p.click("text=Save this page with the notes"), tmp_path / "copy"))
    write(p, "Bob has never seen this")
    for finding, button in (CLEARANCE, "Open again"), (name, "Delete"):
        choose(bob, finding)
        bob.click(f"#about >> text={button}")
    file = save(bob, tmp_path / "bob").rename(tmp_path / "bob.toml")
    assert load(p, file) == "bob.toml has another version of 2 notes or decisions. What was here stays.\nLook"
    assert state(p, CLEARANCE)[0] == "accepted" and "Which side is up?" in titles(p)
    p.click("#toast >> text=Look")
    assert "The note is deleted" in window(p)
    p.click("dialog section:has-text('Nothing is decided') >> text=Use this one instead")
    p.keyboard.press("Escape")
    assert state(p, CLEARANCE)[0] == "open" and load(p, file) == "There is nothing new in bob.toml."


def test_what_was_decided_here_stays_if_a_colleague_cannot_know_of_it(leave, tmp_path):
    """Not only as long as it is in no file. And what was seen once is not asked again."""
    path = built(tmp_path)
    p, bob = leave(path), leave(path)
    accept(bob, CLEARANCE, "Nobody will notice", "Bob")
    first = save(bob, tmp_path / "first")
    choose(p, CLEARANCE)
    do(p, "#about >> text=To be fixed", ("reason", "It will break"), ("by", "Ada"), "dialog footer .main")
    save(p, tmp_path / "mine")
    assert load(p, first) == ("sample.review.toml has another version of 1 note or decision. What was here stays.\nLook")
    save(p, tmp_path / "mine")
    write(bob, "New of Bob", "Bob")
    assert load(p, save(bob, tmp_path / "second")) == "1 change taken from sample.review.toml.\nUndo"
    assert state(p, CLEARANCE) == ("open", "It will break", "Ada") and "New of Bob" in titles(p)


def test_a_decision_of_a_colleague_does_not_replace_mine_without_a_word(show, tmp_path):
    p = show(built(tmp_path))
    accept(p, CLEARANCE, "Measured again on the bench, fine", "Ada")
    (tmp_path / "bob.toml").write_text(f'''[[decision]]
findings = ["{CLEARANCE}", "{OTHER}"]
decision = "fix"
reason = "Move it"
by = "Bob"
date = 2026-11-02
''', encoding="utf-8")
    said = load(p, tmp_path / "bob.toml")
    assert "1 change taken" in said and "bob.toml has another version of 1 note or decision. What was here stays." in said
    assert state(p, CLEARANCE) == ("accepted", "Measured again on the bench, fine", "Ada")
    assert state(p, OTHER) == ("open", "Move it", "Bob")
    p.click("#toast >> text=Look")
    assert "To be fixed by Bob on 2026-11-02: Move it" in window(p)


def test_what_a_colleague_needs_for_a_release_is_taken_over(show, tmp_path):
    p = show(built(tmp_path, notes=None, findings=[f for f in review().findings if f.source != "note"]))
    (tmp_path / "bob.toml").write_text('[check]\nneed = ["drc", "erc", "spice"]\n', encoding="utf-8")
    assert "1 change taken from bob.toml. A release needs drc, erc, spice now." in load(p, tmp_path / "bob.toml")
    assert notes.load(save(p, tmp_path)).need == ["drc", "erc", "spice"]


BASE = '[[note]]\ntitle = "a"\nseverity = "high"\n'


@pytest.mark.parametrize("text, said", [
    (BASE.replace('"high"', '"blokker"'), 'severity "blokker" is not known, use high or medium or low'),
    ('[[note]]\ntitle = "a"\n', "note 1 (“a”) has no severity"), ('[[note]]\nseverity = "low"\n', "note 1 has no title"),
    (BASE + 'parts = "R1"\n', "parts must be a list of texts"), (BASE + "x = 3\n", "only one of x and y"),
    (BASE + 'id = "A"\n' + BASE + 'id = "A"\n', "two notes have the id A"), ("[[notes]]\n", "notes is not known"),
    (BASE + 'id = "A\\u0001"\n' + BASE + 'id = "A\\u0002"\n', "two notes have the id A\ufffd"),
    (BASE + f'id = "{CLEARANCE}"\n', f"a note cannot have the id of a finding ({CLEARANCE})"),       # the page shows one
    (BASE.replace('"a"', '"\\u200b"'), "note 1 (“\u200b”) has no title"),                            # of the two
    (BASE + 'constructor = "x"\n', "constructor is not known"), (BASE + 'status = "accepted"\n', "use open or fixed"),
    ('[[decision]]\ndecision = "accept"\nreason = "x"\nby = "y"\n', "decision 1 names no findings"),
    ('[[decision]]\nfindings = ["a"]\ndecision = "accept"\nreason = "x"\n', "without a reason or without a name"),
    ('[[decision]]\nfindings = ["a"]\ndecision = "accept"\nreason = "x"\nby = "\\u2060"\n', "without a reason or without"),
    ('[[decision]]\nfindings = ["a", "a"]\ndecision = "fix"\n', "a is decided more than once"),
    ('[[decision]]\nfindings = "DRC-a-1"\ndecision = "fix"\n', "findings must be a list of ids"),
    ('[[finding]]\ntitle = "a"\n', "it is a file of kicad-review 0.1"), ("format = 2\n", "format 2 is not known"),
    ('[[note]]\ntitle = "a\n', "line 2: a text has no end"), (BASE + "x = 1e6\ny = 1\n", "x must be a number, as in 12.5"),
    ('[check]\nneed = "drc"\n', '[check]: need must be a list, as in ["drc", "erc"]'),
    ('[check]\nneed = ["drc", "spcie"]\n', '[check]: need "spcie" is not known, use drc or erc or physics or spice'),
    ("[check]\ncapacitor_distance = -2\n", "[check]: capacitor_distance must be more than 0"),
    ("# Notes\r" + BASE.replace("\n", "\r"), "line 1: the lines end in an old way (CR alone)"),
    ('[board]\nfile = "hw/pump.kicad_pcb"\n', "it was written for hw/pump.kicad_pcb, and this is sample.kicad_pcb"),
    ("a = 1\nb = 1\nc = 1\nd = 1\ne = 1\n", "a is not known; b is not known; c is not known; and 2 more")])
def test_a_file_with_a_mistake_is_not_taken_and_the_page_says_why(show, file, tmp_path, text, said):
    (tmp_path / "wrong.toml").write_text(text + '[[note]]\ntitle = "Good"\nseverity = "low"\n', encoding="utf-8")
    p = show(file)
    answer = load(p, tmp_path / "wrong.toml")
    assert answer.startswith("wrong.toml was not taken: ") and said in answer
    assert titles(p) == [FIRST] and badge(p) == ""
    write(p, "Still works")
    assert "Still works" in titles(p)


@pytest.mark.parametrize("name, board, taken", [
    ("pump.review.toml", "", False), ("pump.review (1).toml", "", False), ("pump.review-2.toml", "", False),
    ("Sample.review.toml", "", True), ("sample.review (1).toml", "", True), ("pump.toml", "", True),
    ("pump.review.toml", '[board]\nfile = "sample.kicad_pcb"\n', True)])
def test_a_file_that_does_not_say_its_board_goes_by_its_name(show, file, tmp_path, name, board, taken):
    accepts = f'[[decision]]\nfindings = ["{CLEARANCE}"]\ndecision = "accept"\nreason = "x"\nby = "y"\n'
    (tmp_path / name).write_text(board + accepts, encoding="utf-8")
    p = show(file)
    answer = load(p, tmp_path / name)
    assert state(p, CLEARANCE)[0] == ("accepted" if taken else "open")
    assert taken or answer == (
        f"{name} was not taken: it was written for pump.kicad_pcb, and this is sample.kicad_pcb. If its notes and "
        'decisions are right for this board too, write file = "sample.kicad_pcb" into its table [board]')


def test_a_page_from_a_plain_server_says_why_it_cannot_take_a_note_without_an_id(browser, tmp_path):  # noqa: F811
    """Such a page has no SHA-256. The address is made up, and nothing is asked from the network."""
    html, p = built(tmp_path).read_text(encoding="utf-8"), browser.new_page()
    p.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html"))
    p.goto("http://intranet.example/sample_review.html")
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    (tmp_path / "hand.toml").write_text(BASE, encoding="utf-8")
    assert "hand.toml was not taken: a note in it has no id" in load(p, tmp_path / "hand.toml")
    p.context.close()


def test_a_file_that_notes_py_reads_is_taken_in_the_same_way(show, file, tmp_path):
    text = '''format = 1
[[note]]
title = "Without a number"
severity = "Blocker"
text = """
Two
lines"""
date = 2026-02-28
[[note]]
title = "Fixed"
severity = "med"
status = "Fixed"
sheet = "CH1"
[[decision]]
findings = {"ERC-pin_not_connected-33333333" = "Pin 4"}
decision = "Accept"
reason = "x"
by = "y"
'''.replace("\n", "\r\n")
    path = tmp_path / "hand.toml"
    path.write_bytes(text.encode())
    real = notes.load(path)
    p = show(file)
    assert "3 changes taken" in load(p, path)
    ours = [n for n in notes.load(save(p, tmp_path)).notes if n["id"] != NOTE]
    assert ours == real.notes and ours[0]["severity"] == "high" and ours[0]["text"] == "Two\nlines"
    assert state(p, real.notes[1]["id"])[0] == "fixed"


def test_a_date_that_is_not_in_the_calendar_does_not_spoil_the_file(show, file, tmp_path):
    (tmp_path / "odd.toml").write_text(BASE + 'date = "2026-02-31"\n', encoding="utf-8")
    p = show(file)
    load(p, tmp_path / "odd.toml")
    assert any(n.get("date") == "2026-02-31" for n in notes.load(save(p, tmp_path)).notes)


# ---------------------------------------------------------------- what a note is about
def test_notes_that_were_written_by_hand_keep_their_places_and_nets(show, tmp_path):
    """They are linked by notes.py, and a note that is new in the page by the same rules in JavaScript."""
    path = tmp_path / "hand.toml"
    path.write_text("\n".join(f'[[note]]\nid = "N-{i}"\ntitle = "{i}"\nseverity = "low"\n{x}\n' for i, x in enumerate((
        'parts = ["U1"]', 'parts = ["R2", "R1"]', 'sheet = "CH1"\nx = 75\ny = 70', 'nets = ["OUT"]', 'sheet = "/CH1/"',
        'pins = ["U1.3"]', 'pins = ["U1.3"]\nsheet = "CH1"', 'x = 20\ny = 21\nside = "back"', 'x = 20\ny = 21',
        'sheet = "/"',
        'parts = ["U1"]\nsheet = "CH1"', 'parts = ["X9"]\npins = ["U1.99", "odd"]\nnets = ["NO"]\nsheet = "NO"',
        'parts = ["H1"]', 'nets = ["CH1/OUT", "GND", "/CH1/OUT"]', 'parts = ["U1"]\nsheet = "NO"'))), encoding="utf-8")
    p = show(built(tmp_path, path))
    links = """() => window.kicadReview.findings.filter(f => f.source === "note")
        .map(f => [f.id, f.places, f.parts, f.pins, f.nets])"""
    made = p.evaluate(links)
    assert made[2][1] == [[75000, 70000, -1, 1]] and made[3][4] and made[4][1] == [[105000, 74000, -1, 1]]
    p.evaluate("() => { const {notes} = window.kicadReview; notes.made = new Map(); notes.rebuild(); }")
    assert p.evaluate(links) == made
    p.evaluate("window.kicadReview.selectFinding('N-2')")
    assert p.evaluate("window.kicadReview.sheets.now") == 1


def test_changing_the_words_of_a_note_leaves_its_links_alone(show, tmp_path):
    path = tmp_path / "hand.toml"
    path.write_text(f'[[note]]\nid = "{NOTE}"\ntitle = "x"\nseverity = "low"\nsheet = "CH1"\nnets = ["OUT"]\n',
                    encoding="utf-8")
    p = show(built(tmp_path, path))
    links = "id => { const f = window.kicadReview.findings.find(f => f.id === id); return [f.places, f.nets, f.title]; }"
    before = p.evaluate(links, NOTE)
    change(p, NOTE, title="Better words")
    assert p.evaluate(links, NOTE) == [*before[:2], "Better words"]
    change(p, NOTE, parts="U1")
    assert p.evaluate("id => window.kicadReview.findings.find(f => f.id === id).parts", NOTE) == [2]


def test_a_name_with_a_comma_in_it_is_one_name(show, tmp_path):
    r = review()
    data = pagedata.make(r, pictures())
    net = next(i for i, n in enumerate(data["nets"]) if n[0] == "+3V3")
    data["nets"][net][:2] = ["/PWR_3,3-5V", "PWR_3,3-5V"]
    p = show(page.write(data, tmp_path / "comma_review.html"))
    p.evaluate(f"window.kicadReview.selectNet({net})")
    p.click("#about >> text=Add note")
    assert p.input_value("[name=nets]") == "/PWR_3,3-5V"
    do(p, ("title", "One"), "dialog >> text=Add the note")
    assert p.evaluate("window.kicadReview.findings.find(f => f.title === 'One').note.nets") == ["/PWR_3,3-5V"]
    p.click("#about >> text=Edit")
    do(p, ("nets", "GND, /PWR_3,3-5V,/CH1/OUT, no, such"), "dialog footer >> text=Save")
    assert "Not in this design: no, such. Press the button again" in p.inner_text("#toast")
    p.click("dialog footer >> text=Save")
    its = p.evaluate("window.kicadReview.findings.find(f => f.title === 'One')")
    assert its["note"]["nets"] == ["GND", "/PWR_3,3-5V", "/CH1/OUT", "no", "such"] and len(its["nets"]) == 3


# ---------------------------------------------------------------- sign-off
def test_a_note_is_signed_off_under_the_name_of_whoever_does_it(show, file, tmp_path):
    p = show(file)
    accept(p, NOTE)
    assert "Accepted by Grace on " in p.inner_text("#about") and "Ada" not in p.inner_text("#about .said")
    assert "3 findings block" in p.inner_text("#verdict")
    p.evaluate("window.dispatchEvent(new Event('beforeprint'))")
    row = next(r for r in p.locator("#paper tr").all_inner_texts() if NOTE in r and "Grace" in r)
    assert "Fine for this batch" in row
    saved = notes.load(save(p, tmp_path))
    its = next(d for d in saved.decisions if NOTE in d["findings"])
    assert (its["by"], its["reason"]) == ("Grace", "Fine for this batch") and saved.notes[0]["author"] == "Ada"
    change(p, NOTE, title="The battery can catch fire")                     # that is not what Grace has accepted
    assert "Open again: Grace accepted it when it said" in p.inner_text("#about")
    assert "4 findings block" in p.inner_text("#verdict")


def test_who_signs_off_with_the_words_of_somebody_else_does_it_under_the_own_name(show, file, tmp_path):
    p = show(file)
    accept(p, CLEARANCE, "Seen", "Ada")
    accept(p, OTHER, "Seen", "Grace")
    by = {name: d["by"] for d in notes.load(save(p, tmp_path)).decisions for name in d["findings"]}
    assert (by[CLEARANCE], by[OTHER]) == ("Ada", "Grace")


def test_a_note_that_is_fixed_and_opened_again_is_open(show, file, tmp_path):
    p = show(file)
    accept(p, NOTE)
    path = save(p, tmp_path)                                                # signed off, and then repaired all the same
    path.write_text(path.read_text(encoding="utf-8").replace('status = "open"', 'status = "fixed"'), encoding="utf-8")
    load(p, path)
    assert state(p, NOTE)[0] == "fixed"
    p.click("#about >> text=Open again")
    assert state(p, NOTE)[0] == "open"


def test_enter_in_a_field_of_one_line_is_the_main_button(show, file):
    p = show(file, "#ref=U1")
    p.click("#about >> text=Add note")
    p.keyboard.type("Turn it round")
    p.keyboard.press("Enter")
    p.wait_for_selector("dialog", state="detached")
    assert "Turn it round" in p.inner_text("#about h3")
    choose(p, CLEARANCE)
    p.click("#about >> text=Accept")
    p.keyboard.type("Seen\nby two")                                             # a reason may have more lines than one
    p.keyboard.press("Tab")
    p.keyboard.type("Grace")
    p.keyboard.press("Enter")
    p.wait_for_selector("dialog", state="detached")
    said = p.inner_text("#about .said")
    assert said.startswith("Accepted by Grace on ") and said.endswith(": Seen by two")


def test_the_form_for_a_sign_off_says_what_follows_from_it(show, tmp_path):
    r = review()
    r.findings += [Finding(f"DRC-text-{n}", "drc", "text", "Text too small", "medium", f"Text {n}") for n in range(2)]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))

    def said(button, finding=None):
        if finding:
            choose(p, finding)
        p.click(button)
        text = p.inner_text("dialog[open] p.quiet")
        p.click("dialog[open] >> text=Cancel")
        return text

    one = "#about >> text=Accept"
    assert said(one, CLEARANCE) == "It no longer blocks. It is open again when a number in it changes."
    assert said(one, "DRC-text-0") == "It is open again when a number in it changes."
    assert said(one, NOTE) == "It no longer blocks. It is open again when its title changes."
    many = "One of them is open again when a number in it changes, and a new one of this kind is open."
    assert said(".group:has-text('Clearance violation') .all") == "They no longer block. " + many
    assert said(".group:has-text('Text too small') .all") == many
    fix = "#about >> text=To be fixed"
    assert said(fix, CLEARANCE) == "It stays open and blocks until it is gone."
    assert said(fix, "DRC-text-0") == "It stays open until it is gone."


def test_a_group_is_signed_off_without_what_will_be_fixed(show, file):
    p = show(file)
    p.evaluate("id => window.kicadReview.selectFinding(id)", CLEARANCE)
    do(p, "#about >> text=To be fixed", ("reason", "Move the track"), ("by", "Ada"), "dialog footer >> text=To be fixed")
    do(p, "text=Sign off all 1", ("reason", "Seen"), ("by", "Grace"), "dialog footer >> text=Accept")
    assert state(p, CLEARANCE) == ("open", "Move the track", "Ada") and state(p, OTHER) == ("accepted", "Seen", "Grace")


def test_a_note_that_was_deleted_comes_back_with_its_sign_off(show, file):
    p = show(file)
    accept(p, NOTE)
    p.click("#about >> text=Delete")
    assert titles(p) == []
    p.click("#toast >> text=Undo")
    assert state(p, NOTE) == ("accepted", "Fine for this batch", "Grace") and p.is_hidden("#toast")


def test_a_browser_that_keeps_nothing_says_so(show, file):
    p = show(file)
    p.evaluate("() => { Storage.prototype.setItem = () => { throw new Error('full'); }; }")
    write(p, "Kept nowhere")
    assert "Save the notes file before you close the page" in p.inner_text("#toast") and "Kept nowhere" in titles(p)


@pytest.mark.parametrize("odd", [{"now": 5, "ids": 5}, {"aside": 5, "ids": [5]}, {"aside": [None]}, {"before": 5},
                                 {"undone": [{"ids": [5]}]}])
def test_what_the_browser_kept_and_nobody_understands_does_no_harm(show, file, odd):
    """Every page that is opened from the disk can write there."""
    p = show(file)
    write(p, "x")
    p.evaluate("""odd => Object.keys(localStorage).filter(k => /:(notes|last):/.test(k)).forEach(k =>
        localStorage.setItem(k, JSON.stringify({...JSON.parse(localStorage.getItem(k)), ...odd})))""", odd)
    p.on("dialog", lambda d: d.accept())
    again(p)
    assert titles(p) == [FIRST]


def test_what_a_page_of_an_earlier_day_kept_is_taken_over_although_something_is_missing_in_it(leave, tmp_path):
    p = leave(built(tmp_path))
    write(p, "Kept")
    for anew in False, True:
        p.evaluate("""() => { const k = Object.keys(localStorage).find(k => k.startsWith("kicad-review:notes:"));
            const {stamp, newest, came, now, seen} = JSON.parse(localStorage.getItem(k));
            localStorage.setItem(k, JSON.stringify({stamp, newest, came, now, seen})); }""")
        if anew:
            built(tmp_path)
        again(p)
        (tmp_path / "bob.toml").write_text(f'[[note]]\ntitle = "New {anew}"\nseverity = "low"\n', encoding="utf-8")
        assert load(p, tmp_path / "bob.toml") == "1 change taken from bob.toml.\nUndo" and "Kept" in titles(p)


def test_boards_of_the_same_name_without_a_schematic_have_their_own_notes():
    def key(uuid, **more):
        r = review(**more)
        for i, f in enumerate(r.board.footprints):
            f.uuid = f"{uuid}-{i}"
        return pagedata.key(r)
    assert key("a", schematic=None) != key("b", schematic=None) and key("a", schematic=None) == key("a", schematic=None)
    assert key("a") == key("b"), "with a schematic its root sheet says which project it is"
    assert json.dumps(pagedata.key(review(schematic=None)))


def other_page_numbers(tiny):
    """The sheet below the root is the first page now."""
    root = tiny / "tiny.kicad_sch"
    text = root.read_text(encoding="utf-8")
    assert '(path "/" (page "1"))' in text
    root.write_text(text.replace('(path "/" (page "1"))', '(path "/" (page "3"))'), encoding="utf-8")


def one_more_part(tiny):
    """Its id comes before all others. There is no schematic."""
    board, n = tiny / "tiny.kicad_pcb", iter(range(1, 99))
    text = board.read_text(encoding="utf-8")
    part = re.search(r'(?ms)^\t\(footprint "Tiny:R_0603".*?^\t\)\n', text)[0]
    new = re.sub(r'\(uuid "[^"]+"\)', lambda _: f'(uuid "{next(n):08x}-0000-4000-8000-000000000000")', part)
    board.write_text(text.replace(part, part + new.replace('"R1"', '"R2"')), encoding="utf-8")


@pytest.mark.parametrize("work", [other_page_numbers, one_more_part])
def test_what_is_not_saved_yet_stays_while_somebody_works_on_the_project(leave, tiny, capsys, work):
    def build():
        assert cli.main(["build", str(tiny), "--no-kicad", "-o", str(tiny / "a_review.html")]) == 0
    for sheet in tiny.glob("*.kicad_sch") if work == one_more_part else []:
        sheet.unlink()
    build()
    p = leave(tiny / "a_review.html")
    write(p, "Not saved yet")
    work(tiny)
    build()
    again(p)
    assert titles(p) == ["Not saved yet"] and badge(p) == "1"


def test_the_browser_finds_after_an_update_of_this_tool_what_it_has_kept():
    """A copy of a project under another name has notes of its own, and a page says to the second when it was made."""
    one, two = review(), review()
    two.project.name = "copy"
    first, second = (pagedata.make(r, pictures()) for r in (one, two))
    assert first["key"] == "95812fcccf69" != second["key"] and first["made"].count(":") == 2


def test_who_changes_the_note_of_somebody_else_signs_with_their_own_name(leave, tmp_path):
    p = leave(built(tmp_path))
    accept(p, CLEARANCE, "Seen", "Grace")
    change(p, NOTE, text="2 A")                                                 # Ada has written this note
    choose(p, OTHER)
    p.click("#about >> text=Accept")
    assert p.input_value("dialog [name=by]") == "Grace"


def test_what_somebody_must_say_to_sign_off(leave, tmp_path):
    """A reason and a name. Blanks are none, the next check would refuse the notes file. Signs that nobody sees are left
    out. What will be fixed needs no reason."""
    p = leave(built(tmp_path))
    accept(p, CLEARANCE, " ")
    assert p.inner_text("#toast") == "A reason and a name are needed."
    do(p, ("reason", "\u202aC:\\data.csv "), ("by", "\u200b"), "dialog footer .main")
    assert p.is_visible("dialog")
    do(p, ("by", "Grace"), "dialog footer .main")
    assert state(p, CLEARANCE) == ("accepted", "C:\\data.csv", "Grace")
    choose(p, OTHER)
    do(p, "#about >> text=To be fixed", "dialog footer .main")
    assert p.inner_text("#about .said").startswith("To be fixed by Grace on 20")


def test_a_wrong_name_after_a_wrong_name_is_told_too(leave, tmp_path):
    p = leave(built(tmp_path))
    p.evaluate("window.kicadReview.selectPart(0)")
    do(p, "#about >> text=Add note", ("title", "x"), ("parts", "U99"), "dialog >> text=Add the note", ("parts", "U98"),
       "dialog >> text=Add the note")
    assert "Not in this design: U98" in p.inner_text("#toast")
    p.click("dialog >> text=Add the note")
    assert "x" in titles(p)


def test_a_note_is_dated_when_its_author_has_written_it(leave, tmp_path):
    p = leave(built(tmp_path))
    for by, when in ("Ada", "2026-12-31"), ("Bob", str(datetime.date.today())):
        change(p, NOTE, text=f"By {by}", author=by)
        assert f"Written by {by} on {when}" in p.inner_text("#about")


def test_what_kicad_excludes_is_accepted_whatever_was_accepted_before(leave, tmp_path):
    """In the page as in the check. Ada has accepted it for a number that is another one now."""
    f = next(f for f in review().findings if f.id == CLEARANCE)
    f.status = "accepted"
    f.decision = {"decision": "accept", "reason": "Agreed", "by": "excluded in KiCad", "date": "", "said": ""}
    old = {"decision": "accept", "reason": "Fine", "by": "Ada", "findings": {CLEARANCE: "0.99 mm"}}
    said, = findings.apply([f], [old])
    assert f.decision["reason"] == "Agreed" and "open again" not in said
    p = leave(built(tmp_path, notes=notes.Notes("sample.review.toml", decisions=[old]), findings=[f]))
    assert state(p, CLEARANCE) == ("accepted", "Agreed", "excluded in KiCad")
    choose(p, CLEARANCE)
    p.click("#about >> text=Open again")
    assert "Open it again there" in p.inner_text("#toast") and "Ada" not in p.inner_text("#about .said")


def test_a_sign_off_counts_whatever_the_file_says_about_a_deleted_note_of_this_name(show, tmp_path):
    (tmp_path / "x.toml").write_text(f'[[decision]]\nfindings = ["{CLEARANCE}"]\ndecision = "accept"\nreason = "Fine"\n'
                                     f'by = "Ada"\n[versions]\nseen = ["note {CLEARANCE} -00112345678"]\n', encoding="utf-8")
    p = show(built(tmp_path, tmp_path / "x.toml"))
    assert notes.load(save(p, tmp_path)).decisions[0]["by"] == "Ada"


def test_a_sign_off_holds_for_a_net_with_a_sign_that_nobody_sees(tiny, show, tmp_path):
    """Such a sign comes along when a name is copied from a window of Windows. The page writes another one in its place."""
    for name, old in (("tiny.kicad_pcb", '"/VIN"'), ("tiny.kicad_sch", '(label "VIN"')):
        text = (tiny / name).read_text(encoding="utf-8").replace(old, old.replace("VIN", "V\u202aIN"))
        i = text.find('"Tiny:LED_0603"') if name == "tiny.kicad_pcb" else 0
        (tiny / name).write_text(text[:i] + text[i:].replace('(net 1 "GND")', '(net 2 "/V\u202aIN")', 1), encoding="utf-8")
    check = ["check", "--no-kicad", "--need", "nothing", "--no-record", str(tiny)]
    assert cli.main(check) == 1 and cli.main(["build", "--no-kicad", str(tiny)]) == 0
    p = show(tiny / "tiny_review.html")
    for name in p.evaluate("window.kicadReview.findings.filter(f => f.severity === 'high').map(f => f.id)"):
        accept(p, name)
    save(p, tmp_path).replace(tiny / "tiny.review.toml")
    assert cli.main(check) == 0


def test_what_a_hand_did_not_write_is_not_shown(leave, tmp_path):
    path = tmp_path / "hand.toml"
    path.write_text(f'[[decision]]\nfindings = ["{CLEARANCE}"]\ndecision = "fix"\n', encoding="utf-8")
    p = leave(built(tmp_path, path))
    choose(p, CLEARANCE)
    assert p.inner_text("#about .said").strip() == "To be fixed"


def test_what_the_windows_about_the_notes_say(leave, tmp_path):
    """How many there are, and what a question is about, also if it is no finding or has a name of several words."""
    first, bob = tmp_path / "first.toml", tmp_path / "bob.toml"
    first.write_text('[[note]]\nid = "Fuse 1"\ntitle = "Fuse 1"\nseverity = "low"\n', encoding="utf-8")
    bob.write_text('[check]\nneed = ["drc"]\n', encoding="utf-8")
    p = leave(built(tmp_path, first))

    def saving():
        p.click("#saving")
        text = window(p)
        p.click("dialog footer >> text=Close")
        return text
    accept(p, CLEARANCE)
    accept(p, OTHER)
    assert "can still be read" not in saving()
    change(p, "Fuse 1", title="Which fuse?", text="2 A")
    load(p, bob)
    assert "with 1 note and 2 decisions. 4 changes not saved yet." in (text := saving())
    assert "What was changed or deleted here can still be read in it." in text
    bob.write_text('[check]\nneed = ["drc", "erc"]\n[[note]]\nid = "Fuse 1"\ntitle = "Which fuse?"\nseverity = "low"\n'
                   'text = "3 A"\n[versions]\nseen = []\n', encoding="utf-8")
    assert "another version of 2 notes or decisions" in load(p, bob)
    p.click("#toast >> text=Look")
    questions = p.locator("dialog[open] section")
    one, two = questions.all_inner_texts()
    assert one.startswith("[check] need\nUsed now\ndrc\nFrom bob.toml\ndrc, erc\n")
    assert two.startswith("Which fuse?\nUsed now\nWhich fuse? (minor, open)\n2 A\n") and "\n3 A\n" in two
    for i in 0, 1, 1:                                                           # and back again: they keep their places
        questions.nth(i).locator("button").click()
        assert "From before" in questions.nth(i).inner_text()
        assert [x.split("\n")[0] for x in questions.all_inner_texts()] == ["[check] need", "Which fuse?"]
    p.click("dialog[open] footer >> text=Close")
    change(p, "Fuse 1", text="3 A")                                             # now both say the same
    assert "1 note or decision changed in two places" in saving()
    p.click("#saving")
    do(p, "dialog >> text=Look", "dialog[open] >> text=Throw the others away")
    accept(p, "Fuse 1")
    change(p, "Fuse 1", title="Which one?")                                     # so what was decided does not count any more
    p.click("#about >> text=Fixed")
    assert "with 1 note and 3 decisions" in saving()
    p.click("#about >> text=Delete")                                            # and with it what was decided about it
    assert "two places" not in saving() and "with 0 notes and 2 decisions" in saving()
