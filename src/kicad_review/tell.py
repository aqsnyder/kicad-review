"""The design as text for people and as JSON for programs and AI agents: what `kicad-review inspect` prints."""
from difflib import get_close_matches

from . import __version__, curves
from .errors import ReviewError
from .text import joins_nothing, many, readable, spellings


def everything(r, parts=(), nets=(), since=None, changes=()):
    """A review as plain data. parts: references, nets: full or short names; if any are named, only what belongs to them
    is in it. since: a diff.Version, changes: what has changed since then, and that alone if no part or net is named."""
    b, s, some = r.board, r.schematic, bool(parts or nets)
    whole = not some and not since
    out = {"kicad_review": __version__, "name": r.project.name, "result": r.result}
    chosen, names = _parts(r, parts), _nets(r, nets)
    if b:
        out["board"] = {"file": b.path.name, "sha256": b.sha256, "title": b.title, "rev": b.rev, **_size(b),
                        "thickness_mm": b.thickness, "finish": b.finish, "solder_mask": b.mask_color,
                        "copper_layers": [{"name": x.name, "title": x.title} for x in b.layers if x.kind == "copper"],
                        "vias": len(b.vias), "tracks": len(b.tracks)}
    if s:
        sheets = [{"name": x.name, "path": x.path, "page": x.page, "file": x.file} for x in s.sheets]
        out["schematic"] = {"file": s.path.name, "sha256": s.sha256, "missing_files": s.missing, "variants": s.variants,
                            "sheets": sheets}
        for i, sheet in enumerate(sheets if whole else ()):
            sheet["parts"] = list(dict.fromkeys(p.ref for p in r.parts if any(i == n for n, _ in p.symbols)))
    if whole or parts:
        out["parts"] = [part(r, p) for p in chosen]
    if whole or nets:
        out["nets"] = [net(r, n) for n in names]
    refs, its = {p.ref for p in chosen if parts}, set(names if nets else ())
    if some:
        out["findings"] = [x for x in (finding(r, f) for f in r.findings)
                           if refs & set(x["parts"]) or its & set(x["nets"])]
    if whole:
        out["studies"] = [{"tool": x.tool, "name": x.name, "title": x.title, "state": x.state, "out_of_date": x.stale,
                           "reason": x.reason, "notes": x.notes,
                           "tables": [{"title": t.title, "columns": t.columns, "rows": [row.cells for row in t.rows]}
                                      for t in x.tables]} for x in r.studies]
        out["findings"] = [finding(r, f) for f in r.findings]
        out["checked"] = [{"what": c.what, "state": c.state, "text": c.text, "needed": c.needed} for c in r.checked]
    if since:
        out["since"] = {"title": since.title, "name": since.name, "day": since.day, "commit": since.commit}
        out["changes"] = [x for x in (change(r, c) for c in changes if c.kind != "note")
                          if not some or refs & set(x["parts"]) or its & set(x["nets"])]
    out["warnings"] = [*r.project.warnings, *r.messages, *(b.notes if b else []), *(s.notes if s else []),
                       *(c.title for c in changes if c.kind == "note")]
    return out


def _size(board):
    """How big the board's outline is, and where it lies: left, top, right, bottom."""
    points = [p for o in board.outlines for p in o]
    if not points:
        return {"size_mm": None, "box_mm": None}
    x0, y0, x1, y1 = (round(v, 3) for v in curves.box(points))
    return {"size_mm": [round(x1 - x0, 3), round(y1 - y0, 3)], "box_mm": [x0, y0, x1, y1]}


def part(r, p):
    out = {"ref": p.ref, "value": p.value, "footprint": p.lib, "description": p.description, "datasheet": p.datasheet,
           "fields": p.fields, "fitted": not p.dnp, "in_parts_list": not p.nobom,
           "sheets": list(dict.fromkeys(r.schematic.sheets[i].path for i, _ in p.symbols)),
           "pins": [{"number": n, "name": name, "net": net, "type": kind} for n, name, net, kind in p.pins]}
    if p.footprint >= 0:
        fp = r.board.footprints[p.footprint]
        out["board"] = {"x": round(fp.x, 4), "y": round(fp.y, 4), "angle": fp.angle, "side": fp.side}
    return out


