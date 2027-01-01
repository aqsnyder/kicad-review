"""KiCad's ways of writing text: variables, escaped characters and bars over names, and net names made short for people.

KiCad fills in ${NAME} when it draws. In names it writes some characters as words, "{slash}" for "/", because the
characters themselves have a meaning there. A bar over a name is written "~{RESET}".
"""
import re

from .errors import ReviewError

LONGEST = 100_000                           # letters: no text of a design is longer
# Codes that a terminal obeys, signs that turn the direction of writing round, and halves of letters
_CODES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
_WORDS = {"slash": "/", "backslash": "\\", "lt": "<", "gt": ">", "colon": ":", "dblquote": '"', "brace": "{",
          "space": " ", "tab": "\t", "return": "\n", "percent": "%", "dollar": "$", "bar": "|", "quote": "'"}


def printable(text):
    """A text as people may get it to see. A name in a design can hold codes that wipe the terminal or that turn words round,
    and so let the tool say something else than it does."""
    return _CODES.sub("\ufffd", text)


def for_xml(text):
    """XML of KiCad as it can be read. A pasted text brings signs into the fields of a part that XML does not allow, and
    KiCad writes them all the same."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "\ufffd", text)


def many(n, word):
    """A number with its word: "1 sheet", "2 sheets"."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def listed(names, most=4, mark=", "):
    """"a, b, c" or, of a long list, "a, b, c, d and 7 more"."""
    return mark.join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def when(stamp):
    """"2026-12-15T06:49:31Z" -> "2026-12-15 06:49 UTC"."""
    return f"{str(stamp)[:16].replace('T', ' ')} UTC" if stamp else "an unknown time"


def expand(text, names):
    """The text with ${NAME} filled in from the dict `names`. What is not there, or is written in another way, stays, as in
    KiCad. A value may hold variables itself."""
    def value(m):
        nonlocal room
        new = str(names.get(m[1], m[0]))
        room -= len(new)
        if room < 0:                        # a few variables that hold each other many times could fill the memory
            raise ReviewError(f"the text variable {m[1]} makes a text of more than {LONGEST} letters: correct it in KiCad")
        return new

    for _ in range(5):
        room = LONGEST
        new = re.sub(r"\$\{([^${}]+)\}", value, text)
        if new == text:
            break
        text = new
    return text


def unescape(name):
    """'/A{slash}B' -> '/A/B': a name as KiCad shows it."""
    return re.sub(r"\{(\w+)\}", lambda m: _WORDS.get(m[1], m[0]), name)


def readable(text):
    """Text without KiCad's markup: '~{RESET}' -> '~RESET', 'V_{IN}' -> 'VIN'."""
    text = re.sub(r"~\{([^{}]*)\}", r"~\1", unescape(text))
    return re.sub(r"[\^_]\{([^{}]*)\}", r"\1", text)


def unconnected(net):
    """Is it the name KiCad gives to a pin that is joined to nothing?"""
    return net.startswith("unconnected-(")


def joins_nothing(net):
    """Is it no net, or such a name?"""
    return not net or unconnected(net)


def short(net):
    """The last part of a net's name, for people: '/CM5/BL_GPIO24' -> 'BL_GPIO24', 'Net-(U1-Pad3)' stays."""
    if net.startswith(("Net-(", "unconnected-(")):
        return readable(net)
    return readable(net.rsplit("/", 1)[-1] or net)


def spellings(net):
    """How people may write a net: as KiCad shows it, with or without the first "/", or only the last part."""
    return {short(net)} | {way for name in (unescape(net), readable(net)) for way in (name, name.lstrip("/"))}
