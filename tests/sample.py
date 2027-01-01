"""A small made-up review for the tests of the page: two sheets, a board with four layers and a few parts, findings of every
kind, a study, notes. Every text in it is hostile: if one of them ever became HTML, a test would see it."""
from pathlib import Path
from types import SimpleNamespace

from kicad_review import diff
from kicad_review import model as m
from kicad_review.notes import Notes
from kicad_review.project import Project

EVIL = "<img src=x onerror=\"window.hacked=1\"></script><script>window.hacked=1</script>'\"&amp;\u2028"
LAYERS = [("F.Cu", "copper", "front", "#C83434"), ("In1.Cu", "copper", "inner", "#7FC87F"),
          ("In2.Cu", "copper", "inner", "#CE7D2C"), ("B.Cu", "copper", "back", "#4D7FC4"),
          ("F.SilkS", "silk", "front", "#F2EDA1"), ("B.SilkS", "silk", "back", "#E8B2A7"),
          ("F.Mask", "mask", "front", "#D864FF"), ("Edge.Cuts", "edge", "", "#D0D2CD")]


def picture(color="", paper="", runs=(), box=(0, 0, 80, 60)):
    ink = "layer" if color else "#840000"
    return {"box": list(box), "paper": paper, "color": color, "images": [], "texts": [],
            "styles": [["none", 1, ink, 1, 200, ""], [ink, 1, "none", 1, 0, ""], [ink, 1, "none", 1, 0, "", "pour"]],
            "runs": [list(r) for r in runs]}


def board():
    b = m.Board(Path("/secret/customer/sample.kicad_pcb"), "ab" * 32, "20241229 (KiCad 9.0)", EVIL, "B", "2026-12-31", EVIL)
    b.layers = [m.Layer(name, name if name != "In1.Cu" else "GND " + EVIL, kind, side) for name, kind, side, _ in LAYERS]
    b.outlines = [[(10, 10), (70, 10), (70, 50), (10, 50)]]
    b.cutouts = [[(55, 35), (60, 35), (60, 40), (55, 40)]]
    b.thickness = 1.6
    b.mask_color, b.finish = "Green", "ENIG"

    def pad(number, x, y, net, layer="F.Cu", name=""):
        corners = [(x - .5, y - .4), (x + .5, y - .4), (x + .5, y + .4), (x - .5, y + .4)]
        return m.Pad(number, net, name, "passive", "smd", x, y, (layer,), [("poly", corners)], uuid=f"pad-{x}-{y}")

    def body(x, y, w, h):
        return [(x - w, y - h), (x + w, y - h), (x + w, y + h), (x - w, y + h)]

    r1 = m.Footprint("R1", "10k", "Resistor_SMD:R_0402", 20, 20, 90, "front", "fp-r1", "/root/sym-r1", "smd",
                     body=body(20, 20, 1.6, .8), pads=[pad("1", 19, 20, "+3V3"), pad("2", 21, 20, "/CH1/OUT")])
    r2 = m.Footprint("R2", EVIL, "Resistor_SMD:R_0402", 20, 40, 0, "back", "fp-r2", "/root/sym-r2", "smd",
                     body=body(20, 40, 1.6, .8), dnp=True,
                     pads=[pad("1", 19, 40, "/CH1/OUT", "B.Cu"), pad("2", 21, 40, "GND", "B.Cu")])
    u1 = m.Footprint("U1", "MCU " + EVIL, "Package_SO:SOIC-4", 40, 30, 0, "front", "fp-u1", "/root/sheet/sym-u1", "smd",
                     description=EVIL, datasheet="https://example.com/u1.pdf",
                     fields={"MPN": EVIL, "Tolerance": "1%"}, body=body(40, 30, 3, 3),
                     pads=[pad("1", 38, 29, "+3V3", name="VDD"), pad("2", 38, 31, "/CH1/OUT", name="PA0"),
                           pad("3", 42, 31, "GND", name="GND"),
                           pad("4", 42, 29, "unconnected-(U1-NC-Pad4)", name="NC")])
    h1 = m.Footprint("H1", "Hole", "MountingHole:MountingHole_3.2mm", 14, 14, 0, "front", "fp-h1", "", "",
                     body=body(14, 14, 3, 3),
                     pads=[m.Pad("", "", kind="hole", x=14, y=14, hole=(14, 14, 3.2, 3.2, 0), uuid="pad-h1")])
    b.footprints = [r1, r2, u1, h1]
    b.tracks = [m.Track("/CH1/OUT", "F.Cu", .25, [(21, 20), (30, 20)], "t1"),
                m.Track("/CH1/OUT", "F.Cu", .25, [(30, 20), (31.5, 21.5), (30, 23)], "t2"),
                m.Track("/CH1/OUT", "F.Cu", .25, [(30, 23), (38, 31)], "t3"),
                m.Track("/CH1/OUT", "B.Cu", .3, [(30, 20), (19, 40)], "t4"),
                m.Track("+3V3", "F.Cu", .5, [(19, 20), (19, 29)], "t5"),
                m.Track("+3V3", "F.Cu", .5, [(19, 29), (38, 29)], "t6")]
    b.vias = [m.Via("/CH1/OUT", 30, 20, .6, .3, "F.Cu", "B.Cu", "through", uuid="v1"),
              m.Via("GND", 50, 31, .6, .3, "F.Cu", "In1.Cu", "blind", uuid="v2")]
    b.zones = [m.Zone("GND", EVIL, ("In1.Cu",), [(12, 12), (68, 12), (68, 48), (12, 48)],
                      [("In1.Cu", [(12, 12), (68, 12), (68, 48), (12, 48)])], True, uuid="z1")]
    b.notes = ["The board holds something " + EVIL]
    return b


