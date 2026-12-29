---
name: kicad-review
description: Inspect any KiCad 9, 10, or 11 project and build an interactive offline HTML design review workbench with cross-probed schematic, PCB layout, 3D board view, animated electricity/signal flow, and integrated kicad-spice and kicad-physics study records. Use when reviewing a KiCad board, auditing layout/DFM/thermal/silkscreen issues, or preparing pre-fab review notes.
---

# kicad-review Skill

Use `kicad-review` to inspect KiCad boards and generate a self-contained HTML review workbench that opens in any browser (zero external CDNs, pure Python 3.11+ stdlib).

## Prerequisites

Install once from GitHub (or editable local checkout):

```bash
pip install "kicad-review[images] @ git+https://github.com/aqsnyder/kicad-review.git"
```

Verify installation:

```bash
kicad-review --version
kicad-review guide
```

## Workflow

1. **Inspect the project first (fast, structured JSON):**
   ```bash
   kicad-review inspect <path-to-board-or-dir> --json
   ```
   This returns the board stackup, sheet list, net list, footprint/track/via counts, `kicad-spice` and `kicad-physics` study status + SHA-256 freshness, and built-in pre-fab sanity check findings.

2. **Run pre-fab sanity checks:**
   ```bash
   kicad-review check <path-to-board-or-dir> --json
   ```

3. **Optionally record review findings in `<board>.review.toml`:**
   Use `kicad-review init-notes <board>` or write `[[finding]]` blocks with `title`, `severity` (`high`/`med`/`low`), `tag`, `summary`, `action`, `refs`, `nets`, `x`, `y`, `side`.

4. **Build the interactive side-by-side HTML workbench:**
   ```bash
   kicad-review build <path-to-board-or-dir> -o <output.html>
   ```
   Pass `--render` if `kicad-cli` is available and you want freshly raytraced top/bottom 3D PNGs embedded alongside the built-in interactive 3D board viewer.
