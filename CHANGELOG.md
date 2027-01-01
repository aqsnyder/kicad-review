# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [0.2.0] - 2027-01-01

Rebuilt around one idea: KiCad draws and judges, kicad-review links, collects and remembers.

### Added

- `kicad-review check` runs KiCad's design and electrical rule checks itself, with the comparison of board and
  schematic, reads the studies and the notes, and gives one answer: exit code 0 nothing blocks, 1 something blocks, 2
  something that is needed was not checked. `--need` says what is needed. Rules that the project has switched off are
  named, and those that no board can do without, such as the one for missing connections, block. So do custom rules and
  net classes that let two nets touch, and a file with custom rules that KiCad 9 or 10 has not read because of a mistake
  in it. The pins that the project lets be joined although KiCad usually calls that a conflict are named.
- A record of every check in `<board>.review/`, with the checksums of all files that went into it, and `kicad-review
  status`, which says without running anything whether that answer is still right, and whether it was asked for all that
  the notes file asks for now. Line ends, which git changes between Windows and other systems, do not count.
- Sign-off: a finding is accepted with a name and a reason, in the page or in the notes file, and stays accepted, on
  every run of KiCad, as long as it is about the same parts, fitted or not as they were then, the same pins, nets and
  places, and says the same numbers.
- Notes of several people: what is in the notes file, in the file of a colleague and in the page is joined, also after
  the page was built anew or in several windows. Every note and every sign-off has a history, so the newer version is
  taken, and what was deleted or opened again does not come back with an older file. That holds for what somebody changes
  in the file by hand as well. What two people have changed at the same time is shown side by side, and nothing is thrown
  away unasked.
- The page shows KiCad's own drawing of every sheet and board layer and KiCad's own 3D models, and draws the keep-out
  areas and the zones without copper, which KiCad's drawings leave out. Without KiCad it shows a simplified drawing and
  says so. A click on a bus, on its label or on a net class flag of an area lights all its nets. In 3D, parts that are
  not fitted, also in a design variant, are only outlines.
- Findings are grouped by kind, can be filtered and stepped through with the keyboard, and each leads to its place.
- Checks for what KiCad does not say, or only in one version or as a warning, each listed in `kicad-review guide`:
  parts, references, pins and nets that are not the same on the board and in the schematic, zones that were never filled,
  supply pins without a capacitor near them, parts beside the board, parts that only their value or a field calls not
  fitted, text variables without a value, the example texts of the project template, and more.
- The numbers, limits and pictures of kicad-physics and kicad-spice studies, with whether they are out of date. Where
  a SPICE model is not there to tell, as one that its maker lets nobody pass on, that is said.
- `--since` compares the design with a git revision or another folder: connections, parts, placement, copper, board,
  rules and sheets. It works with every version of KiCad. `build` shows the changes in the page, `inspect` gives them
  as text or as JSON, and `build --json` says how many they are.
- A ruler that measures between two places and from edge to edge of two pieces of copper.
- A project can come from anybody: no program that it or its git settings name is run, nothing is written to where a
  link in it leads, names in it give no orders to the terminal, and files that would never end are refused.
- A run that is stopped, by Ctrl+C, a time limit or a cancelled job, ends KiCad and leaves the project as it was. The
  page and the record are written whole or not at all, and keep their rights.
- Design variants of KiCad 10 and newer (`--variant`), each with a page, a parts list and a record of its own. Its name
  stands beside that of the board. The answer names the variants that were not looked at, and says what was only
  checked for the default one. KiCad 11 also runs its design rules for the variant.
- The pin maps of KiCad 11, with which a symbol fits footprints whose pads are numbered in another way.
- `inspect` tells about single parts and nets (`--part`, `--net`, with a star for the rest of a name): every pin with its
  name, its type and its net, and what was found about them. It names what may have been meant if the design has no such
  part or net.
- Printing, or saving as PDF: what blocks, what would block but was signed off, and all notes in full, the other
  findings and sign-offs by kind, each with its first three, and the parts list. The parts list has the parts and the
  fields of KiCad's own one, and parts that differ in any field share no line. It is also there as a CSV file with every
  field, whole or as it is filtered.
- Links into the page: `#ref=U3`, `#net=/CM5/SDA`, `#finding=...`, `#sheet=/CH2/`. "Copy link" in a finding gives one.
- Tests with every demo project of KiCad 9, 10 and 11 on GitHub, compared with KiCad's own answers, and tests of the
  page in a browser.

