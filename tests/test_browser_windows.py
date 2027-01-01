"""The same notes in several windows of one browser, also if some of them have a page of an earlier day, have been asleep, or
cannot write into the browser's storage for a while: all of them show the same, and nothing is lost."""
import pytest
from test_browser import browser, choose, file, show  # noqa: F401
from test_browser_notes import (CLEARANCE, NOTE, OTHER, accept, again, badge, built, change, do, leave, load,  # noqa: F401
                                save, state, titles, window, write)
from test_browser_versions import (OPEN, beside, by_hand, delete, fuse, hears, send, take_back, toast, window_of_saving,
                                   words)


def front(p):
    """This window in front of the others. One that lies behind another has a slow clock, and a click there takes long."""
    p.bring_to_front()
    return p


def at_rest(p):
    """Or do the windows of this browser go on answering each other?"""
    kept = []
    for _ in range(2):
        p.wait_for_timeout(100)
        kept.append(p.evaluate("JSON.stringify(Object.entries(localStorage))"))
    return kept[0] == kept[1]


def full(p, yes=True):
    """From now on this window cannot write into the browser's storage, or it can again."""
    p.evaluate("""yes => { window.was = window.was || Storage.prototype.setItem;
        Storage.prototype.setItem = yes ? () => { throw new Error("full"); } : window.was; }""", yes)


def asleep(p, yes=True):
    """A tab that the browser has put to sleep hears nothing of the other windows."""
    p.evaluate("""yes => { const n = window.kicadReview.notes; window.listens = window.listens || n.listen;
        n.listen = yes ? () => {} : window.listens; n.listen(); }""", yes)


def questions(p):
    """[(what is used now, from whom, the other version)] of "Changed in two places"."""
    if "two places" not in window_of_saving(p):
        return []
    do(p, "#saving", "dialog >> text=Look")
    rows = p.evaluate("""[...document.querySelectorAll("dialog section.two dl")].map(x =>
        [1, 2, 3].map(i => x.children[i].innerText))""")
    p.click("dialog footer >> text=Close")
    return [tuple(row) for row in rows]


def test_nothing_is_lost_while_the_browser_is_full(show, file):  # noqa: F811
    p = show(file)
    write(p, "Kept")
    full(p)
    write(p, "One more")
    write(p, "And another one")
    assert {"Kept", "One more", "And another one"} < set(titles(p))


def test_a_browser_that_keeps_nothing_says_so_whatever_comes_first(leave, tmp_path):  # noqa: F811
    """It is said once, and again after the file was saved. No other message may take its place."""
    path, said = built(tmp_path), "This browser does not keep notes."
    ada, bob, cleo, dan = (leave(path) for _ in range(4))
    write(bob, "New of Bob", "Bob")
    for p in ada, cleo, dan:
        full(p)
    first = load(ada, send(bob, tmp_path, "bob"))
    assert "1 change taken from bob.toml." in first and said in first
    ada.evaluate("document.querySelector('#toast').replaceChildren()")
    write(ada, "Mine")
    assert toast(ada).strip() == ""
    delete(cleo, NOTE)
    assert "The note is deleted." in toast(cleo) and said in toast(cleo)
    save(dan, tmp_path / "downloads")
    dan.locator("#toast", has_text="beside the board").wait_for()
    assert said in toast(dan)
    write(dan, "After the file was saved")
    dan.locator("#toast", has_text=said).wait_for()
    assert toast(dan) == said + " Save the notes file before you close the page."


