# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

Found by running ten boards of one project through 0.1.0 and holding every page against KiCad 10's own drawings.

### Fixed
- Every command stopped with a `ValueError` at the first slotted hole, `(drill oval 0.6 1.7)`. Slots are now read by both sides and drawn as slots.
- **Board outline:** a file that holds several boards showed one of them. Cut-outs, outlines drawn inside a footprint, circles, polygons and KiCad 10's rounded rectangles are read too, all of them have walls in 3D, and an arc that bulges beyond its end points counts for the board's size.
- **Silkscreen:** texts and references are drawn in their real size, on the right side of their anchor point. References that stand on a Fab layer are no longer shown as printed, and count as hidden in the check.
- A part on the back took over the silkscreen drawing of the first part of the same name on the front, unmirrored.
- A pad without an angle in the file stands at 0 on the board, not at its part's angle.
- **Schematic:** a symbol with several units or body styles was drawn with all of them on top of each other. Each unit now shows its own pins and KiCad's letter (`U1H`). Hidden pins, pin names and pin numbers stay hidden.
- Sheets have the page numbers that KiCad prints on them, instead of their order in the file.
- Texts, text boxes, references, values, pin names and net labels keep their size, angle, alignment, color and border. A label at 180 degrees runs to the left, a capacitor's value stands beside it and not across it.
- Tables, pictures, circles, arcs, curves and rule areas on a sheet were left out, so that a cover page had no board views and a revision history no rows. Lines, fills and boxes keep their own color, width and dashes. A box around parts is still drawn as the page's blue frame.
- Only parts that aren't fitted are crossed out. Test pads, mounting holes and solder jumpers were too, because they are left out of the BOM.
- `${REVISION}` in a title block that says `${REVISION}`, and `${CURRENT_DATE}`, are filled in.
- **Flow:** nets are sorted by whole words, so that `PWR_EN`, `VBAT_SENSE` and `SWCLK` are signals.
- **3D:** contacts that belong to the board (edge fingers, test pads: left out of the BOM and without a model) are flat instead of a connector's body. Models of KiCad's own library are found where KiCad is installed or where `KICAD10_3DMODEL_DIR` points.
- Studies without a limit say "no limit set" instead of "≤ ?".

### Added
- Finding "Block diagram not drawn yet" for the architecture page of kicad-project-template that still holds the template's note.

### Changed
- `build` puts a net's tracks in order in a fraction of the time: 12 s instead of 22 s for a 12-layer board with 270 parts.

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