def schematic():
    def pin(number, name, x, y, net):
        return m.Pin(number, name, "passive", x, y, net)

    root = m.Sheet("sample", "/", "/root", "1", "sample.kicad_sch", title=EVIL, rev="B", width=297, height=210)
    root.symbols = [
        m.Symbol("R1", 1, 1, "10k", "Device:R", 50, 50, (48, 46, 52, 54),
                 [pin("1", "", 50, 46, "+3V3"), pin("2", "", 50, 54, "/CH1/OUT")], uuid="sym-r1"),
        m.Symbol("R2", 1, 1, EVIL, "Device:R", 80, 50, (78, 46, 82, 54),
                 [pin("1", "", 80, 46, "/CH1/OUT"), pin("2", "", 80, 54, "GND")], uuid="sym-r2", dnp=True),
        m.Symbol("#PWR01", 1, 1, "+3V3", "power:+3V3", 50, 40, (48, 36, 52, 40),
                 [pin("1", "", 50, 40, "+3V3")], uuid="pwr1", power=True)]
    root.wires = [m.Wire(50, 40, 50, 46, "+3V3"), m.Wire(50, 54, 120, 54, "/CH1/OUT"),
                  m.Wire(150, 90, 180, 90, "", True, nets=[])]
    root.labels = [m.Label("global", EVIL, 100, 54, 0, (100, 52, 110, 56), "/CH1/OUT")]
    root.boxes = [m.SheetBox("CH1", "ch1.kicad_sch", (120, 40, 160, 70), 1,
                             [m.Label("pin", "OUT", 120, 54, 0, (120, 53, 126, 55), "/CH1/OUT")]),
                  m.SheetBox("Lost " + EVIL, "lost.kicad_sch", (180, 40, 200, 70), -1, [])]
    ch1 = m.Sheet("CH1", "/CH1/", "/root/sheet", "2", "ch1.kicad_sch", 0, "Channel", width=210, height=148)
    ch1.symbols = [m.Symbol("U1", 1, 1, "MCU", "MCU:X", 100, 70, (90, 60, 110, 80),
                            [pin("1", "VDD", 90, 64, "+3V3"), pin("2", "PA0", 90, 70, "/CH1/OUT"),
                             pin("3", "GND", 110, 70, "GND"), pin("4", "NC", 110, 64, "unconnected-(U1-NC-Pad4)")],
                            uuid="sym-u1")]
    ch1.wires = [m.Wire(60, 70, 90, 70, "/CH1/OUT")]
    ch1.labels = [m.Label("sheet", "OUT", 60, 70, 180, (52, 68, 60, 72), "/CH1/OUT")]
    s = m.Schematic(Path("/secret/customer/sample.kicad_sch"), [root, ch1],
                    {"sample.kicad_sch": "cd" * 32, "ch1.kicad_sch": "ef" * 32}, "12" * 32, ["lost.kicad_sch"])
    s.notes = ["A sheet holds something " + EVIL]
    return s


