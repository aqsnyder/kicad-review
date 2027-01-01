---
name: kicad-review
description: Review a KiCad 9, 10 or 11 design before it is ordered. Answers whether anything still blocks a release (KiCad's rule checks, study results, notes and sign-offs), looks up parts, pins and nets as JSON, compares two versions, and makes one offline HTML page with the linked schematic, board, 3D view and findings. Use when someone asks to review, check, sign off or compare a KiCad board or schematic, or asks what is connected to what in one.
---

# kicad-review

Install it once, with Python 3.11 or newer. The rule checks and KiCad's drawings need a `kicad-cli` of KiCad 9, 10 or 11.

```bash
pip install "kicad-review[images] @ https://github.com/aqsnyder/kicad-review/archive/refs/heads/main.zip"
```

Run `kicad-review guide` first and follow it: it has the order of work, what blocks a release, the notes file and what
to do when something is refused. In short, with BOARD as the project's folder or one of its files:

```bash
kicad-review status BOARD                  # is the last answer still right? runs nothing
kicad-review check BOARD --no-record       # the answer: exit code 0 nothing blocks, 1 blocked, 2 not checked
kicad-review inspect BOARD --part U3       # a part: its pins with their nets, and what was found about it
kicad-review inspect BOARD --net VBUS      # a net: its pins with what they do, its tracks, vias and zones
kicad-review inspect BOARD --since v1.0    # what has changed since a git revision or a folder
kicad-review build BOARD -o review.html    # the page for people (--since v1.0 also compares)
```

- All of it is short text. `--json` gives data for a program: with `--part` or `--net` it is short as well, for a whole
  design or a whole `check` it can be a megabyte.
- `inspect` runs no rule checks: never report "no errors" from it.
- Report exit code 2 as "not checked", never as passed.
- Write what you found as `[[note]]` in `<board>.review.toml`. Leave signing off (`decision = "accept"`) to the person
  who answers for the design.
