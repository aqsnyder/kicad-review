# kicad-review guide (for humans and AI agents)

`kicad-review` turns any KiCad 9, 10, or 11 project into a single, offline, self-contained HTML design review workbench — with zero runtime dependencies (Python 3.11+ standard library only) and zero external CDNs.

It is designed to be model-agnostic: humans, Claude, Gemini, GPT, or CI runners all interact with it through the same standard CLI, JSON outputs, and `<board>.review.toml` sidecar file.

## Quick start

```bash
# Install (pure Python stdlib; add [images] for WebP compression of embedded study PNGs)
pip install "git+https://github.com/aqsnyder/kicad-review.git"
# or with Pillow for smaller HTML files when embedding SPICE/physics PNGs:
pip install "kicad-review[images] @ git+https://github.com/aqsnyder/kicad-review.git"

# Build the interactive side-by-side HTML review workbench
kicad-review build path/to/board.kicad_pro --open

# Inspect a board in structured JSON (fast, token-efficient for AI assistants)
kicad-review inspect path/to/board.kicad_pro --json

# Run built-in pre-fab sanity checks (exits 1 on high-severity findings)
kicad-review check path/to/board.kicad_pro --json
```

## What `kicad-review build` bundles automatically

1. **Schematic + PCB side-by-side cross-probing** — multi-sheet schematics and multi-layer PCBs (`F.Cu`, inner layers, `B.Cu`) with Top, Bottom (Mirrored), and X-Ray views.
2. **Electricity & signal flow overlay** — animated directional current/signal flow across both schematic wires and routed PCB copper, annotated with rail currents from `kicad-physics` when present.
3. **Interactive 3D board tab** — pure-Canvas offline 3D board (extruded `Edge.Cuts`, stackup thickness, solder mask color, copper, holes, components, exploded stackup slider) plus automatic photo render gallery (`Images/*front/rear*` or `--render` via `kicad-cli`).
4. **`kicad-spice` integration** — auto-discovers `<board>.spice/*/summary.json` and waveform PNGs, shows pass/fail and SHA-256 freshness, and highlights simulated subcircuits on the schematic and PCB.
5. **`kicad-physics` integration** — auto-discovers `<board>.physics/*/summary.json` (thermal, rails, clearance, loops, returns, impedance, keep-outs) with one-click `(x, y)` hotspot jump onto the PCB.
6. **Grouped BOM tab** — click any line item to highlight all instances across Schematic, PCB, and 3D.
7. **Review findings & export** — merges `<board>.review.toml`, KiCad DRC JSON, and built-in pre-fab checks; lets reviewers drop new pins in the browser and export GitHub Issue Markdown or `.review.toml`.

## Sidecar format (`<board>.review.toml`)

Any human or AI agent can write structured review notes into `<board>.review.toml` without modifying KiCad files:

```toml
[[finding]]
title = "H1-H4 mounting holes plated through aluminum core"
severity = "high"      # high | med | low
tag = "Fab / Thermal"
summary = "Unconnected PTH mounting holes add 4 insulated plated barrels and remove aluminum core under the enclosure bosses."
action = "Switch H1-H4 to non-plated MountingHole_2.2mm_M2."
refs = ["H1", "H2", "H3", "H4"]
nets = []
x = 118.55
y = 65.82
side = "top"           # top | bottom | xray
```

Then rebuild the workbench:

```bash
kicad-review build path/to/board.kicad_pro
```

## Typical AI-agent review workflow (Claude / Antigravity / Codex)

1. Run `kicad-review inspect <board> --json` to get stackup, sheets, nets, study freshness, and built-in findings in one command.
2. Add domain-specific engineering findings to `<board>.review.toml` (or open a GitHub issue from the exported checklist).
3. Run `kicad-review build <board> -o review.html` so the user can interactively inspect every finding side-by-side in Schematic, PCB, 3D, Flow/SPICE, and Physics views.
