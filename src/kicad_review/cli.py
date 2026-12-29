"""Command-line interface for kicad-review (human and AI-agent friendly)."""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from importlib import resources
from pathlib import Path
from typing import Any

from . import __version__
from .render import build_review_bundle, render_html


def _summarize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a compact, token-efficient JSON summary suitable for humans and LLMs."""
    meta = payload.get("meta", {})
    pcb = payload.get("pcb") or {}
    sch = payload.get("sch") or {}
    spice = payload.get("spice") or {}
    phys = payload.get("physics") or {}
    findings = payload.get("findings") or []

    sheets = [
        {"id": s["id"], "name": s["name"], "file": s["file"], "parts": s["elec_count"], "wires": s["wire_count"]}
        for s in sch.get("sheets", [])
    ]
    nets = sorted(
        {
            p[9]
            for fp in pcb.get("fps", [])
            for p in fp.get("p", [])
            if p[9] and not p[9].startswith("unconnected")
        }
    )

    return {
        "meta": meta,
        "stackup": pcb.get("stackup", {}),
        "board_bbox_mm": pcb.get("bbox"),
        "layers": [l["name"] for l in pcb.get("layers", [])],
        "counts": {
            "sheets": len(sheets),
            "footprints": len(pcb.get("fps", [])),
            "tracks": len(pcb.get("tracks", [])),
            "vias": len(pcb.get("vias", [])),
            "zones": len(pcb.get("zones", [])),
            "nets": len(nets),
            "renders": len(payload.get("renders", [])),
        },
        "sheets": sheets,
        "nets": nets,
        "spice": {
            "present": bool(spice.get("present")),
            "circuits": [
                {
                    "name": c["name"],
                    "passed": c["passed"],
                    "fresh": c["fresh"],
                    "parts": len(c.get("parts", [])),
                    "plots": len(c.get("plots", [])),
                }
                for c in spice.get("circuits", [])
            ],
        },
        "physics": {
            "present": bool(phys.get("present")),
            "checks": [
                {
                    "check": c["check"],
                    "status": c["status"],
                    "fresh": c["fresh"],
                    "rows": len(c.get("rows", [])),
                    "plots": len(c.get("plots", [])),
                }
                for c in phys.get("checks", [])
            ],
        },
        "findings": [
            {
                "id": f["id"],
                "source": f.get("source"),
                "severity": f.get("sev"),
                "tag": f.get("tag"),
                "title": f.get("title"),
                "refs": f.get("refs", []),
                "nets": f.get("nets", []),
                "x": f.get("x"),
                "y": f.get("y"),
                "summary": f.get("summary", ""),
                "action": f.get("action", ""),
            }
            for f in findings
        ],
    }


def _print_markdown_summary(summary: dict[str, Any]) -> None:
    m = summary["meta"]
    st = summary["stackup"]
    c = summary["counts"]
    print(f"# KiCad Review Summary: {m.get('name')} {('Rev ' + m['rev']) if m.get('rev') else ''}".strip())
    if m.get("git"):
        g = m["git"]
        print(f"- Git: `{g.get('branch')}@{g.get('commit')}{'*' if g.get('dirty') else ''}`")
    if st:
        print(
            f"- Stackup: `{st.get('thickness_mm')} mm` `{st.get('core_material')}`, "
            f"`{len(summary['layers'])}` copper layers (`{', '.join(summary['layers'])}`), "
            f"mask `{st.get('mask_color')}`, finish `{st.get('finish') or 'unspecified'}`"
        )
    print(
        f"- Counts: `{c['sheets']}` sheets, `{c['footprints']}` footprints, "
        f"`{c['nets']}` nets, `{c['tracks']}` tracks, `{c['vias']}` vias, `{c['zones']}` zones"
    )
    if summary["spice"]["present"]:
        sp = ", ".join(
            f"{x['name']} ({'PASS' if x['passed'] else 'FAIL'}, {'fresh' if x['fresh'] else 'stale'})"
            for x in summary["spice"]["circuits"]
        )
        print(f"- kicad-spice: {sp}")
    if summary["physics"]["present"]:
        ph = ", ".join(
            f"{x['check']} ({x['status']}, {'fresh' if x['fresh'] else 'stale'})"
            for x in summary["physics"]["checks"]
        )
        print(f"- kicad-physics: {ph}")
    print(f"\n## Findings ({len(summary['findings'])})")
    if not summary["findings"]:
        print("- None.")
    for f in summary["findings"]:
        loc = f" @ ({f['x']}, {f['y']}) mm" if f["x"] is not None and f["y"] is not None else ""
        print(f"- **[{f['severity'].upper()} • {f['tag']}] {f['title']}**{loc}")
        if f["summary"]:
            print(f"  - {f['summary']}")
        if f["action"]:
            print(f"  - Suggestion: {f['action']}")


def _cmd_build(args: argparse.Namespace) -> int:
    project, payload = build_review_bundle(
        args.board,
        notes_path=Path(args.notes) if args.notes else None,
        drc_path=Path(args.drc) if args.drc else None,
        include_spice=not args.no_spice,
        include_physics=not args.no_physics,
        include_renders=not args.no_renders,
        run_kicad_render=args.render,
        embed_images=True,
    )
    out_path = (
        Path(args.out).expanduser().resolve()
        if args.out
        else (project.project_dir / f"{project.name}_review.html")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    html_str = render_html(payload)
    out_path.write_text(html_str, encoding="utf-8")

    if args.json:
        summary = _summarize_payload(payload)
        summary["output_html"] = str(out_path)
        summary["output_bytes"] = out_path.stat().st_size
        print(json.dumps(summary, indent=2))
    else:
        kb = out_path.stat().st_size / 1024
        print(f"Wrote {out_path} ({kb:.1f} KB)")
        print(
            f"  Sheets: {len((payload.get('sch') or {}).get('sheets', []))} | "
            f"SPICE circuits: {len(payload['spice']['circuits'])} | "
            f"Physics checks: {len(payload['physics']['checks'])} | "
            f"Renders: {len(payload['renders'])} | "
            f"Findings: {len(payload['findings'])}"
        )
    if args.open:
        webbrowser.open(out_path.as_uri())
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    _, payload = build_review_bundle(
        args.board,
        notes_path=Path(args.notes) if args.notes else None,
        drc_path=Path(args.drc) if args.drc else None,
        embed_images=False,
    )
    summary = _summarize_payload(payload)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        _print_markdown_summary(summary)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    _, payload = build_review_bundle(
        args.board,
        notes_path=Path(args.notes) if args.notes else None,
        drc_path=Path(args.drc) if args.drc else None,
        embed_images=False,
    )
    findings = payload.get("findings", [])
    if args.json:
        print(json.dumps(findings, indent=2))
    else:
        if not findings:
            print("OK: 0 pre-fab review findings.")
        for f in findings:
            print(f"[{f['sev'].upper():4s}] {f['id']} ({f['tag']}): {f['title']}")
            if f.get("action"):
                print(f"       -> {f['action']}")
    fail_sevs = {"high", "med"} if args.strict else {"high"}
    has_fail = any(f.get("sev") in fail_sevs for f in findings)
    return 1 if has_fail else 0


def _cmd_init_notes(args: argparse.Namespace) -> int:
    project, payload = build_review_bundle(args.board, embed_images=False)
    out = Path(args.out) if args.out else (project.project_dir / f"{project.name}.review.toml")
    if out.exists() and not args.force:
        print(f"Refusing to overwrite existing {out} (pass --force to overwrite)", file=sys.stderr)
        return 2
    lines = [
        f"# Design review notes for {project.name}",
        "# Consumed automatically by `kicad-review build` and `kicad-review inspect`.",
        "",
    ]
    for f in payload.get("findings", []):
        lines.append("[[finding]]")
        lines.append(f"title = {json.dumps(f['title'])}")
        lines.append(f"severity = {json.dumps(f.get('sev', 'med'))}")
        lines.append(f"tag = {json.dumps(f.get('tag', 'Review Note'))}")
        if f.get("summary"):
            lines.append(f"summary = {json.dumps(f['summary'])}")
        if f.get("action"):
            lines.append(f"action = {json.dumps(f['action'])}")
        if f.get("refs"):
            lines.append(f"refs = {json.dumps(f['refs'])}")
        if f.get("nets"):
            lines.append(f"nets = {json.dumps(f['nets'])}")
        if f.get("x") is not None and f.get("y") is not None:
            lines.append(f"x = {f['x']}")
            lines.append(f"y = {f['y']}")
        if f.get("side"):
            lines.append(f"side = {json.dumps(f['side'])}")
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {out}")
    return 0


def _cmd_guide(_args: argparse.Namespace) -> int:
    text = resources.files("kicad_review").joinpath("guide.md").read_text(encoding="utf-8")
    print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kicad-review",
        description="Interactive side-by-side design review workbench for KiCad 9, 10 and 11 projects.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("build", help="Generate self-contained HTML design review workbench.")
    pb.add_argument("board", help="Path to .kicad_pro, .kicad_pcb, .kicad_sch, or project directory.")
    pb.add_argument("-o", "--out", help="Output HTML path (default: <project_dir>/<name>_review.html).")
    pb.add_argument("--notes", help="Optional review notes TOML file (default: <board>.review.toml if present).")
    pb.add_argument("--drc", help="Optional KiCad DRC JSON report.")
    pb.add_argument("--render", action="store_true", help="Run kicad-cli pcb render for fresh top/bottom 3D PNGs.")
    pb.add_argument("--no-spice", action="store_true", help="Skip embedding kicad-spice studies.")
    pb.add_argument("--no-physics", action="store_true", help="Skip embedding kicad-physics studies.")
    pb.add_argument("--no-renders", action="store_true", help="Skip embedding 3D photo renders.")
    pb.add_argument("--open", action="store_true", help="Open the generated HTML in the default browser.")
    pb.add_argument("--json", action="store_true", help="Emit structured JSON summary to stdout.")
    pb.set_defaults(func=_cmd_build)

    pi = sub.add_parser("inspect", help="Print a structured Markdown or JSON summary of the board and studies.")
    pi.add_argument("board", help="Path to KiCad project or board file.")
    pi.add_argument("--notes", help="Optional review notes TOML file.")
    pi.add_argument("--drc", help="Optional KiCad DRC JSON report.")
    pi.add_argument("--json", action="store_true", help="Output machine-readable JSON (ideal for AI agents).")
    pi.set_defaults(func=_cmd_inspect)

    pc = sub.add_parser("check", help="Run built-in pre-fab sanity checks (exits 1 on high-severity findings).")
    pc.add_argument("board", help="Path to KiCad project or board file.")
    pc.add_argument("--notes", help="Optional review notes TOML file.")
    pc.add_argument("--drc", help="Optional KiCad DRC JSON report.")
    pc.add_argument("--strict", action="store_true", help="Also fail on medium-severity findings.")
    pc.add_argument("--json", action="store_true", help="Output findings as JSON.")
    pc.set_defaults(func=_cmd_check)

    pn = sub.add_parser("init-notes", help="Scaffold a <board>.review.toml sidecar from current checks.")
    pn.add_argument("board", help="Path to KiCad project or board file.")
    pn.add_argument("-o", "--out", help="Output TOML path (default: <board>.review.toml).")
    pn.add_argument("--force", action="store_true", help="Overwrite existing file.")
    pn.set_defaults(func=_cmd_init_notes)

    pg = sub.add_parser("guide", help="Print the usage guide for humans and AI agents.")
    pg.set_defaults(func=_cmd_guide)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
