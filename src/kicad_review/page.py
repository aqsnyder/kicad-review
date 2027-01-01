"""Write the review as one HTML file that opens anywhere, needs no network and cannot reach one.

The page is put together from the files in `assets/`: `style.css`, `page.html` (the empty page) and the scripts of
`assets/js/` in the order of their names. The data goes in as JSON: what people may want to read as it is, and the
board, the sheets and the pictures compressed. Text from the project is only ever data. `<` is written as `\\u003c`, so
nothing in a value can end the block it stands in, and the page's content security policy lets no script run but its own
and no request leave the browser.

A file that was cut off says so, wherever it was cut: the data comes last, and after it a mark for the end that the
script misses then. If the script or the style sheet itself was cut, the words of the empty page are still there, before
both.
"""
import base64
import gzip
import hashlib
import json
import re
from importlib import resources
from pathlib import Path

from .errors import ReviewError
from .pagedata import HEAVY
from .project import read_file, write_files
from .text import many, printable

MARK = '<meta name="generator" content="kicad-review'
MARKS = MARK.encode(), b"const REVIEW_DATA = {"             # how a page of this tool is recognised, and one of 0.1.0
KEEP = (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_prl", ".kicad_dru", ".kicad_sym", ".kicad_mod", ".kicad_wks")


def _json(value):
    text = printable(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    text = re.sub(r"(?<!\\)((?:\\\\)*)\\(?:u00[01].|[bf])", "\\1\ufffd", text)     # codes that json has written as letters
    return text.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _allow(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


def _assets():
    """(the style sheet, the empty page, the script) as they go into every page."""
    root = resources.files("kicad_review").joinpath("assets")

    def read(p):
        return p.read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")

    scripts = sorted((p for p in root.joinpath("js").iterdir() if p.name.endswith(".js")), key=lambda p: p.name)
    script = '"use strict";\n(() => {\n' + "\n".join(read(p) for p in scripts) + "\n})();"
    if "</script" in script.lower() or "<!--" in script:
        raise ValueError("a script of the page holds text that would end it")
    return read(root.joinpath("style.css")), read(root.joinpath("page.html")), script


def html(data):
    """The whole page for the data of `pagedata.make`."""
    style, body, script = _assets()
    light = {k: v for k, v in data.items() if k not in HEAVY}
    packed = gzip.compress(_json({k: data[k] for k in HEAVY if k in data}).encode("utf-8"), 9, mtime=0)
    policy = (f"default-src 'none'; script-src {_allow(script)}; style-src {_allow(style)}; img-src data: blob:; "
              f"form-action 'none'; base-uri 'none'")
    variant = f" variant {data['variant']}" if data["variant"] else ""
    title = re.sub(r"[<>&\"]", " ", printable(f"{data['name']}{variant} review"))
    return "\n".join([
        "<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">',
        f'{MARK} {data["tool"]}">', '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="referrer" content="no-referrer">', f"<title>{title}</title>",
        "</head>", "<body>", body, f"<style>{style}</style>", f"<script>{script}</script>",
        f'<script type="application/json" id="data">{_json(light)}</script>',
        f'<script type="text/plain" id="heavy">{base64.b64encode(packed).decode()}</script>',
        '<p id="end" hidden></p>', "</body>", "</html>", ""])


def refuse(path, data=None):
    """A ReviewError if the page may not be written there: it takes the place of an older page only, never of any other
    file, nor of a page with something in it that a person has written and the new `data` does not have."""
    path = Path(path)
    if path.suffix.lower() in KEEP:
        raise ReviewError(f"{path.name} would be a KiCad file: the page must have another name")
    try:
        if path.is_dir():
            raise ReviewError(f"{path} is a folder: name the file to write the page to")
        if path.exists() and not is_page(path):
            raise ReviewError(f"{path} exists and is not a page of kicad-review: it was left as it is")
    except OSError as e:
        raise ReviewError(f"{path} cannot be written: {e.strerror}") from None
    lost = _only_there(path, data) if data else ""
    if lost:
        raise ReviewError(f"somebody has changed {lost} in {path.name}, and {data['notes']['file']} does not have that: "
                          f"give the new page another name with -o. Then choose \"Save the notes file\" in {path.name}, and "
                          f"load that file into the new page with \"Save\"")


def write(data, path):
    """Write the page of the data of `pagedata.make`."""
    refuse(path, data)
    try:
        write_files({Path(path).resolve(): html(data).encode("utf-8")})         # if it is a link, where that leads
    except OSError as e:
        raise ReviewError(f"{path} cannot be written: {e.strerror or e}. Name another file with -o")
    return Path(path)


def is_page(path):
    """Is the file a page of this tool, of any version?"""
    head = read_file(path)[:40_000]
    return any(mark in head for mark in MARKS)


def _only_there(path, data):
    """"2 notes and 1 sign-off": what somebody has written, changed or taken back in the page at `path` before it was saved
    with that (savePage in 75-notes.js), and what the notes of `data` still have as it was before, or as somebody else has
    changed it who did not know of that. "" if there is nothing."""
    def written(some):
        """{("note N-1", "title"): what stands there}, without what is empty."""
        return {(what, key): text for what, its in some if what.startswith(("note ", "decision "))
                for key, text in its.items() if text}

    def in_file(data):
        return written([*((f"note {f['id']}", f["note"]) for f in data["findings"] if f["source"] == "note"),
                        *((f"decision {name}", {**d, "findings": "", "said": said})
                          for d in data["notes"]["decisions"] for name, said in d["findings"].items())])

    now = in_file(json.loads(_json({key: data[key] for key in ("findings", "notes")})))
    try:
        text = read_file(path).decode("utf-8", "replace")
        old = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', text, re.S)[1])
        there, before = written(old["notes"]["now"]), in_file(old)
        known = {*data["notes"]["seen"]}                                        # versions, such as "note N-1 5e3f2a11"
        newer = {version.rpartition(" ")[0] for version in old["notes"].get("seen", []) if version not in known}
    except (ReviewError, OSError, LookupError, TypeError, ValueError, AttributeError, RecursionError):
        return ""                                       # it was not saved with notes, or there is no whole page
    lost = {at[0] for at in {**before, **there} if there.get(at) not in (before.get(at), now.get(at))
            and (at[0] in newer if known else before.get(at) == now.get(at))}
    counts = [(sum(what.startswith(kind) for what in lost), word) for kind, word in (("note", "note"), ("dec", "sign-off"))]
    return " and ".join(many(n, word) for n, word in counts if n)
