# kicad-review

**Interactive side-by-side design review workbench for KiCad 9, 10 and 11 projects — in a single offline HTML file.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue.svg)](pyproject.toml)
[![Zero Runtime Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen.svg)](pyproject.toml)

`kicad-review` reads a KiCad project's `.kicad_pro`, `.kicad_sch` (all hierarchical sheets), and `.kicad_pcb` directly and bundles them — together with any existing [kicad-spice](https://github.com/aqsnyder/kicad-spice) and [kicad-physics](https://github.com/aqsnyder/kicad-physics) study records — into one self-contained HTML file with **zero external CDNs** and **zero mandatory runtime dependencies**.

Works identically for humans and across any AI assistant (Claude, Antigravity, Codex, etc.) via standard CLI commands, `--json` output, `kicad-review guide`, and [`SKILL.md`](SKILL.md).

## Features

- **Side-by-side Schematic ↔ PCB cross-probing:** Multi-sheet schematic switcher + multi-layer PCB viewer (`Top`, `Bottom Mirrored`, `X-Ray`, and dynamic per-layer copper toggles). Click any component, wire, pad, track, or zone to highlight it across every view.
- **Electricity & Signal Flow view:** Animated directional flow pulses along schematic wires and routed PCB copper (`Main Power / Load`, `Control / Sense / Bias`, `Ground Return`), annotated with real rail currents from `kicad-physics` when available.
- **Interactive 3D Board tab:** Pure-Canvas offline 3D view built directly from `Edge.Cuts`, stackup thickness, solder mask color, copper layers, drills, and 3D component bodies — with orbit, flip, camera presets, **exploded stackup slider**, and cross-probe highlighting — plus an automatic **Photo Renders** sub-view (auto-discovered from `Images/` or rendered via `kicad-cli pcb render --render`).
- **`kicad-spice` integration:** Auto-discovers `<board>.spice/*/` study records (`summary.json` + waveform PNGs), displays pass/fail status and SHA-256 freshness against the current schematic, and highlights each simulated subcircuit directly on the schematic and PCB.
- **`kicad-physics` integration:** Auto-discovers `<board>.physics/*/` studies (`thermal`, `rails`, `clearance`, `loops`, `returns`, `impedance`, `keepout`, `selftest`), displays heatmaps/current maps and tables, and provides one-click **Locate on PCB →** jumps to exact `(x, y)` hotspots.
- **Searchable Grouped BOM:** Click any BOM row to highlight all instances across Schematic, PCB, and 3D.
- **Built-in Pre-Fab Sanity Checks + Interactive Review Notes:** Flags unconnected plated mounting holes on metal-core boards, hidden silkscreen refdes, silkscreen overlapping solder pads, thick-board through-hole connector warnings, missing MPNs, template placeholders, and stale study records. Drop new review pins in the browser and export as **GitHub Issue Markdown** or `<board>.review.toml`.

## Install

```bash
pip install "git+https://github.com/aqsnyder/kicad-review.git"

# Optional: install Pillow to WebP-compress embedded SPICE/physics/render PNGs
pip install "kicad-review[images] @ git+https://github.com/aqsnyder/kicad-review.git"
```

## Usage

```bash
# Generate <board>_review.html and open it in your browser
kicad-review build path/to/board.kicad_pro --open

# Generate fresh kicad-cli top/bottom 3D renders too (if kicad-cli is on PATH)
kicad-review build path/to/board.kicad_pro --render

# Fast structured summary for terminals or AI agents (Claude, etc.)
kicad-review inspect path/to/board.kicad_pro --json

# Run built-in pre-fab sanity checks (exits 1 on high-severity findings)
kicad-review check path/to/board.kicad_pro

# Scaffold a <board>.review.toml sidecar for custom review notes
kicad-review init-notes path/to/board.kicad_pro

# Print the agent & human usage guide
kicad-review guide
```

## Sibling tools

- [kicad-physics](https://github.com/aqsnyder/kicad-physics) — thermal, DC rail, loop inductance, return path, impedance, clearance, and keep-out checks
- [kicad-spice](https://github.com/aqsnyder/kicad-spice) — schematic SPICE simulation and study records
- [kicad-assembly-kit](https://github.com/aqsnyder/kicad-assembly-kit) — bench assembly drawings and pick lists
- [kicad-fab-package](https://github.com/aqsnyder/kicad-fab-package) — checked fabrication & turnkey assembly packages
- [kicad-part-importer](https://github.com/aqsnyder/kicad-part-importer) — vendor part zip importer
- [kicad-project-template](https://github.com/aqsnyder/kicad-project-template) — KiCad starter project template
