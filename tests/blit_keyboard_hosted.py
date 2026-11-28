#!/usr/bin/env python3
"""Blit Keyboard (control-panel/blit.hibr's blit_keyboard) hosted as Hibr
hosts it: read by a real desktop (dt_regload), run in its own process, and
worked through the Control Panel window with keys and clicks against a real
blit-server with a keyboard that repeats, a mouse and a keypad that does
not. Only keyboards are offered; repeat shows only for one that repeats;
repeat, the lock lamps at start and the modifier roles are staged and saved
per keyboard; the keyboards in use are live. Run by
tests/blit_keyboard_gate.rb, which gives BLIT_GATE_URL (a server with no
token).
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blit_hosted as H
from blit_hosted import screen

api = H.Blit(os.environ["BLIT_GATE_URL"], "")
B = os.path.join(H.BUNDLES, "control-panel")
FILES = [os.path.join(B, "blit.hibr"), os.path.join(B, "blitglyphs.hibr")]
OBS = "/v1/diagnostics/observation"
px = H.Proxy(api.url)
# Every file the gate makes is under a scratch name of screen.py's, which
# its exit -- a pass, a failure or SIGTERM -- sweeps away.
work = H.scratch("blitkbd")
os.makedirs(work)
DONE = []
SAVE = "Save all staged Blit settings"


def ok(name, cond, show=None):
    screen.check(name, bool(cond), show)
    if cond:
        DONE.append(name)
    return cond


def device(name):
    for x in api.get(OBS)["input_devices"]["devices"]:
        if x["name"] == name:
            return x.get("configuration", {})
    return None


def keyboards():
    return api.get("/v1/input/keyboards")


def label(start):
    for r, l, v in d.rows():
        if l.startswith(start):
            return l
    return start


def value(lbl):
    return (d.val(lbl) or "").replace("▾", "").strip()


def save(cond):
    for _ in range(3):
        d.act(SAVE)
        if d.wait(cond, 6):
            return True
    return False


try:
    d = H.Desk(FILES, "blit_keyboard", env={"BCP_URL": px.url},
               config=os.path.join(work, "config"), home=work, tall=40)
    ok("Blit Keyboard is listed, its pane shown",
       any(s.strip().endswith("Blit Keyboard") for r, s in d.listside()) and d.row("Blit keyboards"), d.dump())
    ok("connected, with every row", d.wait(lambda: (d.status() or "").startswith("Connected") and d.row("Device")
                                           and len(d.rows()) >= 15, 12), d.dump())
    ok("only keyboards are offered: the mouse is not",
       sorted(d.offered("Device")) == ["Gate Keyboard", "Gate Keypad"], d.offered("Device"))
    d.choose("Device", "Gate Keyboard")
    ok("a keyboard that repeats offers its repeat",
       d.wait(lambda: value("Device") == "Gate Keyboard" and d.labelled("Repeat Delay (")
              and d.labelled("Repeat Rate ("), 4), d.dump())
    ok("Caps Lock at Start: unset is offered until a lamp is set, then off and on",
       value("Caps Lock at Start") == "unset" and d.offered("Caps Lock at Start") == ["unset", "off", "on"],
       d.offered("Caps Lock at Start"))
    roles = d.offered("Caps Lock Key Is")
    t = time.time()
    cfg = device("Gate Keyboard")
    delay0 = cfg.get("repeat_delay_ms", 250)
    rate0 = cfg.get("repeat_rate_hz", 33)
    d.step(label("Repeat Delay ("), (400 - delay0) // 25)
    d.step(label("Repeat Rate ("), 25 - rate0)
    ok("repeat staged: 400 ms, 25 a second",
       d.wait(lambda: d.row("Repeat Delay (400 ms)") and d.row("Repeat Rate (25 a second)"), 4), d.dump())
    d.slide(label("Repeat Delay ("), 10)
    stayed = d.wait(lambda: d.row("Repeat Delay (2000 ms)"), 3)
    d.step(label("Repeat Delay ("), 1)
    d.t.collect(0.4)
    stayed = stayed and d.row("Repeat Delay (2000 ms)")
    d.step(label("Repeat Delay ("), -64)
    ok("the delay's slider ends at 2000 ms: a step past it stays, so 99999 is never staged",
       stayed and d.wait(lambda: d.row("Repeat Delay (400 ms)"), 4), d.dump())
    d.choose("Caps Lock at Start", "on")
    d.choose("Num Lock at Start", "on")
    d.choose("Caps Lock Key Is", "Control")
    d.choose("Super Key Is", "Alt")
    ok("the roles offered are the ones Blit keeps (no Escape)",
       roles == ["Caps Lock", "Control", "Alt", "Super", "Nothing"], roles)
    ok("once a lamp is set: off and on, on in force",
       value("Caps Lock at Start") == "on" and d.offered("Caps Lock at Start") == ["off", "on"],
       d.offered("Caps Lock at Start"))
    ok("lamps and roles staged as shown",
       value("Num Lock at Start") == "on" and value("Caps Lock Key Is") == "Control" and value("Super Key Is") == "Alt",
       d.dump())
    d.step(label("Repeat Delay ("), 1)
    ok("the delay steps by 25", d.wait(lambda: d.row("Repeat Delay (425 ms)"), 3), d.dump())
    ok("nothing sent until Save", not [x for x in px.since(t) if x[1] != "GET"], px.since(t))
    ok("Save writes the keyboard's settings",
       save(lambda: device("Gate Keyboard").get("repeat_delay_ms") == 425), device("Gate Keyboard"))
    ok("and is not reported refused", not (d.status() or "").startswith("Saved, but"), d.status())
    c = device("Gate Keyboard")
    ok("repeat 425 ms and 25 a second, both lamps on at start",
       c.get("repeat_rate_hz") == 25 and c.get("caps_lock_boot") is True and c.get("num_lock_boot") is True, c)
    ok("Caps Lock is Control, both Super keys Alt",
       c.get("modifiers", {}).get("58") == "control" and c.get("modifiers", {}).get("125") == "alt"
       and c.get("modifiers", {}).get("126") == "alt", c)

    # A keyboard that does not repeat says so and offers no repeat rows.
    d.choose("Device", "Gate Keypad")
    ok("a keyboard that does not repeat offers no repeat, and says so",
       d.wait(lambda: value("Device") == "Gate Keypad" and d.row("This keyboard does not repeat keys")
              and not d.labelled("Repeat Delay ("), 4), d.dump())
    ok("and its lamp is unset in Blit", "caps_lock_boot" not in device("Gate Keypad"), device("Gate Keypad"))

    # The keyboards (Blit 0.3.93), live like the font: phonetic Arabic
    # added from the system's layouts and variants, made the one in use.
    ok("the keyboards in use", d.row("In Use"), d.dump())
    # The system's layouts are a list longer than the screen: chosen as a
    # person chooses, the list walked down to Arabic.
    d.choose("Add Layout", "Arabic")
    ok("Arabic chosen on the Add Layout list", d.wait(lambda: value("Add Layout") == "Arabic", 4), value("Add Layout"))
    ok("Arabic chosen: its variants offered",
       d.wait(lambda: d.row("Variant") and "Arabic (Macintosh, phonetic)" in d.offered("Variant"), 8), d.dump())
    d.choose("Variant", "Arabic (Macintosh, phonetic)")
    d.act("Add Keyboard")
    ok("added live", d.wait(lambda: len(keyboards()["keyboards"]) > 1
                            and keyboards()["keyboards"][1].get("variant") == "mac-phonetic", 6), keyboards())
    d.wait(lambda: "Arabic (Macintosh, phonetic)" in d.offered("In Use"), 6)
    for _ in range(3):
        d.choose("In Use", "Arabic (Macintosh, phonetic)")
        if d.wait(lambda: keyboards()["current"] == 1, 4):
            break
    ok("and made the one in use", keyboards()["current"] == 1, keyboards())
    # A device edit staged, the keyboard switched outside the pane (as the
    # desktop's switcher does), then Save: the switch stays, nothing refused.
    d.choose("Device", "Gate Keyboard")
    d.wait(lambda: d.labelled("Repeat Delay ("), 4)
    d.step(label("Repeat Delay ("), 3)
    d.wait(lambda: d.row("Repeat Delay (500 ms)"), 3)
    st, _ = api.req("PUT", "/v1/input/keyboards", {"current": 0})
    t = time.time()
    d.wait(lambda: px.since(t, "GET", "/v1/input/keyboards"), 20)
    d.t.collect(0.5)
    ok("Save after a switch made outside: not refused, the staged delay saved",
       st == 200 and save(lambda: device("Gate Keyboard").get("repeat_delay_ms") == 500)
       and not (d.status() or "").startswith("Saved, but"), (st, d.status()))
    k = keyboards()
    ok("the outside switch stays, the added keyboard kept",
       k["current"] == 0 and len(k["keyboards"]) > 1 and k["keyboards"][1].get("layout") == "ara", k)
    rm = d.labelled("Remove Arabic") or d.labelled("Remove ")
    for _ in range(3):
        d.act(rm)
        if d.wait(lambda: len(keyboards()["keyboards"]) == 1, 4):
            break
    ok("removed live, the first still in use", len(keyboards()["keyboards"]) == 1 and keyboards()["current"] == 0,
       keyboards())
    d.close()
finally:
    try:
        d.close()
    except Exception:
        pass
    px.stop()

print("BLIT_KEYBOARD_HOSTED_CHECKS %d" % len(DONE))
screen.report()
