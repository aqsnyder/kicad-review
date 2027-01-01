"""KiCad's ways of writing text."""
import pytest

from kicad_review import text
from kicad_review.errors import ReviewError


@pytest.mark.parametrize("code", "\x00 \x08 \x0b \r \x1b \x7f \x85 \x9b \u202a \u202e \u2066 \u2069 \ud800".split(" "))
def test_what_is_an_order_to_the_terminal_or_turns_words_round_is_not_shown(code):
    assert text.printable(f"a{code}b\tΩ\nعربي 🙂") == "a\ufffdb\tΩ\nعربي 🙂"


def test_variables_are_filled_in_also_inside_others():
    names = {"REV": "B", "NAME": "Tag ${REV}", "LOOP": "${LOOP}"}
    assert text.expand("${NAME}, ${rev}, ${UNKNOWN}, $REV, ${LOOP}", names) == "Tag B, ${rev}, ${UNKNOWN}, $REV, ${LOOP}"


def test_variables_that_hold_each_other_many_times_are_refused():
    """A few more of these would fill the memory."""
    names = {"A": "${B}" * 50, "B": "${C}" * 50, "C": "x" * 50}
    with pytest.raises(ReviewError, match="^the text variable C makes a text of more than 100000 letters: correct it"):
        text.expand("${A}", names)


def test_a_number_has_the_right_word():
    assert [text.many(n, "sheet") for n in (0, 1, 2)] == ["0 sheets", "1 sheet", "2 sheets"]


def test_a_value_is_no_pattern():
    assert text.expand("${PATH}", {"PATH": r"C:\new\1"}) == r"C:\new\1"


@pytest.mark.parametrize("written, read", [
    ("/A{slash}B", "/A/B"), ("~{RESET}", "~RESET"), ("V_{IN}^{2}", "VIN2"), ("{unknown}", "{unknown}"), ("a{space}b", "a b"),
    ("{lt}b{gt}", "<b>")])
def test_names_as_people_read_them(written, read):
    assert text.readable(written) == read


@pytest.mark.parametrize("net, short", [
    ("/CM5/BL_GPIO24", "BL_GPIO24"), ("GND", "GND"), ("Net-(U1-Pad3)", "Net-(U1-Pad3)"),
    ("unconnected-(J1-A{slash}B-Pad3)", "unconnected-(J1-A/B-Pad3)"),
    ("/USB/D{slash}P", "D/P"), ("/CH1/~{CS}", "~CS"), ("/", "/")])
def test_the_short_name_of_a_net(net, short):
    assert text.short(net) == short


def test_the_ways_to_write_a_net():
    assert text.spellings("/CH1/A{slash}~{B}") == {"/CH1/A/~{B}", "CH1/A/~{B}", "/CH1/A/~B", "CH1/A/~B", "A/~B"}
    assert text.spellings("GND") == {"GND"}
