# Running a review with kicad-review

For a person or an agent working on a KiCad design. `kicad-review guide` prints this text.

## The order of work

1. **Save everything in KiCad** and close the files, or save them again after the last change. Only what is in the files
   is reviewed, and if a file is saved while the check is running there is no OK. Zones are read as they were last
   filled: press B in the board editor before you save.
2. **See what is there.** `kicad-review status BOARD` says, without running anything, whether the last answer passed and
   whether the design has changed since. `kicad-review inspect BOARD` tells what the design is made of.
3. **Bring the studies up to date**, if the project has any: `kicad-physics status <board>.kicad_pcb` and
   `kicad-spice status ROOT.kicad_sch` say which ones are not. A study that is out of date blocks the release.
4. **Ask.** `kicad-review check BOARD --no-record` runs KiCad's rule checks and gives the answer without writing
   anything. Exit code 0: nothing blocks. 1: something blocks. 2: something that is needed was not checked. A run that
   is stopped with Ctrl+C or by the system leaves the project as it was (130 or 143).
5. **Look.** `kicad-review build BOARD --open` makes the page. Go through the findings one by one (J and K step through
   them): change the design, or sign the finding off.
6. **Write notes** about what no tool can find, in the page or in the notes file.
7. **Record it.** `kicad-review check BOARD` writes `<board>.review/`. Commit it with the design and the notes file, so
   that the record's checksums match the files beside it.

BOARD is the project's folder, its `.kicad_pro`, its `.kicad_pcb` or its root `.kicad_sch`. In the name of a file,
`<board>` is the name of the board without its ending, as in `hw/tag-board/tag-board.review.toml`.

## What blocks a release

| What | Why it can't be waved through |
|---|---|
| An error of KiCad's design or electrical rules | It is signed off with a name and a reason, or repaired. |
| A connection that is not routed, a short circuit, a pin on another net than in the schematic, a part that is missing on the board or lies beside it, a part that joins nets there and is not in the schematic | Blocks even where the project file calls it a warning. Copper that touches a zone of another net is a short circuit too, although KiCad calls it a clearance of 0. |
| More violations of one kind than KiCad lists (199, of clearances and missing connections 499), if there can be errors among the rest | Nobody can sign off what is not listed. |
| A rule that is switched off in the project although no board can do without it: missing connections, missing parts, other nets than in the schematic, short circuits, crossing tracks, clearance | KiCad would say nothing about the worst mistakes. |
| A custom rule or a net class that lets two nets touch: a clearance of 0, or a custom rule for the clearance with the severity ignore or exclusion. A file with custom rules that cannot be read | KiCad would say nothing about a short circuit there. If an antenna or a net tie needs the rule, sign it off with the reason. |
| The project file (`.kicad_pro`) is missing | KiCad would check with its standard rules instead of yours. |
| A zone that was never filled, a board outline that is not closed or crosses itself | The files for the board house would be wrong. |
| A study that failed, did not finish, was never run or is about an older version | Repair it, run it again, or sign it off. |
| A study whose record is of a newer form than this version of kicad-review knows | Something in it may be missing here. Use a newer kicad-review, or sign it off. |
| A note of severity high that is open | Somebody wrote that it must be seen to. |