def parts():
    return [
        m.Part("R1", "10k", "R_0402", fields={"Tolerance": "1%"}, footprint=0, symbols=[(0, 0)],
               pins=[("1", "", "+3V3", "passive"), ("2", "", "/CH1/OUT", "passive")]),
        m.Part("R2", EVIL, "R_0402", dnp=True, footprint=1, symbols=[(0, 1)],
               pins=[("1", "", "/CH1/OUT", "passive"), ("2", "", "GND", "passive")]),
        m.Part("U1", "MCU " + EVIL, "SOIC-4", EVIL, "https://example.com/u1.pdf", {"MPN": EVIL}, footprint=2,
               symbols=[(1, 0)],
               pins=[("1", "VDD", "+3V3", "power_in"), ("2", "PA0", "/CH1/OUT", "output"),
                     ("3", "GND", "GND", "power_in"), ("4", "NC", "unconnected-(U1-NC-Pad4)", "no_connect")]),
        m.Part("H1", "Hole", "MountingHole_3.2mm", footprint=3)]


def findings():
    P, F = m.Place, m.Finding
    note = {"id": "N-00000001", "title": "Move R1 " + EVIL, "severity": "high", "status": "open", "text": EVIL,
            "author": "Ada", "date": "2026-12-31", "parts": ["R1"], "pins": ["R1.1"], "nets": ["/CH1/OUT"],
            "x": 20.0, "y": 20.0, "side": "front"}
    return [
        F("N-00000001", "note", "N-00000001", note["title"], "high", note["title"], EVIL, places=[P(20, 20, "F.Cu")],
          parts=[0], pins=[(0, "1")], nets=["/CH1/OUT"], note=note),
        F("DRC-clearance-11111111", "drc", "clearance", "Clearance violation", "high",
          "Track of OUT too close to pad 1 of R1: 0.12 mm, needs 0.2 mm", EVIL, "Move it.",
          [P(19.5, 20, "F.Cu"), P(21, 20, "F.Cu")], [0], [(0, "1")], ["/CH1/OUT", "+3V3"]),
        F("DRC-clearance-22222222", "drc", "clearance", "Clearance violation", "high",
          "Track of OUT too close to pad 2 of U1", "", "", [P(38, 31, "F.Cu")], [2], [(2, "2")], ["/CH1/OUT"]),
        F("study-rails-VDD-drop", "study", "rails", "Supply rails", "high", "Rail VDD drops 212 mV, limit 150 mV", "", "",
          [P(38, 29, "F.Cu")], [2], [], ["+3V3"], study=("kicad-physics", "rails")),
        F("ERC-pin_not_connected-33333333", "erc", "pin_not_connected", "Pin not connected", "medium",
          "Pin 4 of U1 is not connected " + EVIL, "", "", [P(110, 64, sheet=1)], [2], [(2, "4")]),
        F("DRC-silk_overlap-44444444", "drc", "silk_overlap", "Silkscreen overlap", "medium",
          "Silkscreen of R2 lies on copper", "", "", [P(20, 40, "B.Cu")], [1], [], [], "accepted",
          {"decision": "accept", "reason": "Seen " + EVIL, "by": "Ada", "date": "2026-12-31"}),
        F("check-hole-H1", "check", "hole", "Mounting holes", "low", "H1 has no net", "", "", [P(14, 14)], [3])]


def studies():
    rows = [m.Row(["VDD", "212 mV", "150 mV", "over the limit"], "fail", m.Place(38, 29, "F.Cu"), ["U1"], ["+3V3"]),
            m.Row(["GND", "12 mV", "no limit set", "–"], "", None, [], ["GND"])]
    return [m.Study("kicad-physics", "rails", "Supply rails " + EVIL, "failed", [], "Rail VDD drops 212 mV, limit 150 mV",
                    "2026-12-30T10:00:00Z", "0.2.0", ["Guessed " + EVIL],
                    [m.Table("Rails", ["Rail", "Drop", "Limit", "Result"], rows)]),
            m.Study("kicad-spice", "input-filter", "Input filter", "passed", ["the schematic"], "", "2026-12-29T10:00:00Z",
                    "0.2.0", [], [m.Table("AC", ["Probe", "Value"], [m.Row(["out", "–3.0 dB"], "ok")])]),
            m.Study("kicad-spice", "gate-driver", "Gate driver", "passed", tables=[m.Table("", ["Probe", "Value"], [
                m.Row(["R2.1", "4.9 V"], "ok", m.Place(20, 40, "B.Cu"), ["R2"]), m.Row(["all of it", "1.2 W"])])],
                guessed={"Q1": "no model " + EVIL}),
            m.Study("kicad-physics", "thermal", "Temperatures", "missing")]


