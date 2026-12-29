# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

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