### Changed

- The notes file has a new form (`[[note]]`, `[[decision]]`, `[check]`, `[board]`, `[versions]`). Files of 0.1 are still
  read. A word in it that the tool does not know is an error.
- `check` no longer passes when something could not be read or checked, or when a file of the design was saved while it
  was running. Rules, notes or settings of studies that are a link to nothing, as with a submodule that is not checked
  out, are refused.
- What `--json` prints has another form in `build`, `inspect` and `check`. `check --json` was a list of findings, now it
  is the whole answer with the list in `findings`, and "med" is "medium".
- A study that is out of date or was never run blocks a release. In 0.1.0 one that was out of date was a finding of
  severity low.
- Net names are KiCad's own, from its netlist, so every wire that touches a pin has the net KiCad gives it.
- Sheets have the page numbers that the KiCad in use prints on them, also those of an older file, and a sheet that is
  used several times is there once for each use.
- The page cannot reach the network: its own security policy forbids every request.

### Removed

- The animated current flow and the made-up 3D bodies: they showed things nobody had calculated or measured.
- The checks for part numbers, logos and revisions on the silkscreen, which mostly raised false alarms, and the search
  for photos of the board.
- `check --strict`: a finding of severity medium never blocks now. Set the rule to "error" in KiCad, or write a note of
  severity high. And `init-notes`: the page writes the notes file.
- `build --render`, `--no-renders`, `--no-spice` and `--no-physics`, and `inspect --drc`: the page has KiCad's own 3D
  models and every study, and findings are the business of `build` and `check`.

### Fixed

- A board with a slotted hole stopped the tool, a board saved by KiCad 11 was read as empty, and round or curved
  outlines, cut-outs, several boards in one file, edge connectors, custom pads and turned texts were missing or in the
  wrong place.
- A wire on a sheet often led to no net or to a wrong one on the board.
- The units of a symbol were drawn on top of each other, and tables, pictures, curves, hidden pins and the size of
  texts on a sheet were wrong or missing.
- Test pads, mounting holes and jumpers were crossed out as not fitted because they are not in the parts list, and
  references that stand on another layer than the silkscreen counted as printed.
- `check` ended with OK although studies had failed, a board could not be read, or a note had a severity that it did
  not know.
- Notes written in the page were lost when it was closed, and a saved notes file held copies of the tool's own
  findings.
- Text from a design or a notes file could run as a script in the page, and the page held folder names of the computer
  that made it.
- `-o` wrote over any file, the board included. Now it writes only over an older page of this tool, and not if that
  holds notes that are not in the notes file.

## [0.1.0] - 2026-12-28

### Added
- Zero-dependency Python 3.11+ CLI (`kicad-review build`, `inspect`, `check`, `init-notes`, `guide`) for KiCad 9, 10, and 11 projects.
- Multi-sheet recursive `.kicad_sch` parser with wire/label/power net tracing, multi-unit symbol support, and `${VAR}` expansion.
- Multi-layer `.kicad_pcb` parser supporting arbitrary copper layer counts, stackup thickness and soldermask color, SMD/PTH/NPTH/custom pads, vias, copper zones, and silkscreen.
- Self-contained offline HTML review workbench (zero external CDN dependencies) with:
  - Side-by-side interactive **Schematic ↔ PCB** cross-probing (Top, Bottom Mirrored, X-Ray, and per-layer toggles).
  - Animated **Electricity & Signal Flow** overlay across schematic wires and routed PCB copper.
  - Interactive **3D Board** tab (orbit, tilt, zoom, exploded stackup slider, cross-probe highlight) plus automatic photo render gallery.
  - Auto-discovered **`kicad-spice`** simulation viewer with waveform plots, pass/fail limits, SHA-256 freshness badge, and subcircuit highlighting.
  - Auto-discovered **`kicad-physics`** study viewer (thermal, DC rails, loops, return paths, clearance, impedance, keep-outs) with one-click `(x, y)` hotspot jump onto the PCB.
  - Searchable grouped **BOM** tab with batch component highlighting.
  - Built-in pre-fab sanity checks (`checks.py`), optional `board.review.toml` / DRC / ERC ingestion, and in-browser review pinning with GitHub Issue Markdown and TOML export.
- Model-agnostic `SKILL.md` and `kicad-review guide` so any human or AI assistant (Claude, Antigravity, Codex, etc.) can inspect boards and drive review notes.