def test_a_browser_that_is_full_for_a_while(leave, tmp_path):  # noqa: F811
    path = built(tmp_path, by_hand(tmp_path / "hand.toml", "N-1", "N-2"))
    two, bob = leave(path), leave(path)
    one = beside(two, path)
    change(bob, "N-2", text="2 A")
    bobs = send(bob, tmp_path, "bob")
    accept(one, OTHER)
    full(one)
    change(one, "N-1", text="2 A")
    change(one, "N-2", text="1 A")
    assert badge(one) == "3"
    save(one, tmp_path / "downloads")
    accept(one, CLEARANCE)
    assert badge(one) == "1"
    load(one, bobs)
    change(front(two), "N-1", text="1 A")
    hears(one, "return window.kicadReview.notes.others().length === 2;", "N-1")
    full(one, False)
    load(two, bobs)
    hears(two, "return f.status === 'accepted';", CLEARANCE)
    assert words(one, "N-1") == words(two, "N-1") and words(one, "N-2") == words(two, "N-2") == "1 A"
    for p in one, two:
        assert [sum(" A" in text for text in row) for row in questions(front(p))] == [2, 2]
    full(one)
    change(front(one), "N-1", text="3 A")
    change(front(two), "N-1", text="4 A")
    hears(one, "return f.text === '4 A';", "N-1")                               # so the other words are a question there
    full(one, False)
    take_back(two, CLEARANCE)
    hears(two, "return window.kicadReview.notes.others().some(a => a.value.text === '3 A');", "N-1")


def test_what_was_done_while_the_browser_was_full_is_told_later(leave, tmp_path):  # noqa: F811
    """That something was undone, written or deleted there, also if the other window has a newer page by then."""
    path = built(tmp_path)
    two, bob = leave(path), leave(path)
    one = beside(two, path)
    write(bob, "New of Bob", "Bob")
    load(one, send(bob, tmp_path, "bob"))
    two.locator("#findings", has_text="New of Bob").wait_for()
    full(one)
    one.click("#toast >> text=Undo")
    full(one, False)
    accept(front(two), CLEARANCE)
    hears(one, "return f.status === 'accepted';", CLEARANCE)
    two.locator("#findings", has_text="New of Bob").wait_for(state="detached")
    assert titles(one) == titles(two) and badge(one) == badge(two) == "1"
    full(one)
    write(front(one), "Mine")
    full(one, False)
    built(tmp_path)
    again(front(two))
    two.locator("#findings", has_text="Mine").wait_for()
    full(front(one))
    delete(one, NOTE)
    gone = send(one, tmp_path, "gone")
    full(one, False)
    assert "another version of 1 note or decision" in load(front(two), gone)
    hears(two, "return !f;", NOTE)                                              # somebody has done that in this browser


def test_a_window_that_has_not_heard_yet_does_not_write_over_what_is_new(leave, tmp_path):  # noqa: F811
    path = built(tmp_path, by_hand(tmp_path / "hand.toml", "N-1", "N-2"))
    two = leave(path)
    one = beside(two, path)
    asleep(two)
    load(one, by_hand(tmp_path / "more.toml", "N-3"))
    one.click("#toast >> text=Undo")                                            # that one never was in the other window
    change(one, "N-1", text="2 A")
    choose(front(two), "N-1")
    two.click("#about >> text=Fixed")
    choose(two, "N-2")
    delete(front(one), "N-2")
    front(two).click("#about >> text=Fixed")
    hears(front(one), "return f && f.status === 'fixed';", "N-2")
    assert words(one, "N-1") == words(two, "N-1") == "2 A" and titles(one) == titles(two) == ["N-1", "N-2"]
    accept(one, CLEARANCE)
    assert CLEARANCE in save(front(two), tmp_path / "downloads").read_text(encoding="utf-8") and badge(two) == ""


def test_a_note_that_was_deleted_or_changed_while_somebody_was_writing_in_it(leave, tmp_path):  # noqa: F811
    """What another window has changed is not lost if that window is closed before."""
    path = built(tmp_path)
    one = leave(path)
    two = beside(one, path)
    choose(two, NOTE)
    two.click("#about >> text=Edit")
    delete(front(one), NOTE)
    two.wait_for_function("!window.kicadReview.findings.some(f => f.source === 'note')")
    do(front(two), ("text", "2 A"), "dialog footer >> text=Save")
    hears(one, "return f && f.text === '2 A';", NOTE)
    front(one).click("#toast >> text=Undo")                                     # there is nothing left to bring back
    one.wait_for_timeout(200)
    assert words(one) == words(two) == "2 A" and questions(front(two)) == []
    two.click("#about >> text=Edit")
    change(front(one), NOTE, text="3 A")
    hears(two, "return f.text === '3 A';", NOTE)
    one.close()
    do(two, ("text", "4 A"), "dialog footer >> text=Save")
    (used, who, other), = questions(two)
    assert "4 A" in used and who == "From another window" and "3 A" in other