def net(r, name):
    out = {"name": name, "class": r.nets.get(name, ""),
           "pins": [{"pin": f"{p.ref}.{n}", "name": what, "type": kind} for p in r.parts for n, what, x, kind in p.pins
                    if x == name]}
    if r.board:
        tracks = [t for t in r.board.tracks if t.net == name]
        out["board"] = {"tracks": len(tracks), "length_mm": round(sum(curves.length(t.points) for t in tracks), 2),
                        "widths_mm": sorted({t.width for t in tracks}),
                        "layers": [x for x in r.board.copper if any(t.layer == x for t in tracks)],
                        "vias": sum(v.net == name for v in r.board.vias),
                        "zones": sorted({x for z in r.board.zones if z.net == name and not z.teardrop
                                         for x in z.layers})}
    return out


def finding(r, f):
    """A finding with names in the place of numbers."""
    return {"id": f.id, "source": f.source, "rule": f.rule, "severity": f.severity, "status": f.status,
            "blocks": f.blocks, "title": f.title, "text": f.text, "advice": f.advice,
            "parts": [r.parts[i].ref for i in f.parts],
            "pins": [f"{r.parts[i].ref}.{n}" for i, n in f.pins], "nets": f.nets,
            "decision": {k: str(v) for k, v in f.decision.items()} or None, "places": _places(r, f.places)}


def change(r, c):
    """What has changed since another version (diff.Change), in the same way."""
    return {"group": c.group, "kind": c.kind, "title": c.title, "lines": c.lines,
            "parts": [r.parts[i].ref for i in c.parts], "nets": c.nets, "places": _places(r, c.places)}


def _places(r, some):
    return [{"x": round(p.x, 4), "y": round(p.y, 4), **({"layer": p.layer} if p.layer else {}),
             **({"sheet": r.schematic.sheets[p.sheet].path} if p.sheet >= 0 else {})} for p in some]


def _parts(r, refs):
    """The parts with these references, all of them if none is given. A reference may end with *."""
    out = []
    for ref in refs:
        some = [p for p in r.parts if p.ref == ref or ref.endswith("*") and p.ref.startswith(ref[:-1])]
        if not some:
            raise _unknown("part", ref, {p.ref: p.ref for p in r.parts})
        out += [p for p in some if p not in out]
    return out if refs else r.parts


def names(r):
    """Every net of the design by its full name, those without a connection left out."""
    found = dict.fromkeys(r.nets)
    found.update(dict.fromkeys(n for p in r.parts for _, _, n, _ in p.pins))
    if r.board:
        found.update(dict.fromkeys(x.net for some in (r.board.tracks, r.board.vias, r.board.zones) for x in some))
    return sorted(n for n in found if not joins_nothing(n))


def _nets(r, wanted):
    """The nets with these names, all of them if none is given. A name may be a short one, and may end with *."""
    known = names(r)
    ways, out = {n: spellings(n) for n in known if wanted}, []
    for name in wanted:
        some = [name] if name in known else [n for n in known if name in ways[n]]
        if not some and name.endswith("*"):
            some = [n for n in known if any(way.startswith(name[:-1]) for way in ways[n])]
        if not some:
            raise _unknown("net", name, {way: readable(n) for n in known for way in ways[n]})
        out += [n for n in some if n not in out]
    return out if wanted else known


def _unknown(what, name, known):
    """The error for a name that the design does not have. known: {a way to write one that it has: that one}"""
    known = {way.lower(): x for way, x in known.items()}
    like = dict.fromkeys(known[x] for x in get_close_matches(name.lower(), known, 3))
    hint = f". Give --{what} once for each name" if "," in name else f". Is it {' or '.join(like)}?" if like else ""
    return ReviewError(f"there is no {what} {name} in this design{hint}")