def review(**more):
    """A review as review.make() gives it, with everything in it."""
    accepted = {"findings": {"DRC-silk_overlap-44444444": "Silkscreen of R2 lies on copper"}, "decision": "accept",
                "reason": "Seen " + EVIL, "by": "Ada", "date": "2026-12-31"}
    all_ = findings()
    r = SimpleNamespace(
        project=Project("sample", Path("/secret/customer"), warnings=["Keep in mind " + EVIL]),
        kicad=SimpleNamespace(version="10.0.9"), board=board(), schematic=schematic(),
        nets={"+3V3": "Power", "GND": "Default", "/CH1/OUT": EVIL}, parts=parts(), studies=studies(), findings=all_,
        git={"commit": "0123456789abcdef", "dirty": True}, variant="",
        notes=Notes("sample.review.toml", "99" * 32, notes=[f.note for f in all_ if f.note], decisions=[accepted]),
        messages=["A note names X9 " + EVIL], result="fail",
        checked=[m.Checked("Design rules (DRC)", "done", "KiCad 10.0.9: 2 errors, 1 warning"),
                 m.Checked("Electrical rules (ERC)", "done", "KiCad 10.0.9: 1 warning"),
                 m.Checked("Temperatures (kicad-physics)", "missing", "never run"),
                 m.Checked("Rules switched off", "skipped", "2: " + EVIL, False)])
    for key, value in more.items():
        setattr(r, key, value)
    return r


def changes():
    P, C = m.Place, diff.Change
    return [C(diff.CONNECTIONS, "changed", "Net OUT", ["it was called PWM " + EVIL], nets=["/CH1/OUT"]),
            C(diff.PARTS, "removed", "C9 100n", ["between +3V3 and GND"], [P(60, 20)]),
            C(diff.PARTS, "added", "U1 MCU", [], [P(40, 30)], [2]),
            C(diff.PARTS, "changed", "R1, R2", ["value: 4k7 to " + EVIL], [P(20, 20), P(20, 40)], [0, 1]),
            C(diff.RULES, "changed", "Which design rules are errors", ["clearance: error to ignore"]),
            C(diff.SCHEMATIC, "changed", "Sheet CH1", ["1 wire added"], [P(75, 70, "", 1)])]


def pictures():
    front = "M18.5 19.6h1v.8h-1zM20.5 19.6h1v.8h-1zM37.5 28.6h1v.8h-1zM37.5 30.6h1v.8h-1zM41.5 30.6h1v.8h-1z" \
            "M41.5 28.6h1v.8h-1z"
    drawn = {"F.Cu": [[0, "M21 20L30 20M30 23L38 31M19 20V29H38"], [1, front]],
             "In1.Cu": [[2, "M12 12H68V48H12z"]],
             "B.Cu": [[0, "M30 20L19 40"], [1, "M18.5 39.6h1v.8h-1zM20.5 39.6h1v.8h-1z"]],
             "F.SilkS": [[0, "M37 27H43V33H37z"]],
             "Edge.Cuts": [[0, "M10 10H70V50H10z"]]}
    layers = {name: picture(color, runs=drawn.get(name, [])) for name, _, _, color in LAYERS}
    root = picture(paper="#F5F4EF", box=(0, 0, 297, 210), runs=[
        [0, "M48 46H52V54H48zM78 46H82V54H78zM120 40H160V70H120zM180 40H200V70H180zM50 40V46M50 54H120"]])
    ch1 = picture(paper="#F5F4EF", box=(0, 0, 210, 148), runs=[[0, "M90 60H110V80H90zM60 70H90"]])
    return {"by": "kicad", "layers": layers, "sheets": [root, ch1]}


if __name__ == "__main__":                  # python tests/sample.py page.html: writes the page of the browser tests
    import sys

    from kicad_review import page, pagedata
    page.write(pagedata.make(review(), pictures(), "v1.0", changes()), sys.argv[1])