def test_a_sign_off_does_not_replace_what_another_window_has_said_meanwhile(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    one = leave(path)
    two = beside(one, path)
    choose(front(one), CLEARANCE)
    do(one, "#about >> text=Accept", ("reason", "Fine"), ("by", "Ada"))
    choose(front(two), CLEARANCE)
    do(two, "#about >> text=To be fixed", ("reason", "It arcs over"), ("by", "Bob"), "dialog footer .main")
    hears(front(one), "return f.decision;", CLEARANCE)
    one.click("dialog footer >> text=Accept")
    assert state(one, CLEARANCE) == ("accepted", "Fine", "Ada")
    assert ["It arcs over" in other for _, _, other in questions(one)] == [True]


def test_windows_with_pages_of_different_days_do_not_answer_each_other_for_ever(leave, tmp_path):  # noqa: F811
    old = leave(built(tmp_path))
    write(old, "Mine")
    path = save(old, tmp_path / "downloads")
    path.write_text(path.read_text(encoding="utf-8") + '[[note]]\ntitle = "By hand"\nseverity = "low"\n', encoding="utf-8")
    new = beside(old, built(tmp_path, path))
    new.wait_for_timeout(100)
    assert at_rest(new)
    name = write(new, "From the new one")
    hears(old, "return f;", name)
    accept(old, CLEARANCE)
    hears(new, "return f.status === 'accepted';", CLEARANCE)
    assert titles(new) == titles(old) and "By hand" in titles(old), "the older window has the notes of the newer page too"


def test_a_page_of_yesterday_shows_what_the_newest_one_knows(leave, tmp_path):  # noqa: F811
    """A window that was not closed, or a copy of the page that is opened again, must not show an older state as if it were
    the last one."""
    old = leave(built(tmp_path, name="yesterday.html"))
    accept(old, OTHER, "Seen", "Ada")
    path = save(old, tmp_path / "downloads")
    path.write_text(path.read_text(encoding="utf-8").replace("Seen", "Seen twice"), encoding="utf-8")
    new = beside(old, built(tmp_path, path, name="today.html"))
    accept(new, CLEARANCE, "Measured", "Ada")
    for p in old, beside(old, tmp_path / "yesterday.html"):
        hears(p, "return f.status === 'accepted';", CLEARANCE)
        assert state(p, OTHER) == ("accepted", "Seen twice", "Ada") == state(new, OTHER) and badge(p) == badge(new) == "1"


def test_an_older_page_says_what_it_lacks_of_the_newest_one(leave, tmp_path):  # noqa: F811
    """It does not hear of that one before somebody has changed something there. So what a colleague has written would not
    be in the file that is saved here."""
    old = leave(built(tmp_path, name="yesterday.html"))
    new = beside(old, built(tmp_path, by_hand(tmp_path / "bob.toml", "N-bob"), name="today.html"))
    write(front(old), "Mine")
    assert "N-bob" in titles(new) and "N-bob" not in titles(old)
    assert "1 note or decision of its notes file is not in this one" in window_of_saving(old)
    load(old, tmp_path / "bob.toml")
    for p in old, front(new):
        assert "A page that was built later" not in window_of_saving(p) and {"N-bob", "Mine"} <= {*titles(p)}


def test_save_without_a_change_takes_nothing_back(leave, tmp_path):  # noqa: F811
    """Not even if another window has changed the note, or deleted it, since the form was opened."""
    one = leave(built(tmp_path))
    two = beside(one, tmp_path / "sample_review.html")
    for act, now in (lambda: change(two, NOTE, text="2 A"), "2 A"), (lambda: delete(two, NOTE), ""):
        choose(front(one), NOTE)
        one.click("#about >> text=Edit")
        front(two)
        act()
        front(one).wait_for_function(
            "([id, now]) => (window.kicadReview.findings.find(f => f.id === id)?.text || '') === now", arg=[NOTE, now])
        one.click("dialog footer >> text=Save")
        assert (words(one) if now else titles(one)) == (now or []) and "two places" not in window_of_saving(one)


def test_a_question_is_open_in_every_window(leave, tmp_path):  # noqa: F811
    """Also in that of an older page, which was built with the words that were changed and changed back since."""
    path = built(tmp_path, fuse(tmp_path), name="monday.html")
    old, bob = leave(path), leave(path)
    change(old, "N-1", text="2 A")
    change(old, "N-1", text="")
    asleep(old)
    beside(old, built(tmp_path, name="tuesday.html"))                           # somebody forgot the notes file
    change(bob, "N-1", text="2 A, and slow")
    new = beside(old, built(tmp_path, save(bob, tmp_path / "bob"), name="wednesday.html"))
    accept(old, CLEARANCE)
    hears(new, "return f.status === 'accepted';", CLEARANCE)
    assert all("two places" in window_of_saving(p) for p in (old, new))


def test_a_question_in_an_older_window_is_no_answer_in_a_page_without_the_note(leave, tmp_path):  # noqa: F811
    """Somebody forgot the notes file at the last `build`. That is not the word of somebody who wants the note to be gone."""
    path = built(tmp_path, fuse(tmp_path))
    old, bob = leave(path), leave(path)
    delete(bob, "N-1")
    new = beside(old, built(tmp_path))
    assert "another version of 1 note or decision" in load(front(old), send(bob, tmp_path, "bob"))
    new.wait_for_timeout(200)
    change(old, "N-1", text="2 A")
    hears(new, "return f && f.text === '2 A';", "N-1")
    for p in old, new:
        (used, _, other), = questions(front(p))
        assert "2 A" in used and other == "The note is deleted"


def test_who_has_deleted_a_note_says_so_in_a_page_without_it_too(leave, tmp_path):  # noqa: F811
    """The page of today has the note that Bob deleted, because Ada has changed it. The next one is built without notes."""
    path = built(tmp_path, fuse(tmp_path))
    ada, bob = leave(path), leave(path)
    change(ada, "N-1", text="2 A")
    delete(bob, "N-1")
    today = beside(bob, built(tmp_path, send(ada, tmp_path, "ada")))
    assert words(today, "N-1") == "2 A" and len(questions(today)) == 1
    new = beside(today, built(tmp_path))
    assert "another version of 1 note or decision" in load(ada, send(new, tmp_path, "bob"))


@pytest.mark.parametrize("day", ["yesterday", "today"])
def test_the_last_words_count_in_every_window(leave, tmp_path, day):  # noqa: F811
    """They were written in a form that was open while another window changed the same note."""
    path = built(tmp_path, fuse(tmp_path))
    one = leave(path)
    two = beside(one, path)
    choose(front(two), "N-1")
    two.click("#about >> text=Edit")
    new = beside(one, built(tmp_path, fuse(tmp_path))) if day == "yesterday" else one
    change(front(one), "N-1", text="2 A")
    hears(new, "return f.text === '2 A';", "N-1")
    hears(two, "return f.text === '2 A';", "N-1")
    do(front(two), ("text", "3 A"), "dialog footer >> text=Save")
    for p in one, two, new:
        hears(front(p), "return f.text === '3 A';", "N-1")
        (used, who, other), = questions(p)
        assert "3 A" in used and who == "From another window" and "2 A" in other


def test_the_newest_page_does_not_say_that_another_one_is_newer(leave, tmp_path):  # noqa: F811
    """What it has from its own notes file is a question, because a form with other words was open in an older window."""
    path = built(tmp_path, fuse(tmp_path))
    old, bob = leave(path), leave(path)
    change(old, "N-1", text="2 A")
    change(bob, "N-1", text="3 A")
    old.click("#about >> text=Edit")
    new = beside(old, built(tmp_path, send(bob, tmp_path, "bob")))
    assert words(new, "N-1") == "3 A"
    hears(old, "return f.text === '3 A';", "N-1")
    do(front(old), ("text", "2 A, slow"), "dialog footer >> text=Save")
    hears(new, "return f.text !== '3 A';", "N-1")
    again(front(new))
    assert words(new, "N-1") == "2 A, slow" and toast(new) == "" and "3 A" in str(questions(new))


@pytest.mark.parametrize("bob", ["changes it", "deletes it"])
def test_an_answer_in_an_older_window_counts_in_the_newest_page_too(leave, tmp_path, bob):  # noqa: F811
    """Nobody has changed anything in that one yet."""
    path = built(tmp_path, fuse(tmp_path))
    old, other = leave(path), leave(path)
    change(other, "N-1", text="3 A")
    if bob == "deletes it":
        other.click("#about >> text=Delete")
    new = beside(old, built(tmp_path, fuse(tmp_path)))
    change(front(old), "N-1", text="2 A")
    load(old, send(other, tmp_path, "bob"))
    do(old, "#toast >> text=Look", "dialog >> text=Use this one instead", "dialog footer >> text=Close")
    new.wait_for_timeout(200)
    for _ in range(2):
        for p in old, new:
            assert words(p, "N-1") == "3 A" if bob == "changes it" else "Which fuse?" not in titles(p)
        hears(old, "return f;", write(front(new), "Something else"))


def test_who_chooses_again_is_heard_in_every_window(leave, tmp_path):  # noqa: F811
    path = built(tmp_path, fuse(tmp_path))
    p, bob = leave(path), leave(path)
    change(p, "N-1", text="2 A")
    change(bob, "N-1", text="3 A")
    other = beside(p, path)
    load(front(p), send(bob, tmp_path, "bob"))
    p.click("#toast >> text=Look")
    for text in "3 A", "2 A", "3 A", "2 A":
        p.click("dialog >> text=Use this one instead")
        other.wait_for_timeout(200)
        assert words(p, "N-1") == words(other, "N-1") == text


def test_a_choice_that_was_made_in_another_window_already_is_not_made_twice(leave, tmp_path):  # noqa: F811
    path = built(tmp_path, fuse(tmp_path))
    one, bob = leave(path), leave(path)
    change(one, "N-1", text="2 A")
    change(bob, "N-1", text="3 A")
    two = beside(one, path)
    load(front(one), send(bob, tmp_path, "bob"))
    hears(two, "return window.kicadReview.notes.others().length;", "N-1")
    for p in one, two:
        do(front(p), "#saving", "dialog >> text=Look")
    for p in one, two:                                                          # the second one still shows the question
        front(p).click("dialog >> text=Use this one instead")
        hears(two, "return f.text === '3 A';", "N-1")
    two.click("dialog >> text=Use this one instead")
    two.click("dialog footer >> text=Close")
    (used, who, other), = questions(two)
    assert "2 A" in used and who == "From before" and "3 A" in other


def test_a_window_that_has_slept_asks_no_more_than_the_others(leave, tmp_path):  # noqa: F811
    """It has missed a sign-off that is a question since. What it has known of its history belongs to that question."""
    path = built(tmp_path, name="monday.html")
    old, bob = leave(path), leave(path)
    other = beside(old, path)
    accept(old, CLEARANCE, "First", "Ada")
    hears(other, "return f.status === 'accepted';", CLEARANCE)
    take_back(other, CLEARANCE)
    hears(old, "return f.status === 'open';", CLEARANCE)
    asleep(old)
    accept(other, CLEARANCE, "Second", "Ada")
    accept(bob, CLEARANCE, "Seen", "Bob")
    take_back(bob, CLEARANCE)
    new = beside(old, built(tmp_path, save(bob, tmp_path / "bob"), name="tuesday.html"))
    asleep(old, False)
    accept(new, CLEARANCE, "Third", "Ada")
    hears(old, "return f.decision && f.decision.reason === 'Third';", CLEARANCE)
    for p in old, new:
        (_, _, other), = questions(front(p))
        assert "Second" in other


def test_what_was_replaced_is_kept_until_somebody_throws_it_away(leave, tmp_path):  # noqa: F811
    """The window says that it is so. Also after the next `build`, and if an older page is opened again."""
    path = built(tmp_path, name="yesterday.html")
    old, bob = leave(path), leave(path)
    change(old, NOTE, text="2 A")
    change(bob, NOTE, text="3 A")
    load(old, send(bob, tmp_path, "bob"))
    do(old, "#toast >> text=Look", "dialog >> text=Use this one instead", "dialog footer >> text=Close")
    new = beside(old, built(tmp_path, save(old, tmp_path / "downloads"), name="today.html"))
    assert words(new) == "3 A" and toast(new) == ""
    for p in old, new, beside(old, path):
        (used, who, other), = questions(front(p))
        assert "3 A" in used and who == "From before" and "2 A" in other and badge(p) == ""
    do(front(new), "#saving", "dialog >> text=Look", "dialog >> text=Throw the others away")
    old.wait_for_function("!window.kicadReview.notes.others().length")


def test_only_what_the_window_has_shown_is_thrown_away(leave, tmp_path):  # noqa: F811
    """Another window gets one more question while this one is asking."""
    path = built(tmp_path)
    one, bob, cleo = leave(path), leave(path), leave(path)
    two = beside(one, path)
    change(front(one), NOTE, text="2 A")
    accept(one, CLEARANCE, "Fine", "Ada")
    change(bob, NOTE, text="3 A")
    accept(cleo, CLEARANCE, "Measured", "Cleo")
    load(one, send(bob, tmp_path, "bob"))
    one.click("#toast >> text=Look")
    load(front(two), send(cleo, tmp_path, "cleo"))
    hears(front(one), "return window.kicadReview.notes.others().length === 2;", NOTE)
    one.click("dialog footer >> text=Throw the others away")
    for p in one, two:
        (_, _, other), = questions(front(p))
        assert "Measured" in other


@pytest.mark.parametrize("way", ["opened again", "still open"])
def test_a_page_that_does_not_show_all_of_its_own_notes_file_says_so(leave, tmp_path, way):  # noqa: F811
    """Of two pages the one that was built later counts, also if its notes file is the older one: a server has built it from
    the commit before. Then the other page is without the words of a colleague, and so is the file that is saved there."""
    path = built(tmp_path)
    ada, bob = leave(path), leave(path)
    write(ada, "From Ada")
    first = save(ada, tmp_path / "ada")
    load(bob, first)
    write(bob, "From Bob", "Bob")
    second = save(bob, tmp_path / "bob")
    built(tmp_path, second)
    again(ada)
    said = "1 note or decision of its own notes file is not among them. If this file is the newer one, load it."
    assert "From Bob" in titles(ada) and "A page that was built later" not in window_of_saving(ada)
    server = beside(ada, built(tmp_path, first, name="from_the_server.html"))
    accept(server, CLEARANCE)
    hears(front(ada), "return f.status === 'accepted';", CLEARANCE)
    if way == "opened again":
        again(ada)
        assert said in toast(ada)
    assert "From Bob" not in titles(ada) and said in window_of_saving(ada)
    load(ada, second)
    assert "From Bob" in titles(ada) and "A page that was built later" not in window_of_saving(ada)


def test_an_older_page_has_the_state_of_the_newest_one(leave, tmp_path):  # noqa: F811
    """Whether it is still open or opened again: also without what only its own notes file had, and what was saved counts
    only if the newest page was built with it."""
    old = leave(built(tmp_path, name="yesterday.html"))
    accept(old, OTHER)
    save(old, tmp_path / "downloads")
    assert badge(old) == ""
    new = beside(old, built(tmp_path, by_hand(tmp_path / "empty.toml"), name="today.html"))
    hears(old, "return !f;", NOTE)
    assert badge(old) == badge(new) == "1"
    older = beside(old, tmp_path / "yesterday.html")
    accept(older, CLEARANCE)
    for p in old, new, older:
        hears(p, "return f.status === 'accepted';", CLEARANCE)
        assert titles(p) == [] and badge(p) == "2"
    save(older, tmp_path / "downloads")
    for p in old, new, older:
        p.wait_for_selector("#saving .badge", state="detached")


def test_a_newer_page_in_which_nobody_has_changed_anything_writes_nothing(leave, tmp_path):  # noqa: F811
    """Or an older window would lose the note about which it has just asked, because the newer page does not have it."""
    path = built(tmp_path, name="yesterday.html")
    old, bob = leave(path), leave(path)
    delete(bob, NOTE)
    new = beside(old, built(tmp_path, by_hand(tmp_path / "empty.toml"), name="today.html"))
    assert "another version of 1 note or decision" in load(front(old), send(bob, tmp_path, "bob"))
    assert at_rest(new) and titles(new) == [] and len(titles(old)) == 1


def test_an_older_page_that_is_still_open_does_not_bring_back_what_is_taken_back(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    old = leave(path)
    write(old, "Mine")
    accept(old, CLEARANCE)
    built(tmp_path)
    new = beside(old, path)
    take_back(new, CLEARANCE)
    hears(old, "return f.status === 'open';", CLEARANCE)
    new.wait_for_timeout(200)
    assert state(new, CLEARANCE) == state(old, CLEARANCE) == OPEN


def test_undo_in_an_older_window_leaves_what_the_newer_page_was_built_with(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    old, bob = leave(path), leave(path)
    write(bob, "New of Bob", "Bob")
    bobs = save(bob, tmp_path / "bob")
    load(old, bobs)
    new = beside(old, built(tmp_path, bobs))
    old.click("#toast >> text=Undo")
    new.wait_for_timeout(200)
    assert all("New of Bob" in titles(p) and badge(p) == "" for p in (old, new)) and toast(new) == ""


def test_undo_in_one_window_is_one_in_all_windows(leave, tmp_path):  # noqa: F811
    """But not of what was changed since. And then the file can be loaded again, in any of them."""
    path = built(tmp_path, by_hand(tmp_path / "hand.toml", "N-1", "N-2"))
    two, bob = leave(path), leave(path)
    one, first = beside(two, path), send(bob, tmp_path, "first")
    change(one, "N-1", text="1 A")
    load(bob, send(one, tmp_path, "ada"))
    for name in "N-1", "N-2":
        change(bob, name, text="2 A")
    write(bob, "New of Bob", "Bob")
    bobs = send(bob, tmp_path, "bob")
    load(one, bobs)
    change(one, "N-2", text="3 A")
    hears(two, "return f.text === '3 A';", "N-2")
    one.click("#toast >> text=Undo")
    hears(front(two), "return f.text !== '2 A';", "N-1")
    accept(two, CLEARANCE)
    hears(one, "return f.status === 'accepted';", CLEARANCE)
    for p in one, two:
        assert words(p, "N-1") == "1 A" and words(p, "N-2") == "3 A" and titles(p) == ["N-1", "N-2"] and badge(p) == "2"
    assert load(front(one), first) == "There is nothing new in first.toml."     # what was known before is known still
    assert load(front(two), bobs) == "2 changes taken from bob.toml.\nUndo"
    hears(one, "return f.text === '2 A';", "N-1")
    assert at_rest(two) and words(two, "N-1") == "2 A" and titles(one) == titles(two) == ["N-1", "N-2", "New of Bob"]


def test_undo_in_an_older_window_gives_the_newest_page_its_own_words_back(leave, tmp_path):  # noqa: F811
    """What was deleted in the older window stays deleted. It has the words of its own page again and not those of the newest
    one, of which it has not heard yet: nobody has changed anything there."""
    bob = leave(built(tmp_path, by_hand(tmp_path / "hand.toml", "N-1", "N-2"), name="yesterday.html"))
    change(bob, "N-1", text="2 A")
    today = built(tmp_path, send(bob, tmp_path, "first"), name="today.html")
    change(bob, "N-1", text="3 A")
    old = leave(tmp_path / "yesterday.html")
    new = beside(old, today)
    for p in bob, front(old):
        delete(p, "N-2")
    bob.click("#toast >> text=Undo")
    load(old, send(bob, tmp_path, "second"))
    hears(new, "return f.text === '3 A';", "N-1")
    old.click("#toast >> text=Undo")
    hears(new, "return f.text !== '3 A';", "N-1")
    assert words(new, "N-1") == "2 A" and words(old, "N-1") == "" and titles(new) == titles(old) == ["N-1"]
    assert badge(new) == badge(old) == "1"


@pytest.mark.parametrize("more", [False, True], ids=["nothing is written there", "something was written there"])
def test_undo_of_a_change_of_a_note_that_only_the_newer_page_has(leave, tmp_path, more):  # noqa: F811
    """The older page has never heard of this note. So what it says of it does not count."""
    path = built(tmp_path)
    old, bob = leave(path), leave(path)
    name = write(bob, "New of Bob", "Bob")
    new = beside(old, built(tmp_path, send(bob, tmp_path, "first")))
    change(bob, name, text="2 B")
    load(front(old), send(bob, tmp_path, "second"))
    hears(new, "return f.text === '2 B';", name)
    if more:
        hears(old, "return f;", write(front(new), "Mine"))
    front(old).click("#toast >> text=Undo")
    hears(new, "return !f || f.text !== '2 B';", name)
    assert "New of Bob" in titles(new) and words(new, name) == "" and badge(new) == ("1" if more else "")


def test_undo_in_an_older_window_brings_back_what_the_file_had_deleted_in_the_newer_one(leave, tmp_path):  # noqa: F811
    path = built(tmp_path)
    old, bob = leave(path), leave(path)
    name = write(bob, "New of Bob", "Bob")
    new = beside(old, built(tmp_path, send(bob, tmp_path, "first")))
    delete(bob, name)
    write(bob, "Another one", "Bob")
    load(front(old), send(bob, tmp_path, "second"))
    hears(new, "return !f;", name)
    old.click("#toast >> text=Undo")
    hears(new, "return f;", name)


def test_undo_in_an_older_window_goes_back_to_what_the_newest_page_came_with(leave, tmp_path):  # noqa: F811
    """What that page has from its own notes file stays. What only the older page had from its file does not come back."""
    path, today = built(tmp_path, name="yesterday.html"), fuse(tmp_path)
    old, bob = leave(path), leave(path)
    load(bob, today)
    change(bob, NOTE, text="2 A")
    assert load(old, send(bob, tmp_path, "bob")).startswith("2 changes taken from bob.toml.")
    new = beside(old, built(tmp_path, today, name="today.html"))
    front(old).click("#toast >> text=Undo")
    new.wait_for_timeout(200)
    assert titles(old) == titles(new) == ["Which fuse?"]


def test_what_is_undone_in_an_older_window_is_no_question_in_the_newer_one(leave, tmp_path):  # noqa: F811
    path = built(tmp_path, name="yesterday.html")
    old, bob, cleo = leave(path), leave(path), leave(path)
    change(bob, NOTE, text="3 A")
    change(cleo, NOTE, text="4 A")
    new = beside(old, built(tmp_path, save(cleo, tmp_path / "cleo"), name="today.html"))
    load(front(old), send(bob, tmp_path, "bob"))
    hears(new, "return window.kicadReview.notes.others().length;", NOTE)
    old.click("#toast >> text=Undo")
    hears(new, "return !window.kicadReview.notes.others().length;", NOTE)
    assert words(new) == "4 A"


def test_undo_in_an_older_window_brings_back_what_the_newer_page_asked_about(leave, tmp_path):  # noqa: F811
    """What came from the file is a question there, because the newer notes file has other words."""
    path = built(tmp_path, fuse(tmp_path))
    old, bob, cleo = leave(path), leave(path), leave(path)
    change(bob, "N-1", text="3 A")
    new = beside(old, built(tmp_path, save(bob, tmp_path / "bob")))
    change(front(old), "N-1", text="2 A")
    load(cleo, send(old, tmp_path, "ada"))
    change(cleo, "N-1", text="4 A")
    assert "1 change taken from cleo.toml." in load(old, send(cleo, tmp_path, "cleo"))
    old.click("#toast >> text=Undo")
    new.wait_for_timeout(200)
    assert words(old, "N-1") == "2 A" and words(new, "N-1") == "3 A"
    (_, _, other), = questions(front(new))
    assert "2 A" in other