# ---------------------------------------------------------------- for people
def summary(d):
    """The data of `everything` as a short Markdown text."""
    b, s, out, whole = d.get("board"), d.get("schematic"), [f"# {d['name']}", ""], "checked" in d
    if b:
        area, layers = b["size_mm"], [x["title"] for x in b["copper_layers"]]
        facts = [b["file"], b["rev"] and f"rev {b['rev']}",
                 f"{area[0]:g} × {area[1]:g} mm" if area else "no closed outline",
                 f"{many(len(layers), 'copper layer')} ({', '.join(layers)})", f"{b['thickness_mm']:g} mm thick",
                 b["finish"]]
        out.append(f"- Board: {', '.join(x for x in facts if x)}")
    if s:
        names = ", ".join(x["name"] for x in s["sheets"])
        out.append(f"- Schematic: {s['file']}, {many(len(s['sheets']), 'sheet')}: {names}")
        out += [f"- Variants: {', '.join(s['variants'])}"] if s["variants"] else []
    if whole:
        out.append(f"- {many(len(d['parts']), 'part')}, {sum(p['fitted'] for p in d['parts'])} of them fitted, and "
                   f"{many(len(d['nets']), 'net')}")
        for x in d["studies"]:
            out.append(f"- Study {x['title']} ({x['tool']}): {x['state']}{', out of date' if x['out_of_date'] else ''}")
    out += [f"- Note: {w}" for w in d["warnings"]]
    for about, its in ((_part, "parts"), (_net, "nets")) if not whole else ():
        out += [line for x in d.get(its, []) for line in about(x)]
    if "findings" in d:
        some = [f for f in d["findings"] if f["status"] == "open"]
        n = many(len(some), "open finding") + ("" if whole else " about these parts and nets")
        out += ["", f"## {n}, without KiCad's own checks (`kicad-review check` runs them)", "",
                *([f"- {f['severity']}: {f['title']} `{f['id']}`" for f in some] or ["None."])]
    return "\n".join(out + (_changes(d) if "since" in d else []))


def _changes(d):
    some = " at these parts and nets" if "findings" in d else ""
    out = ["", f"## {many(len(d['changes']), 'change')} since {d['since']['title']}{some}",
           *(["", "Lengths are in mm, angles in degrees."] if d["changes"] else [])]
    for group in dict.fromkeys(c["group"] for c in d["changes"]):
        out += ["", f"### {group}", ""]
        for c in d["changes"]:
            if c["group"] == group:
                what = {"added": "new: ", "removed": "gone: "}.get(c["kind"], "") + c["title"]
                out.append("- " + ": ".join([what, *(["; ".join(c["lines"])] if c["lines"] else [])]))
    return out


def _part(p):
    at = p.get("board")
    facts = [p["footprint"] or "no footprint", not p["fitted"] and "not fitted",
             not p["in_parts_list"] and "not in the parts list"]
    out = ["", f"## {p['ref']} {p['value']}", "", f"- {', '.join(x for x in facts if x)}"]
    out += [f"- {x}" for x in (p["description"], p["datasheet"].strip("~")) if x]
    out += [f"- {k}: {v}" for k, v in p["fields"].items() if v]
    out += [f"- on the {at['side']}, x {at['x']:g}, y {at['y']:g} mm, turned by {at['angle']:g}°" if at
            else "- not on the board"]
    out += [f"- on sheet {', '.join(p['sheets'])}"] if p["sheets"] else []
    rows = ["| " + " | ".join(x[k].replace("|", "\\|") for k in ("number", "name", "net", "type")) + " |"
            for x in ({**x, "net": readable(x["net"])} for x in p["pins"])]
    return out + ["", "| Pin | Name | Net | Type |", "|---|---|---|---|"] + rows if rows else out


def _net(n):
    at, pins = n.get("board"), []
    for p in n["pins"]:                                 # "R1.2", or "U3.5 VOUT (power_out)" if it is more than passive
        pins.append(" ".join(x for x in (p["pin"], p["name"], p["type"] not in ("", "passive") and f"({p['type']})") if x))
    out = ["", f"## {readable(n['name'])}", "", f"- Class {n['class'] or 'Default'}", f"- Pins: {', '.join(pins) or 'none'}"]
    if at:
        widths, layers = ", ".join(f"{w:g}" for w in at["widths_mm"]), ", ".join(at["layers"])
        out.append(f"- {many(at['tracks'], 'track')}, {at['length_mm']:g} mm in all, {widths} mm wide, on {layers}"
                   if at["tracks"] else "- no tracks")
        out += [f"- {many(at['vias'], 'via')}"] if at["vias"] else []
        out += [f"- zones on {', '.join(at['zones'])}"] if at["zones"] else []
    return out
