"""What a reviewer does first, in any browser. On GitHub this file also runs in Firefox and in WebKit, the engine of Safari
(KICAD_REVIEW_BROWSER=firefox, =webkit). The other tests of the page run in Chromium alone."""
from test_browser import browser, click, download, file, selected, show, write_note  # noqa: F401

from kicad_review import notes


def test_a_click_lights_up_the_net_in_both_drawings(show, file):  # noqa: F811
    p = show(file)
    assert "4 findings block" in p.inner_text("#verdict")
    for view, x, y, what in [("sheets", 50, 46, ["pin", "R1.1"]), ("board", 25, 20, ["net", "/CH1/OUT"])]:
        click(p, view, x, y)
        assert selected(p) == what
        for name in "sheets", "board":
            assert p.locator(f"#{name} .over path").count(), f"nothing is lit in {name}"
        p.keyboard.press("Escape")
        assert selected(p) is None


def test_every_tab_and_the_list_of_findings_can_be_read(show, file):  # noqa: F811
    p = show(file)
    for tab, there in {"Studies": "212 mV", "Parts": "R_0402", "3D": "From the side", "Changes": "v1.0"}.items():
        p.click(f".tabs >> text={tab}")
        assert there in p.inner_text("main"), tab
    p.keyboard.press("j")
    assert selected(p)[0] == "finding" and p.locator("#about h3").is_visible()


def test_notes_are_kept_by_the_browser_and_saved_as_a_file(show, file, tmp_path):  # noqa: F811
    p = show(file)
    click(p, "board", 38, 31)
    write_note(p, "Look at this")
    assert "5 findings block" in p.inner_text("#verdict")
    p.on("dialog", lambda d: d.accept())                # "leave the page?": the notes are not in a file yet
    p.reload()
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    assert "5 findings block" in p.inner_text("#verdict")
    p.click("#saving")
    saved = notes.load(download(p, lambda: p.click("text=Save the notes file"), tmp_path))
    assert "Look at this" in [n["title"] for n in saved.notes]