Warnings are of severity medium: they are listed, they do not block. A decision "fix" says that a finding will be
repaired: one that blocks goes on blocking until it is gone, and one that does not block still does not. The report
names both with the reason. An answer needs KiCad's design and electrical rules (`drc,erc`). `--need
drc,erc,physics,spice` also asks for the studies, and `need` in the notes file says it for the project. The self-test of
kicad-physics alone is not enough for `physics`: it only says that the board can be read.

## What this tool checks itself

KiCad's rules do the main part. These checks add what KiCad does not say, or only in one of its versions, or only as a
warning. What KiCad has found already is not listed twice.

| What | Severity | More about it |
|---|---|---|
| Project file that is missing | high | There is no `.kicad_pro` with the name of the board. |
| Sheet file that is missing | high | Or it cannot be read. Without all sheets `check` gives no answer. |
| Outline of the board is not closed | high | Or the board has none, or lines of it cross. Who accepts it accepts these places and no others. |
| Copper zone that was never filled | high | Medium if it is a part of a footprint: KiCad does not fill those. |
| Part that is not on the board | high | |
| Part with another reference on the board | high | The same part, by the id that KiCad gives it. KiCad itself goes by the reference and calls it missing. |
| Part that is not in the schematic | high | If it joins two nets or more. One on a single net, such as a test point, is medium. Tick "Not in schematic" in the properties of a footprint that is meant to be on the board alone. |
| Pin that is not joined as in the schematic | high | Its pad is on another net, or it has no pad. |
| Plated hole through a metal core | high | It shorts its net to the core unless the board house insulates it. |
| Part beside the board | high | None of its pads lies on the board. Medium if it is not fitted or not in the schematic. |
| Parts with the same reference | medium | The parts list and the placement file cannot tell them apart. |
| Supply pin without a capacitor near it | medium | Within 8 mm, or what `capacitor_distance` in the notes file says. The pin of a converter for its coil (SW, LX, PH, PHASE) is not one. |
| Through-hole connector on a thick board | medium | From 2.2 mm on the pins of many connectors are too short. |
| Part that only words call not fitted | medium | Its value says "DNP", or a field such as Populate says 0. KiCad does not know these words, so the part would be ordered and placed. |
| Plated mounting hole without a net | low | Medium on a board with a metal core. |
| Capacitor that is kept apart from the ground zone | low | Its pad or its footprint is set to have no connection to zones. |
| Parts without a printed reference | low | One finding for all of them. |
| Text variable without a value | low | In a title block or a label. |
| Block diagram that is not drawn yet | low | The sheet still holds the note of kicad-project-template. |
| Example text of the project template | low | |

## Before you trust the answer

- **Read what was not checked.** The report lists every check with its state, the design variants that were not looked
  at, every rule that the project has switched off, the custom rules that let everything pass that they are about, and
  the pins that the project's Pin Conflicts Map lets be joined although they are a conflict in every new project. What
  this project has changed stands first, what KiCad has switched off in every new project comes last. "0 findings" of a
  rule that is off means nothing.
- **Give reports only if you must.** `--drc FILE` and `--erc FILE` take reports made elsewhere, as JSON, in millimetres.
  A report that is about other files is refused. A report without the comparison of board and schematic is accepted
  (`kicad-cli pcb drc` compares them with `--schematic-parity`). This tool then compares parts, pins and nets itself,
  but not values and footprints, and the answer says so. Where it matters it also says what no report tells: whether
  KiCad was asked for all errors of each track (`--all-track-errors`), and for which variant it was run. KiCad writes
  the name of the board file into a report, but no checksum. So a report of another copy of this board, such as one
  from another branch, is taken if it is newer than the files here. If nothing in it names an item of this board, the
  answer says so. Its time is that at which KiCad had finished: save nothing while KiCad makes it.
- **A SPICE model can be missing.** Many makers let nobody pass their models on, so they are not in the repository, and
  not on GitHub. Nobody can tell there whether such a model has changed since its circuit was simulated. That is a
  finding of severity medium, if the sheets and the settings are the same as then.
- **KiCad must know its libraries.** Where it was never started, as in its image on GitHub, it warns of every part whose
  library it does not know. The README shows the line that is missing there.
- **The version of KiCad matters.** An older KiCad cannot open the files of a newer one. A newer one checks more rules,
  so its list can be longer, and it reads some things of an older file in its own way: where two sheets have one page
  number, KiCad 10 and 11 give the second one another. Sheets, names and findings are those of the KiCad that is in use.
- **Nothing found is not nothing wrong.** Use the page for what rules can't see: is the pin-out of a connector mirrored,
  can the part be soldered there, does the text on the board say what it should?

## Looking things up (for agents)

Ask for what you need. The answer is a short text:

```
kicad-review inspect BOARD                       # what the design is made of, and what this tool has found in it
kicad-review inspect BOARD --part U3             # one part: value, fields, place, every pin with its net
kicad-review inspect BOARD --part 'J*'           # all connectors
kicad-review inspect BOARD --net VBUS --net GND  # who is on these nets, on which layers, how long, how wide
kicad-review inspect BOARD --since v1.0          # what has changed since then, as in "Comparing versions"
kicad-review check BOARD --no-record             # the answer, with everything that blocks
```

With `--part` and `--net` it also says what this tool has found about them. `--json` prints the same as data. For one
part or net that is short too. For a whole design (the sheets, the parts and the nets with their pins, the studies with
their tables, the findings) and for `check` (every finding of KiCad's rules) it can be a megabyte.

Nets have the names that KiCad's files give them: `/VPP{slash}MCLR` is the net that KiCad shows as `/VPP/MCLR`, and
`--net` takes both, or the last part, `VPP/MCLR`, or the beginning, `'VPP*'`. Places are in millimetres in KiCad's own
frame, so `x` and `y` are what KiCad shows at the bottom of its window, and `box_mm` is the left, top, right and bottom
edge of the board. `sheet` is the path of a sheet, `/` is the root sheet. Every finding has an `id` that stays the same
as long as the finding is about the same things; use it in decisions. Read `warnings` too: they say what could not be
read.

`inspect` runs no rule checks. Don't report "no errors" from it: that needs `check`.

## The notes file

`<board>.review.toml` lies beside the board. The page writes it (**Save**), and it can be written by hand:

```toml
format = 1

