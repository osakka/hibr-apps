#!/usr/bin/env python3
"""Blit Mouse (control-panel/blit.hibr's blit_mouse) hosted as Hibr hosts it:
read by a real desktop (dt_regload), run in its own process, worked through
the Control Panel window with keys and clicks against a real blit-server
with two input devices -- a mixed keyboard-and-pointer (it must not be
ignored) and a touchpad. What is checked is what the window shows and what
Blit records. Run by tests/blit_mouse_gate.rb, which gives BLIT_GATE_URL
(a server with no token).
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blit_hosted as H
from blit_hosted import screen

api = H.Blit(os.environ["BLIT_GATE_URL"], "")
B = os.path.join(H.BUNDLES, "control-panel")
FILES = [os.path.join(B, "blit.hibr"), os.path.join(B, "blitglyphs.hibr")]
px = H.Proxy(api.url)
# Every file the gate makes is under a scratch name of screen.py's, which
# its exit -- a pass, a failure or SIGTERM -- sweeps away.
work = H.scratch("blitmouse")
os.makedirs(work)
DONE = []
SAVE = "Save all staged Blit settings"


def ok(name, cond, show=None):
    screen.check(name, bool(cond), show)
    if cond:
        DONE.append(name)
    return cond


def pointer():
    return api.get("/v1/settings")["effective"]["pointer"]


def device(n):
    return api.get(OBS)["input_devices"]["devices"][n]["configuration"]


OBS = "/v1/diagnostics/observation"


def save(cond):
    """Save all staged Blit settings, until what it saved is in Blit."""
    for _ in range(3):
        d.act(SAVE)
        if d.wait(cond, 6):
            return True
    return False


def bounded(name, top, back, steps):
    """A slider slid to its end, stepped once past it, and stepped back."""
    d.slide(label(name + " ("), 10)
    if not d.wait(lambda: d.row(name + " " + top), 3):
        return False
    d.step(label(name + " ("), 1)
    d.t.collect(0.5)
    stayed = bool(d.row(name + " " + top))
    d.step(label(name + " ("), -steps)
    return stayed and d.wait(lambda: d.row(name + " " + back), 4)


def label(start):
    """The label of the row that starts with start (a slider's says its value)."""
    for r, l, v in d.rows():
        if l.startswith(start):
            return l
    return start


try:
    d = H.Desk(FILES, "blit_mouse", env={"BCP_URL": px.url},
               config=os.path.join(work, "config"), home=work, tall=40)
    ok("Blit Mouse is listed, its pane shown",
       any(s.strip().endswith("Blit Mouse") for r, s in d.listside()) and d.row("Blit pointer and devices"), d.dump())
    ok("connected, with every row", d.wait(lambda: (d.status() or "").startswith("Connected") and d.row("Device")
                                           and len(d.rows()) >= 20, 12), d.dump())
    devs = api.get(OBS)["input_devices"]["devices"]
    ok("the mixed keyboard-and-pointer device is a pointer, and the one shown first",
       d.val("Device").startswith(devs[0]["name"]) and devs[0]["name"] == "Pointer 0", (d.val("Device"), [x["name"] for x in devs]))
    t = time.time()
    # A list's choice is the value chosen, never a further step.
    d.choose("Shape", "precision")
    ok("a shape chosen from its list is the one staged", d.wait(lambda: d.val("Shape").startswith("precision"), 3), d.dump())
    ok("the list offers Blit's three shapes and nothing else", d.offered("Shape") == ["arrow", "hand", "precision"])
    d.choose("Shape", "arrow")
    d.choose("Palette", "amber")
    ok("a palette chosen", d.wait(lambda: d.val("Palette").startswith("amber"), 3), d.dump())
    d.choose("Palette", "pearl")
    d.choose("Device", "Pointer 1")
    ok("the other pointer chosen from the device list",
       d.wait(lambda: d.val("Device").startswith("Pointer 1"), 3) and d.row(devs[1]["id"]), d.dump())
    d.choose("Device", "Pointer 0")
    d.wait(lambda: d.val("Device").startswith("Pointer 0"), 3)
    d.step("Shape", 1)
    d.step("Palette", 1)
    d.act("Shadow")
    d.slide(label("Pointer Size ("), 6)
    d.step(label("Sensitivity ("), 15)
    d.slide(label("Device Wheel Step ("), 4)
    d.act("Natural Scroll")
    d.step("Acceleration", 1)
    ok("each staged as shown: hand, obsidian, no shadow, 48 px, 175 %, wheel 4, natural, adaptive",
       d.wait(lambda: d.val("Shape").startswith("hand") and d.val("Palette").startswith("obsidian")
              and d.val("Shadow") == "[ ]" and d.row("Pointer Size (48 px)") and d.row("Sensitivity (175%)")
              and d.row("Device Wheel Step (4)") and d.val("Natural Scroll") == "[x]"
              and d.val("Acceleration").startswith("adaptive"), 5), d.dump())
    ok("and nothing sent until Save", not [x for x in px.since(t) if x[1] != "GET"], px.since(t))
    ok("Save writes them to Blit",
       save(lambda: pointer()["size_px"] == 48) and pointer()["shape"] == "hand" and pointer()["palette"] == "obsidian"
       and pointer()["shadow"] is False, pointer())
    c0 = device(0)
    ok("the device's own: sensitivity, wheel step, acceleration, natural scroll",
       c0["sensitivity_percent"] == 175 and c0["scroll_step"] == 4 and c0["acceleration"]["profile"] == "adaptive"
       and c0["natural_scroll"] is True, c0)
    ok("the other device untouched", device(1)["sensitivity_percent"] == 100, device(1))

    # Tap to Click and its kin are a touchpad's alone.
    ok("a mouse is offered no tap, tap and drag or disable while typing",
       not d.row("Tap to Click") and not d.row("Tap and Drag") and not d.row("Disable While Typing"), d.dump())
    d.step("Device", 1)
    ok("the touchpad, stepped to on the device list",
       d.wait(lambda: d.val("Device").startswith("Pointer 1"), 4), d.dump())
    ok("offers Tap to Click, off as Blit has it",
       d.wait(lambda: d.val("Tap to Click") == "[ ]", 4) and device(1)["tap_to_click"] is False, d.dump())
    d.act("Tap to Click")
    ok("switched on and saved", save(lambda: device(1)["tap_to_click"] is True), device(1))
    ok("Tap and Drag and Disable While Typing, on (Blit ADR 0193)",
       d.wait(lambda: d.val("Tap and Drag") == "[x]" and d.val("Disable While Typing") == "[x]", 6), d.dump())
    d.act("Tap and Drag")
    d.act("Disable While Typing")
    ok("both off and saved", save(lambda: device(1)["tap_and_drag"] is False)
       and device(1)["disable_while_typing"] is False, device(1))

    # Shake to Find (Blit ADR 0234).
    ok("Shake to Find, with Blit's default 160 px",
       d.wait(lambda: d.row("Shake to Find") and d.row("Largest When Shaken (160 px)"), 6)
       and pointer()["shake_max_px"] == 160, d.dump())
    sens = pointer()["shake_sensitivity"]
    d.step(label("Largest When Shaken"), 1)
    d.step(label("Shake Sensitivity"), -1)
    ok("stepped by 8 px and by one", d.wait(lambda: d.row("Largest When Shaken (168 px)")
                                            and d.row("Shake Sensitivity (%d; 10 is a light shake)" % (sens - 1)), 4), d.dump())
    ok("its slider ends at 256: a step past it stays, so 300 is never staged",
       bounded("Largest When Shaken", "(256 px)", "(168 px)", 11), d.dump())
    ok("saved", save(lambda: pointer()["shake_max_px"] == 168) and pointer()["shake_sensitivity"] == sens - 1, pointer())
    ok("Shrink Back Over (Blit 0.3.104)", d.wait(lambda: d.labelled("Shrink Back Over ("), 6), d.dump())
    d.step(label("Shrink Back Over ("), 1)
    ok("stepped by 50 ms", d.wait(lambda: d.row("Shrink Back Over (950 ms)"), 4), d.dump())
    ok("saved", save(lambda: pointer()["shake_shrink_ms"] == 950), pointer())
    d.act("Shake to Find")
    ok("off: its tuning is not offered", d.wait(lambda: not d.labelled("Largest When Shaken"), 4), d.dump())
    ok("saved off", save(lambda: pointer()["shake_to_find"] is False), pointer())

    # The busy pointer (Blit 0.3.106).
    ok("Busy Pointer, Busy After and Spin Once Every",
       d.wait(lambda: d.row("Busy Pointer") and d.labelled("Busy After (") and d.labelled("Spin Once Every ("), 6), d.dump())
    d.step(label("Busy After ("), 1)
    d.step(label("Spin Once Every ("), -1)
    ok("stepped by 250 and 100 ms", d.wait(lambda: d.row("Busy After (2250 ms without an answer)")
                                           and d.row("Spin Once Every (900 ms)"), 4), d.dump())
    ok("its slider ends at 10000 ms: a step past it stays, so 10001 is never staged",
       bounded("Busy After", "(10000 ms without an answer)", "(2250 ms without an answer)", 31), d.dump())
    ok("saved", save(lambda: pointer()["busy_after_ms"] == 2250) and pointer()["busy_spin_ms"] == 900, pointer())
    d.act("Busy Pointer")
    ok("off: the threshold goes, the spin stays",
       d.wait(lambda: not d.labelled("Busy After (") and d.labelled("Spin Once Every ("), 4), d.dump())
    ok("saved off", save(lambda: pointer()["busy_pointer"] is False), pointer())
    # Its look (Blit 0.3.113): said in words, the spokes a step away.
    ok("Busy Pointer Style: a colour wheel, said in words",
       d.wait(lambda: (d.val("Busy Pointer Style") or "").startswith("Colour wheel"), 6), d.val("Busy Pointer Style"))
    d.step("Busy Pointer Style", 1)
    ok("one step on is the spokes", d.wait(lambda: (d.val("Busy Pointer Style") or "").startswith("Spokes"), 4),
       d.val("Busy Pointer Style"))
    ok("saved", save(lambda: pointer()["busy_style"] == "spokes"), pointer())
    d.close()
finally:
    try:
        d.close()
    except Exception:
        pass
    px.stop()

print("BLIT_MOUSE_HOSTED_CHECKS %d" % len(DONE))
screen.report()
