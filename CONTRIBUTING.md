# Working on kicad-review

## Set up

```
git clone https://github.com/aqsnyder/kicad-review
cd kicad-review
pip install -e ".[test,browser]"
playwright install chromium        # for the tests of the page
pytest -q -rs
```

Tests that need KiCad or a browser are skipped where there is none, and `-rs` says so. GitHub runs everything: with
Python 3.11 to 3.14, on Windows and macOS, in Chromium, a few also in Firefox and in WebKit (the engine of Safari), in
KiCad's own images of version 9, 10 and 11, and with KiCad 10 on Windows.

| Environment variable | What it does |
|---|---|
| `KICAD_CLI` | The kicad-cli to test with. KiCad's demo projects are expected beside it. |
| `KICAD_REVIEW_DEMOS` | Another folder with KiCad's demo projects. |
| `KICAD_REVIEW_CHROMIUM` | A Chromium to test the page with, instead of Playwright's own. |
| `KICAD_REVIEW_BROWSER` | `firefox` or `webkit`, for `tests/test_browser_any.py`. The other tests of the page need a Chromium. |
| `KICAD_REVIEW_REQUIRE_KICAD=1` | Fail instead of skipping if KiCad, its demo projects, kicad-physics, kicad-spice or ngspice is missing. With `kicad` instead of `1` only the first two count. |
| `KICAD_REVIEW_REQUIRE_BROWSER=1` | Fail instead of skipping if there is no browser. |

`docker run --rm -it -v "$PWD:/w" -w /w --user root kicad/kicad:10.0 bash` is a quick way to a KiCad of any version. Its
image has Python but no pip: `apt-get update && apt-get install --yes python3-pip git` and
`pip install --break-system-packages -e ".[test]"` come first there.

## Where things are

| File | What it does |
|---|---|
| `cli.py` | The command line. |
| `project.py` | Finds the project, reads and writes files and asks git for all the others. |
| `review.py` | Puts one review together and gives its result. |
| `model.py` | The objects everything is read into. Start here. |
| `pcb.py`, `schematic.py`, `nets.py`, `parts.py` | Read the board and the sheets, give every wire its net, join symbols and footprints. |
| `kicad.py` | Every call of `kicad-cli`. |
| `picture.py`, `simple.py`, `solid.py` | KiCad's drawings and 3D export made small for the page; the simplified drawing without KiCad. |
| `curves.py` | Points along circles, arcs and curves, and boxes round points, for all the others. |
| `text.py` | KiCad's ways of writing names and texts, and the small words of this tool's own sentences. |
| `rules.py`, `checks.py`, `studies.py`, `notes.py` | Findings: from KiCad's rules, from the tool's own checks, from the sister tools, from people. |
| `findings.py`, `record.py` | Ids, order and sign-off of findings; the written record. |
| `diff.py`, `tell.py` | Comparing two versions; what `inspect` prints. |
| `pagedata.py`, `page.py`, `assets/` | The data for the page, the page as one file, its scripts and its style. |
| `copied/` | Files taken over from kicad-physics as they are. `copied/SOURCES.json` holds their checksums. Change them there, not here. Only `geometry.py` is our own: it stands in for the shapely of kicad-physics. |

## Rules of the house

- **KiCad draws and judges, this tool links, collects and remembers.** Don't rebuild a rule or a drawing that KiCad can
  make.
- **What was not read or not checked is said.** A reader that meets something it doesn't know adds a sentence to
  `notes`, and a check that could not run is never a pass.
- **No packages.** Python's own library has to be enough to run. Pillow is optional.
- **Text from a design is data.** In the page it goes through `textContent`, never through HTML. `tests/sample.py` puts
  hostile text into every field for that reason.
- **A project can come from anybody.** Read its files with `project.read_file` or `read_text`, write with `write_files`,
  find a program with `program` and ask git with `ask_git`. `tests/test_hostile.py` shows why.
- **Test against KiCad**, not against a copy of the code: positions, areas, nets and findings are compared with what
  `kicad-cli` says about its own demo projects.
- Python 3.11 is the oldest version: no quotes of the same kind inside an f-string's braces.
