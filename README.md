# kicad-review

**Look through a KiCad design before it is ordered: one page with everything linked, and one answer.**

KiCad checks a design against its rules, and [kicad-physics](https://github.com/aqsnyder/kicad-physics) and
[kicad-spice](https://github.com/aqsnyder/kicad-spice) work out what its copper and its circuits do. This tool brings
their results together with KiCad's own drawings and your notes:

- `kicad-review build` makes **one HTML page** for a design review: every sheet, every board layer, the board in 3D,
  every finding, every study result and every note, linked with each other. It opens in any current browser and needs no
  KiCad and no network, so you can send it to someone who has neither.
- `kicad-review check` gives **one answer**: does anything still stand in the way of a release, so that the board can be
  ordered? It runs KiCad's design and electrical rule checks, reads the studies and your notes, and writes down what was
  checked, what was found, and what was signed off by whom.

![A review page: the sheet and the board of KiCad's demo project "pic_programmer" side by side, a net selected in both,
and the list of findings beside them](docs/page.png)

## What is in the page

| Tab | What it shows |
|---|---|
| Side by side | KiCad's own drawing of every sheet and every layer, in KiCad's standard colours. Click a pin, a wire, a bus, a track, a zone or a part in one view and it lights up in the other, on every sheet and layer it reaches. A bus lights all nets in it. Click again at the same place for what lies below. The bar at the bottom tells about it: the pin and its net, or how long the tracks of a net are. Measure between two points, or from edge to edge of two pieces of copper. |
| Schematic, Board | One of the two alone. |
| 3D | The board with the 3D models KiCad finds, from both sides. A part without a model, or one that is not fitted, is drawn as its outline. |
| Studies | The results of kicad-physics and kicad-spice with their numbers, limits and pictures, and whether they are still about this version of the design. |
| Parts | The parts list of the schematic, as KiCad makes it, part numbers first. Parts that differ in any field never share a line, and the CSV file has every field. A click shows the parts on the board and on their sheets. |
| Changes | With `--since`: what is different from an older version, from swapped pins to the width of a track. |

Beside every tab stands the **list of findings**: what KiCad's rules, the studies, this tool's own checks and people have
found, grouped by kind, each with its place in the drawings. A pale mark there lies on a layer that is not shown. Each of
the buttons **Blocks**, **Look at it** and **Minor** shows its findings alone, and all again with a second click. What
may stay is signed off here, with a name and a reason.

The answer stands at the top, beside the name of the board. A click on it opens what was checked and what was not, in red
where something blocks, and **Show what blocks** leads to those findings.

Keys: **J** and **K** step through the findings, **/** searches, **M** measures, **0** shows the whole board and sheet,
**F** hides the list of findings, and **Esc** lets go of what is selected.

`#ref=U3`, `#net=/CM5/SDA`, `#finding=DRC-clearance-9b661cca` or `#sheet=/CH2/` at the end of the page's address opens
it at that place. **Copy link** in a finding gives you the name of the page with that ending, without the folders of your
computer, for a message to somebody who has the page too.

## Install

```
pip install "kicad-review[images] @ https://github.com/aqsnyder/kicad-review/archive/refs/heads/main.zip"
```

It needs Python 3.11 or newer and no other package. `[images]` adds Pillow, which makes the pictures of studies smaller
in the page. Many Linux systems refuse `pip install` outside a virtual environment: make one first, or write
`pipx install` in its place.

KiCad 9, 10 and 11 are supported (tested with 9.0.9, 10.0.9 and 11.0.0 RC1). The tool uses the `kicad-cli` of
`--kicad-cli`, else of the environment variable `KICAD_CLI`, else the one on the PATH, else the newest that is installed.
An older KiCad does not open the files of a newer one, so it must be at least the version the design was saved with.

If the command is not found, Python's folder of commands is not on the PATH: `python3 -P -m kicad_review` does the same,
on Windows `python -P -m kicad_review`. (`-P` keeps Python from running files of the folder you are in.) After
`pipx install` it is `pipx ensurepath` that helps.

## Use

```
kicad-review build hw/tag-board --open           # makes hw/tag-board/tag-board_review.html
kicad-review check hw/tag-board                  # one answer, and a record in hw/tag-board/tag-board.review/
kicad-review status hw/tag-board                 # is that answer still right? runs nothing
kicad-review inspect hw/tag-board --net VBUS     # what is on this net, as text or with --json
kicad-review guide                               # how to run a review, for a person or an agent
```

Every command takes the project's folder, its project file, its board or its root sheet.

`--variant NAME` reviews one of the design variants of KiCad 10 and newer. Each has a page and a record of its own
(`tag-board_NAME.review/`). The answer names the others, and says what was only checked for the default one: the
electrical rules, the studies, and with KiCad 10 also the design rules.

`kicad-review build --since v1.0` also compares the design with a revision in git, or with a copy in another folder.
`kicad-review inspect --since v1.0` gives these changes as text or with `--json`, and `build --json` says how many they
are.

Commit the record and the notes file. The page can be made again at any time, so keep it out of git (`*_review*.html` in
`.gitignore`).

## The answer

`kicad-review check` prints what was checked and found, and ends with one of three exit codes:

| Exit code | Meaning |
|---|---|
| 0 | Everything that is needed was checked, and nothing blocks. |
| 1 | At least one finding blocks: a finding of severity high that nobody has signed off, or a study that failed, never ran or is out of date. |
| 2 | Something that is needed could not be checked: KiCad was not found, a sheet is missing, a report is about another board, or a file of the design was saved while the check was running. One line on stderr says what. This code also comes if something blocks as well. |

Errors of KiCad's rules block, warnings do not. Some things always block, whatever the project file says about them: a
connection that is not routed, a short circuit, a pin on another net than in the schematic, a part that is missing on
the board or lies beside it, and a part that joins nets there but is not in the schematic. Rules that the project has
switched off are named, because a rule that is off finds nothing. If it is one that no board can do without, such as the
rule for missing connections, that blocks too until somebody signs it off. So does a custom rule or a net class that
lets two nets touch, because KiCad then says nothing about a short circuit between them. `kicad-review guide` lists what
the tool checks itself.

KiCad's design and electrical rules are needed unless you say otherwise: `--need drc,erc,physics,spice` also asks for
the studies, `--need drc` is for a board without a schematic. The notes file can say it once for the project, and
`kicad-review status` goes by what it says there. The self-test of kicad-physics alone is no study of the design: it
only says that the board can be read.

## Notes and sign-off

Press **Note** in the page, click on a pin, a track or a place, and write. A finding or a note that may stay as it is
gets signed off with **Accept**, your name and the reason. **To be fixed** says that it will be repaired: a finding that
blocks goes on blocking until it is gone. Your browser keeps what you write. **Save** gives you the file
`<board>.review.toml`: put it beside the board and commit it. The next page and the next `check` read it, on any computer:

```toml
[check]
need = ["drc", "erc", "physics"]

[[note]]
id = "N-7f3a2c"
severity = "high"               # high blocks a release, medium and low do not
title = "Swap H1 for a bare hole"
parts = ["H1"]

[[decision]]
decision = "accept"
reason = "The antenna needs it, the board house agreed"
by = "Ada"
date = 2026-12-31

[decision.findings]
DRC-clearance-9b661cca = "Track of GND too close to pad 3 of U5 (SDA): 0.12 mm, needs 0.2 mm"
```

A finding keeps its id as long as it is about the same things, so a decision survives a new build. It holds for what was
seen: if those 0.12 mm become 0.05 mm, if it is about another net now, or if a part that was not fitted is fitted after
all, the finding is open again. A decision about a finding that is gone is listed, so that it can be removed.

Several people can work on the notes, and who wrote a note stands beside it. Someone without KiCad gets the page, answers,
and sends the notes file back; **Save** also takes such a file in. What came from the file and what you wrote are joined:
of two versions of a note or a sign-off the newer one is taken. If both of you have changed the same one, or if something
is deleted in the file, the page shows both versions and keeps yours until you choose. After a `git pull`, build the page
again before you save, because the saved file takes the place of the one beside the board. Where both of you have changed
the same one, the new page uses that of the notes file, and yours waits behind **Save**, "changed in two places". If two
branches have both changed the file, let the page join them, not git: `kicad-review guide` tells how.

**Save** can also give you the page with the notes in it (`tag-board_review_with_notes.html`). Whoever gets that one sees
all of them as settled and only their own as not saved. What you have changed or deleted in the page can still be read in
that file by somebody who looks into it. If that must not be, save the notes file, build again and send the new page.
`build` does not write over a page that holds such notes before they are in the notes file. And **Save** gives you the
open findings as text for a GitHub issue.

## In a GitHub workflow

```yaml
on: [push, pull_request]
jobs:
  review:
    runs-on: ubuntu-latest
    container:
      image: kicad/kicad:10.0           # KiCad's own image. Take the version that the board is saved with
      options: --user root
    steps:
      - run: apt-get update && apt-get install --yes --no-install-recommends git python3-pip ca-certificates
      - uses: actions/checkout@v7
      - run: git config --global --add safe.directory "$GITHUB_WORKSPACE"          # so that the record names the commit
      - run: pip install --break-system-packages "git+https://github.com/aqsnyder/kicad-review"
      # KiCad was never started there, so it does not know its own libraries yet and would warn of every part
      - run: |
          settings=~/.config/kicad/$(kicad-cli version | cut -d. -f1).0
          mkdir -p $settings && cp /usr/share/kicad/template/*-lib-table $settings
      - run: kicad-review build hw/tag-board -o tag-board_review.html
      - uses: actions/upload-artifact@v7
        with: {name: review, path: tag-board_review.html}
      - run: kicad-review check hw/tag-board          # the job fails if something blocks
```

[kicad-project-template](https://github.com/aqsnyder/kicad-project-template) has a workflow for all boards of a repository.

## Without KiCad

`build` and `inspect` also work without a KiCad install. The page then shows a simplified drawing made from the files,
without the board's 3D models, and says so. Rule reports made elsewhere can be given with `--drc` and `--erc`:

```
kicad-cli pcb drc --format json --schematic-parity --severity-all --all-track-errors -o drc.json board.kicad_pcb
kicad-cli sch erc --format json --severity-all -o erc.json board.kicad_sch
kicad-review check board.kicad_pcb --drc drc.json --erc erc.json
```

A report that is older than the design is refused. So make it after the checkout, because git gives every file the time
at which it wrote it, and give the file itself and no copy: KiCad 10 and 11 do not write their time zone, so nobody can
tell how old a copy is. The record names each report with its checksum, its date and its version of KiCad.

## What to keep in mind

- **Nothing found is not nothing wrong.** The answer is as good as the rules in the project and the limits in the
  studies.
- **The page holds the whole design.** Whoever has it has the schematic and the layout. It holds no folder names of your
  computer, unless a text on a sheet shows them with `${FILEPATH}` (the page says so then), and it cannot send anything:
  its own security policy forbids every request.
- **You can review a design from somebody else.** The tool runs no program that the project or its git settings name,
  writes nowhere that a link in the project leads to, and takes no picture from outside of the project into the page.
  KiCad itself opens what a design names, as it does when you open the design there.
- **Zones are taken as they were last filled**, in the drawings and in KiCad's rule check alike. Fill them (B in the
  board editor) and save before you ask. A zone that was never filled is a finding that blocks.
- **The simplified drawing is simplified.** It is for looking up, not for judging a layout.
- **Heat and voltage drop are told by number and place.** Every result of a study leads to its spot on the board. A
  coloured map over the copper is not there yet: kicad-physics only makes finished pictures, which are in the tab
  Studies.
- What the reader leaves out of a file is listed in the page and in `inspect`.

## Sister tools

- [kicad-project-template](https://github.com/aqsnyder/kicad-project-template): a repository for KiCad boards with the
  checks of these tools set up
- [kicad-part-importer](https://github.com/aqsnyder/kicad-part-importer): vendors' part files into your library
- [kicad-spice](https://github.com/aqsnyder/kicad-spice): simulations of the circuits drawn in the schematic
- [kicad-physics](https://github.com/aqsnyder/kicad-physics): what the copper of the board does
- [kicad-fab-package](https://github.com/aqsnyder/kicad-fab-package): the files for the board house and the assembly
  house
- [kicad-assembly-kit](https://github.com/aqsnyder/kicad-assembly-kit): drawings and pick lists for the bench

## Licence

[MIT](LICENSE). [CONTRIBUTING.md](CONTRIBUTING.md) says how to run the tests.
