"""Directed electricity and signal flow analyzer across Schematic and PCB."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

from .sexpr import rd


# Words that make a net a signal even where a rail is named beside them: PWR_EN, VBAT_SENSE, FB_3V3, LED_TEMP
_CONTROL_WORDS = frozenset(
    "EN ENABLE DIS SHDN FB SENSE SNS ISNS VSNS KELVIN PG PGOOD GOOD OK FAULT FLT ALERT IRQ INT SS COMP REF VREF ILIM "
    "CFG CONFIG MODE SEL SYNC TEMP NTC THERM LEVEL STROBE PWM CTRL CTL GATE RST RESET CLK SCL SDA SCK MISO MOSI "
    "TX RX TXD RXD UART SPI I2C JTAG SWD".split()
)
_RAIL_WORD_RE = re.compile(
    r"\+.*|\d+V\d*[A-Z]?|V\d+(V\d+)?|VM?|[A-Z]{0,2}V(CC|DD|EE)\w*|V(IN|BUS|BAT|SYS|OUT|REG|MOT|LED)\w*|PWR|BATT?\d*"
)
_GROUND_WORD_RE = re.compile(r"[A-Z]?VSS[A-Z]*\d*")
_LOAD_WORD_RE = re.compile(r"(LED|MOTOR|MOT|COIL|SW|LX|PHASE|OUT|DRAIN)[A-Z]?\d*")


def _classify_net(net: str) -> str:
    n = net.upper()
    if not n or n.startswith("UNCONNECTED"):
        return "nc"
    if n in ("GND", "AGND", "DGND", "PGND", "VSS", "0") or "GND" in n:
        return "ground"
    # Whole words, so that SWCLK is no switch node and UART_SOUT no output of a supply
    words = [w.rstrip("+") for w in re.split(r"[^A-Z0-9+]+", n) if w.strip("+")]
    if any(_GROUND_WORD_RE.fullmatch(w) for w in words):
        return "ground"
    if any(w in _CONTROL_WORDS for w in words):
        return "signal"
    if any(_RAIL_WORD_RE.fullmatch(w) for w in words):
        return "power"
    if any(_LOAD_WORD_RE.fullmatch(w) for w in words):
        return "power_path"
    return "signal"


def _order_segments(
    segs: list[tuple[Any, ...]],
    start_pt: tuple[float, float] | None,
) -> list[list[int | float]]:
    """Orient track/wire segments outward from start_pt via BFS so flow particles move directionally."""
    if not segs:
        return []
    if start_pt is None:
        out: list[list[int | float]] = []
        for s in segs:
            row: list[int | float] = [rd(s[0]), rd(s[1]), rd(s[2]), rd(s[3])]
            if len(s) > 4:
                row.append(int(s[4]))
            out.append(row)
        return out

    remaining = list(range(len(segs)))
    ordered: list[list[int | float]] = []
    # Each segment's distance to the nearest point reached so far, and whether its far end is the one that is near
    near: list[tuple[float, bool]] = [(math.inf, False)] * len(segs)

    def _reach(px: float, py: float) -> None:
        for i in remaining:
            x1, y1, x2, y2 = segs[i][:4]
            d1 = math.hypot(px - x1, py - y1)
            d2 = math.hypot(px - x2, py - y2)
            if d1 < near[i][0]:
                near[i] = (d1, False)
            if d2 < near[i][0]:
                near[i] = (d2, True)

    _reach(*start_pt)
    while remaining:
        nearest = min(remaining, key=lambda i: near[i][0])
        remaining.remove(nearest)
        s = segs[nearest]
        x1, y1, x2, y2 = s[0], s[1], s[2], s[3]
        if near[nearest][1]:
            x1, y1, x2, y2 = x2, y2, x1, y1
        row = [rd(x1), rd(y1), rd(x2), rd(y2)]
        if len(s) > 4:
            row.append(int(s[4]))
        ordered.append(row)
        _reach(x2, y2)

    return ordered


def build_flow_model(
    pcb: dict[str, Any],
    sch: dict[str, Any] | None,
    physics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build directed electrical/signal flow paths for animated visualization."""
    # Map net -> connected footprints + pad positions
    net_pads: dict[str, list[tuple[str, str, float, float]]] = defaultdict(list)
    fp_by_ref: dict[str, dict[str, Any]] = {}
    for fp in pcb.get("fps", []):
        fp_by_ref[fp["r"]] = fp
        for p in fp.get("p", []):
            net = p[9]
            if net and not net.startswith("unconnected"):
                net_pads[net].append((fp["r"], str(p[0]), float(p[3]), float(p[4])))

    # Group PCB tracks by net (preserving copper layer ID as 5th tuple element)
    pcb_tracks_by_net: dict[str, list[tuple[float, float, float, float, int]]] = defaultdict(list)
    for t in pcb.get("tracks", []):
        if t[1]:
            pcb_tracks_by_net[t[1]].append((float(t[3]), float(t[4]), float(t[5]), float(t[6]), int(t[0])))

    # Group schematic wires by sheet ID and net so Flow works across all sheets
    def_id = sch.get("default_sheet", 1) if sch else 1
    sch_wires_by_sheet_net: dict[int, dict[str, list[tuple[float, float, float, float]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    all_sch_nets: set[str] = set()
    if sch and sch.get("sheets"):
        for sheet in sch["sheets"]:
            sid = int(sheet["id"])
            for w in sheet.get("wires", []):
                if w[4]:
                    sch_wires_by_sheet_net[sid][w[4]].append((float(w[0]), float(w[1]), float(w[2]), float(w[3])))
                    all_sch_nets.add(w[4])
    sch_wires_by_net = sch_wires_by_sheet_net.get(def_id, {})

    # Pull real rail currents & source/load annotations from kicad-physics rails study
    rail_info: dict[str, dict[str, Any]] = {}
    if physics and physics.get("present"):
        for chk in physics.get("checks", []):
            if chk.get("check") == "rails":
                for r in chk.get("rows", []):
                    if r.get("net"):
                        rail_info[r["net"]] = r

    # Build flow groups:
    # 1) High-current / Power rails (any net in physics rails, plus power/power_path nets)
    # 2) Control / Sense / Signal nets
    # 3) Ground return
    paths: list[dict[str, Any]] = []

    def _source_point_for_net(net: str) -> tuple[float, float] | None:
        ri = rail_info.get(net)
        if ri and ri.get("sources"):
            src_ref = ri["sources"][0].split(":")[0]
            for r, pnum, x, y in net_pads.get(net, []):
                if r == src_ref:
                    return (x, y)
        # Prefer connector J* as source, then voltage/IC outputs, then lowest-numbered ref
        pads = net_pads.get(net, [])
        for prefix in ("J", "P", "U", "IC", "Q", "R", "D"):
            for r, _, x, y in pads:
                if r.upper().startswith(prefix):
                    return (x, y)
        return (pads[0][2], pads[0][3]) if pads else None

    # Categorize nets cleanly into 3 interactive flow channels
    channel_specs = [
        ("power", "Main Power / Load Current", "#f97316", "Power rails and high-current load path"),
        ("signal", "Control / Sense / Bias Signals", "#22d3ee", "Analog sense, reference, logic drive, and bias nets"),
        ("ground", "Ground Return", "#60a5fa", "Return current path back to connector / source GND"),
    ]

    for cid, label, color, desc in channel_specs:
        ch_nets: list[str] = []
        pcb_segs: list[list[int | float]] = []
        sch_segs: list[list[int | float]] = []
        sch_segs_by_sheet: dict[str, list[list[int | float]]] = {}
        annotations: list[dict[str, Any]] = []

        for net in sorted(set(pcb_tracks_by_net.keys()) | all_sch_nets):
            cls = _classify_net(net)
            if cid == "power" and cls not in ("power", "power_path") and net not in rail_info:
                continue
            if cid == "ground" and cls != "ground":
                continue
            if cid == "signal" and (cls in ("power", "power_path", "ground", "nc") or net in rail_info):
                continue
            if cid == "power" and cls == "ground":
                continue

            ch_nets.append(net)
            sp = _source_point_for_net(net)
            ordered_pcb = _order_segments(pcb_tracks_by_net.get(net, []), sp)
            pcb_segs.extend(ordered_pcb)

            sw = sch_wires_by_net.get(net, [])
            sch_start = (sw[0][0], sw[0][1]) if sw else None
            sch_segs.extend(_order_segments(sw, sch_start))

            for sid, net_map in sch_wires_by_sheet_net.items():
                sw_s = net_map.get(net)
                if sw_s:
                    ordered_s = _order_segments(sw_s, (sw_s[0][0], sw_s[0][1]))
                    sch_segs_by_sheet.setdefault(str(sid), []).extend(ordered_s)

            if net in rail_info:
                ri = rail_info[net]
                if ordered_pcb:
                    mid = ordered_pcb[len(ordered_pcb) // 2]
                    annotations.append(
                        {
                            "net": net,
                            "text": f"{net}: {ri.get('current_A', '?')} A ({ri.get('drop_mV', 0):.1f} mV)",
                            "x": rd((mid[0] + mid[2]) / 2),
                            "y": rd((mid[1] + mid[3]) / 2),
                            "lid": mid[4] if len(mid) > 4 else None,
                        }
                    )

        if ch_nets:
            paths.append(
                {
                    "id": cid,
                    "label": label,
                    "color": color,
                    "desc": desc,
                    "nets": ch_nets,
                    "pcb_segs": pcb_segs,
                    "sch_segs": sch_segs,
                    "sch_segs_by_sheet": sch_segs_by_sheet,
                    "annotations": annotations,
                }
            )

    return {"channels": paths}