[board]
file = "tag-board.kicad_pcb"      # the board it is for. Without this line the name of the notes file says it

[check]
need = ["drc", "erc"]             # what must have been checked: also "physics" and "spice"
capacitor_distance = 8.0          # mm: how far a supply pin's nearest capacitor may be away

[[note]]
id = "N-7f3a2c"                   # never changes; without one it is made from the title
status = "open"                   # open or fixed. To accept a note, name its id in a decision
severity = "high"                 # high blocks, medium and low do not
title = "Swap H1 for a bare hole"
text = "The plated hole joins the case to GND at a second place."
suggestion = "Use MountingHole_3.2mm_M3 without a pad."
author = "Ada"
date = 2026-12-31
parts = ["H1"]                    # what it is about: the page lights these up
pins = ["U1.3"]
nets = ["/CM5/BL_GPIO24"]
x = 118.55                        # and where it is, on the board (side = "front" or "back")
y = 65.82
side = "front"                    # or on a sheet: sheet = "/CH2/"

[[decision]]
decision = "accept"               # accept: it may stay. fix: it will be repaired. What blocks still blocks until then
reason = "The antenna needs it, the board house agreed"
by = "Ada"
date = 2026-12-31

[decision.findings]               # the id of each finding or note, and its title as it was then
DRC-clearance-9b661cca = "Track of GND too close to pad 3 of U5 (SDA): 0.12 mm, needs 0.2 mm"
DRC-clearance-41d0a7f2 = "Track of GND too close to pad 4 of U5 (SCL): 0.15 mm, needs 0.2 mm"
```

An accepted finding is open again if it is not what was accepted: a number in its title is another one, its title names
another net, a part that was not fitted is fitted now, a pin has another name or type, a value or a footprint differs in
another way, another custom rule or rule area is behind it, one more unit of a part is not placed, or a warning has
become an error. An accepted note is open again if its title is another one. (`findings = ["DRC-..."]` in the decision,
a list of ids, accepts them whatever they say.)

A word that the tool does not know is an error, not a guess. A title has up to 200 letters. A longer one is cut, and the
whole of it then stands at the top of `text`. A decision about a finding that is not there now is listed in the page and
in the report: take it out, unless it belongs to another design variant. Files of version 0.1 (`[[finding]]`) are read
too. The notes of another board are refused: an id such as `check-print` is the same on every board, and what is
accepted there must not pass here.

The browser keeps what is written in the page until it is in the notes file. The page shows on top of a newer notes file
what is not in there yet. Of two versions of a note or a decision the newer one is taken, and what was deleted or opened
again does not come back with an older file. If two people have changed the same one, neither knowing of the other, the
page keeps both until somebody chooses (**Save**, "changed in two places"). Until then it uses what the notes file beside
the board says. If the file of a colleague is loaded into the page, it goes on using its own version, and it deletes
nothing without asking. If several pages of a board are open in one browser, what you write in one is in all of them.
But save in the one that was built last: an older one can still lack what is new in the notes file of that page. A page
whose own notes file says more than what it shows tells you so. (Firefox is reported to keep what is written for each file
on its own. There a page under another name does not know of it, but one that is built anew under the same name does.)

The file that you save takes the place of the one beside the board. If somebody has changed that one since the page was
built, as after a `git pull`, build the page again before you save, or your file lacks what they have written. The page
writes the whole file anew, so comments in it are lost.

To tell which version is newer, the page ends the file with a table `[versions]`, `seen = [...]`: a number for each
version that the notes and decisions ever had. Leave it as it is when you change something in the file by hand. Without
it the file is right too, but the page asks more often, and it can take an older file for a newer one.

**If two branches have both changed the notes file, let the page join them, not git.** git knows lines and no notes: it
can put a sign-off under the name of somebody else, and that is no conflict for it. With the line `*.review.toml -merge`
in the file `.gitattributes` it stops at every such merge. Then `git checkout --theirs <board>.review.toml` writes the
file of the other side: rename it to `theirs.toml`. `git checkout --ours <board>.review.toml` brings back yours. Build
the page, load `theirs.toml` with **Save**, save the notes file and put it beside the board. The merge has mixed the two
records as well, so let `kicad-review check BOARD` write them anew. Then `git add` the notes file and the record, and
commit.

**An agent writes notes, a person signs off.** Write a `[[note]]` for what you found, with your name in `author`. Don't
write an "accept" on your own: put the finding and your reason in front of the person who answers for the design.

## Comparing versions

`kicad-review build BOARD --since v1.0` adds a tab with what has changed since a revision in git (a tag, a branch, a
commit) or since a copy of the project in another folder: pins that are on another net, parts, values and footprints,
what was moved, tracks and zones net by net, the board's outline and build-up, rules that were changed or switched off,
and what was drawn differently on the sheets. `kicad-review inspect BOARD --since v1.0` gives the same list as text, or
with `--json` as data, where each of the `changes` has its `parts`, `nets` and `places`. `--part` and `--net` choose from
it, and `build --json` says how many there are.

The board is compared with the board and the schematic with the schematic. What has changed in only one of them is
marked "on the board" or "in the schematic", because the other may have to follow. Both versions are read by this tool,
so it works with every version of KiCad, and a file that a newer KiCad has only written anew has not changed. Not
everything in a file is compared. If a file is not the same as then and no change was found in it, the list says so.
Nothing is fetched from the network, so the clone must hold the older version. In a GitHub workflow that needs
`fetch-depth: 0` for `actions/checkout`.

## The record

`check` writes two files into `<board>.review/`:

- `summary.json`: the checksums of every file that went into the answer (board, sheets, project settings, custom rules,
  notes, settings and records of the studies, their SPICE models, given reports), what was asked for, what was checked
  and with which version, every finding with its decision, and the result
- `report.md`: the same for people. First what blocks, or how many findings that would block were signed off. Then what
  was not checked and why, who has signed off what, when and for which reason (each finding that would block in a row of
  its own), the open notes in full, and the other findings kind by kind

A design variant has an answer of its own: `check BOARD --variant Lite` writes `<board>_Lite.review/`, and
`status BOARD --variant Lite` reads it. The notes file is for all of them. Some checks are always about the default
variant, and the answer says so: the electrical rules, the design rules with KiCad 10 (KiCad 11 checks them for the
variant, if the board file knows it), and the studies of kicad-physics and kicad-spice.

`kicad-review status BOARD` compares the checksums with the files as they are now. It passes (exit code 0, else 1) only
if the record passed, nothing has changed since, and the check was asked for all that the notes file asks for now, or
for `drc,erc` if the file does not say (else it says "NOT CHECKED: physics was not asked for"). The project's own notes
file always counts, also after a check with `--notes` of another one. That one must lie beside the board, or `status`
does not find it. The record of one design variant says nothing about the others. Other line ends are no change, because
git makes them on the way between Windows and other systems. (The `status` of kicad-physics and kicad-spice calls such a
study out of date.) A given report is not read again: what it said is in the record. `status` needs no KiCad, so it can
guard a release on any computer.

## When something is refused

One line says what is wrong. The usual ones:

| Message | What to do |
|---|---|
| `there is no KiCad to run it` | Install KiCad, name its `kicad-cli` with `--kicad-cli` or the environment variable `KICAD_CLI`, or give reports with `--drc` and `--erc`. |
| `there is no schematic` | The board and the root sheet must have the same name. For a board that never had a schematic: `need = ["drc"]` below `[check]` in the notes file, or `--need drc` for this once. |
| `boards or projects, name the one to review` | Give the project file of the one you mean instead of the folder. |
| `the DRC report is of …, not of …` | The report was made from another board. Make it again, or let the tool make it. |
| `was changed after that` | The report is older than the design. Make it again, or let the tool make it. A fresh checkout counts as a change, because git gives every file the time at which it wrote it. |
| `it may be from …, as KiCad does not write its time zone` | The report is a copy, and nobody can tell whether it is newer than the design. Give the file as KiCad has written it, or let the tool make the report. |
| `was it made in another time zone?` | The time in this report can be neither one of this computer nor one of KiCad's container. Make the report here, or let the tool make it. |
| `changed while the check was running, so run it again` | The answer may be about the old and the new design at once. Save everything in KiCad, then run the check again. |
| `has the table …, which belongs to no study that is known here` | Nothing in this table of the study settings was looked at. Correct its name, such as `[[rails]]` to `[[rail]]`. |
| `is not read: the notes of this board are in …` | A second notes file lies beside the board, often one that a browser has saved with "(1)" in its name. Nothing in it counts. Take it in with **Save** in the page, or remove it. |
| `missing or not to be read: …` | The sheets are not complete, so no answer is possible. Bring the file back or remove its box from the sheet. |
| `is a link, and there is nothing where it leads to` | The rules, the notes or the settings of the studies lie in a submodule that this clone does not have: `git submodule update --init`. Without them the answer could be a wrong OK. |
| `in the project is a link to another place` | The tool or KiCad would write to where the link leads. Take the link away, or name the place with `--out`. |
| `somebody has changed … in …` | The page that would be written over was saved with notes in it. Give it another name and build again. Then open it, choose **Save**, "Save the notes file", and load that file into the new page with **Save**. |
| `is not valid TOML` | The message names the line. If git has left lines with `<<<<<<<` there, let the page join the two files, as told above in "The notes file". |
| `Git LFS keeps it elsewhere` | Run `git lfs pull`. For `--since`, check that version out into another folder and name the folder. |
| `it lies on another computer than the project` | A sheet or a SPICE model is named by `\\server\…`. Copy it into the project, or name it by a drive letter. |
| `is not in UTF-8` | An old archive has spoilt the name of the file or folder, and KiCad cannot open it either. Rename it. |
| `was stopped after … seconds` | KiCad needs longer for a very large board. Put the seconds it may take into the environment variable `KICAD_REVIEW_TIMEOUT`, as in `KICAD_REVIEW_TIMEOUT=3600 kicad-review check BOARD`. |
| `KiCad has skipped rules in … because of a mistake in it` | KiCad 9 and 10 say nothing about a mistake in the project's custom rules (a wrong word, a bracket too many, a missing `(version 1)`) and leave rules out. Board Setup > Custom Rules, "Check Rule Syntax" shows where it is. This tool finds every such mistake with KiCad 10. With KiCad 9 it does not find a misspelt property in the condition of a rule: that rule then finds nothing. |
