#!/usr/bin/env python3
"""The Blit panes (control-panel/blit.hibr) hosted as Hibr hosts them: read
by a real desktop (dt_regload), run in their own process, and worked through
the Control Panel window with keys and clicks, against a real blit-server.
Every check reads what the window shows or what Blit records -- its API,
the requests it was sent (a pass-through in front of it), the files the
pane keeps -- never the pane's own variables. Run by
tests/blit_panel_gate.rb, which starts the server and gives:

    BLIT_GATE_URL, BLIT_GATE_TOKEN   the server and its token
    BLIT_GATE_SETTINGS_DIR           the folder its settings.json is in

A request the pane refuses while one of its own is in flight -- its quiet
refresh, which by design shows nothing -- is the person's to make again, so
an action whose result has not reached Blit is made again, up to three
times (doing); what reached Blit is what is checked.
"""
import json, os, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blit_hosted as H
from blit_hosted import screen

api = H.Blit(os.environ["BLIT_GATE_URL"], os.environ["BLIT_GATE_TOKEN"])
SETDIR = os.environ["BLIT_GATE_SETTINGS_DIR"]
B = os.path.join(H.BUNDLES, "control-panel")
FILES = [os.path.join(B, "blit.hibr"), os.path.join(B, "blitglyphs.hibr")]
OBS = "/v1/diagnostics/observation"
px = H.Proxy(api.url)
# Every file the gate makes is under a scratch name of screen.py's, which
# its exit -- a pass, a failure or SIGTERM -- sweeps away.
work = H.scratch("blitpanel")
os.makedirs(work)
cfg = os.path.join(work, "config")
home = os.path.join(work, "home")
os.makedirs(home)
DONE = []


def ok(name, cond, show=None):
    screen.check(name, bool(cond), show)
    if cond:
        DONE.append(name)
    return cond


# Program Windows' compositor rows (pane 0.1.32): a stand-in named
# blit-compositor (a copy of sleep) running, and a blit-compositor on PATH
# that says 9.9.9.
fake = os.path.join(work, "fakebin")
os.makedirs(os.path.join(fake, "run"))
open(os.path.join(fake, "blit-compositor"), "w").write("#!/bin/sh\necho 'blit-compositor 9.9.9'\n")
os.chmod(os.path.join(fake, "blit-compositor"), 0o755)
shutil.copy("/bin/sleep", os.path.join(fake, "run", "blit-compositor"))
stand_in = subprocess.Popen([os.path.join(fake, "run", "blit-compositor"), "600"])

ENV = {"BCP_URL": px.url, "PATH": fake + ":" + os.environ["PATH"]}


def desk():
    return H.Desk(FILES, "blit", env=ENV, config=cfg, home=home, tall=110)


def settings():
    return api.get("/v1/settings")


def refresh(d):
    """A read of Blit now, as a person asks for one: Reload (discard draft)."""
    t = time.time()
    doing(lambda: d.act("Reload (discard draft)"),
          lambda: px.since(t, "GET", "/v1/auxiliary-displays"), 5)
    d.wait(lambda: d.row("Backend source") is not None and not (d.status() or "").startswith("Working"), 8)


RETRIES = []


def doing(act, cond, secs=5, tries=3):
    """act, until cond holds: made again (counted in RETRIES) only where
    the pane refused it for a request of its own in flight -- one the
    pass-through saw within a second of the first try."""
    for i in range(tries):
        t = time.time()
        act()
        if d.wait(cond, secs):
            return True
        if not [x for x in px.log if t - 1 <= x[0] <= t + 1]:
            return False
        RETRIES.append(i)
    return False








# The panes' private folders, under the session's own XDG_RUNTIME_DIR (the
# one H.Desk gives the "blit" session): before the first desktop, what a
# person's runtime folder may hold -- a folder of a pane process that has
# ended (with its file, and one left empty), one of a process still running
# (a sleep standing in), and a link named like a pid, to a folder of
# someone else's choosing, which must be left whole.
RT = H.scratch("blitrt-blit")
os.makedirs(RT, mode=0o700, exist_ok=True)
BASES = [os.path.join(RT, "hibr-%s-%d" % (n, os.getuid())) for n in ("blit", "blitglyphs")]
ended = []
for _ in range(2):
    x = subprocess.Popen(["true"])
    x.wait()
    ended.append(str(x.pid))
alive = subprocess.Popen(["sleep", "600"])
target = os.path.join(RT, "linked")
os.makedirs(target)
open(os.path.join(target, "mode"), "w").write("keep\n")
LINK = "999999990"
for b in BASES:
    os.makedirs(b, mode=0o700)
    os.makedirs(os.path.join(b, ended[0]), mode=0o700)
    open(os.path.join(b, ended[0], "mode"), "w").write("drwx------\n")
    os.makedirs(os.path.join(b, ended[1]), mode=0o700)
    os.makedirs(os.path.join(b, str(alive.pid)), mode=0o700)
    open(os.path.join(b, str(alive.pid), "mode"), "w").write("drwx------\n")
    os.symlink(target, os.path.join(b, LINK))


def pidfolders(b):
    return sorted(x for x in os.listdir(b) if x.isdigit())


def folders_ok(b):
    """Only the live sibling and the link: the ended ones swept, none of the
    pane's own processes' left, the link and what it points at whole."""
    return (pidfolders(b) == sorted([str(alive.pid), LINK]) and os.path.islink(os.path.join(b, LINK))
            and open(os.path.join(target, "mode")).read() == "keep\n")


try:
    d = desk()
    # -- registration: read from the file, listed under Hardware --------------
    side = " ".join(s for r, s in d.listside())
    ok("the four Blit panes and Blit Glyphs are listed under Hardware, by their titles",
       all(x in side for x in ("Hardware", "▦ Blit ", "◎ Blit Mouse", "⌨ Blit Keyboard", "◐ Blit Effects", "Blit Glyphs")), d.dump())
    ok("the pane shown is Blit: its Connection rows", d.row("Connection") and d.row("Server"), d.dump())
    ok("the Server is the desktop's kept setting, from its environment",
       d.wait(lambda: d.val("Server") == px.url, 5), d.dump())

    # -- the connection, as a person sets it ----------------------------------
    d.act("Server")
    d.ask(px.url + "/", "Blit Connection")
    ok("a Server typed with a trailing slash is kept without it (pane 0.1.38)",
       d.wait(lambda: d.val("Server") == px.url, 5), d.dump())
    d.act("API Token", prefix=True)
    typed = d.typed(api.token, "Blit Connection")
    ok("the token is masked while it is typed", api.token not in typed and "API Token:" in typed, typed)
    version = api.get("/v1/version")["server_version"]
    ok("the token is kept, and the pane connects to Blit",
       d.wait(lambda: d.val("API Token (remembered)") == "set" and d.row("Backend source")
              and d.status() == "Connected: %s" % version, 10), d.dump())
    conn = os.path.join(cfg, "hibr/blit/connection.json")
    dtconf = os.path.join(cfg, "hibr/desktop.json")
    ok("the token is saved privately: 0600 in a 0700 folder, not in the desktop's settings",
       os.path.exists(conn) and oct(os.stat(conn).st_mode & 0o777) == "0o600"
       and oct(os.stat(os.path.dirname(conn)).st_mode & 0o777) == "0o700"
       and api.token in open(conn).read() and api.token not in open(dtconf).read(), conn)
    ok("the desktop keeps the Server, without the slash",
       json.load(open(dtconf))["settings"].get("BCP_URL") == px.url)
    ok("the Blit pane, starting, swept its ended processes' folders, kept the live one and the link, "
       "and leaves no folder of its own", folders_ok(BASES[0]), (pidfolders(BASES[0]), BASES[0]))

    # -- the rows --------------------------------------------------------------
    rows = d.rows()
    sliders = [l for r, l, v in rows if "●" in v and ("─" in v or "━" in v)]
    ok("the pane has its rows, five of them native sliders: zoom, columns, rows, font size, panel opacity",
       len(rows) > 20 and len(sliders) == 5 and d.labelled("Font size ("), sliders)
    src = settings()["effective"].get("presentation_configuration", {}).get("backend_source") or "Not reported by server"
    ok("Backend source is what Blit reports", d.val("Backend source") == src, (d.val("Backend source"), src))
    ok("native KMS only: no SDL video driver, renderer or backend rows (Blit 0.2.22)",
       not any(d.row(x) for x in ("SDL video driver", "Active renderer", "Requested backend", "Restart required")))
    ok("no Arabic row: Blit draws Arabic one way (ADR 0243)", not d.labelled("Arabic"))

    # -- Startup Login: staged, not sent -------------------------------------
    pane0 = api.get("/v1/topology")["panes"][0]["id"]
    t = time.time()
    d.choose("Preferred primary pane", pane0)
    ok("a preferred pane chosen from its list is staged, and nothing sent",
       d.wait(lambda: d.val("Preferred primary pane").startswith(pane0), 3) and not px.since(t, "PUT"), d.dump())
    ok("the list offers auto and Blit's panes, and the fallback list only its two values",
       d.offered("Preferred primary pane")[:2] == ["auto", pane0] and d.offered("Fallback") == ["first_available", "wait"])
    d.choose("Preferred primary pane", "auto")
    d.choose("Fallback", "wait")
    ok("auto and a fallback staged", d.wait(lambda: d.val("Preferred primary pane").startswith("auto")
                                            and d.val("Fallback").startswith("wait"), 3), d.dump())

    # -- Server: Ctrl-Alt-Backspace, read from Blit and switched through it ---
    zap = lambda: api.get("/v1/control/shutdown-key")["enabled"]
    ok("the zap switch reads Blit's chord", d.val("Ctrl-Alt-Backspace stops Blit") == ("[x]" if zap() else "[ ]"))
    ok("turned off through Blit, which keeps it",
       doing(lambda: d.act("Ctrl-Alt-Backspace stops Blit"), lambda: zap() is False)
       and d.wait(lambda: d.val("Ctrl-Alt-Backspace stops Blit") == "[ ]", 4), d.dump())
    ok("and on again", doing(lambda: d.act("Ctrl-Alt-Backspace stops Blit"), lambda: zap() is True)
       and d.wait(lambda: d.val("Ctrl-Alt-Backspace stops Blit") == "[x]", 4), d.dump())

    # -- Diagnostics: the performance panel ----------------------------------
    hud = lambda: settings()["effective"]["hud"]
    # Blit keeps the chord in its settings, moving their revision: read
    # again, as the pane is before it writes the panel over them.
    refresh(d)
    ok("the performance panel switched on in Blit's settings",
       doing(lambda: d.act("Performance panel"), lambda: hud()["enabled"] is True), hud())
    ok("its corner chosen, the panel left on",
       doing(lambda: d.choose("Panel corner", "bottom-left"), lambda: hud()["corner"] == "bottom-left")
       and hud()["enabled"] is True, hud())
    ok("the hibr section off, the corner kept",
       doing(lambda: d.act("Hibr section"), lambda: hud()["sections"] == ["blit", "graph"])
       and hud()["corner"] == "bottom-left", hud())
    ok("and on again", doing(lambda: d.act("Hibr section"), lambda: hud()["sections"] == ["blit", "hibr", "graph"]), hud())
    refresh(d)
    ok("opacity steps down by 10",
       doing(lambda: d.step("Panel opacity", -1, prefix=True), lambda: hud()["opacity"] == 90), hud())
    ok("the slider's end is Blit's least, 10",
       doing(lambda: d.slide("Panel opacity", 0, prefix=True), lambda: hud()["opacity"] == 10), hud())

    # -- Restart after update (Blit ADR 0205) -------------------------------
    rau = lambda: settings()["effective"]["restart_after_update"]
    refresh(d)
    ok("restart after update: manual reaches Blit",
       doing(lambda: d.choose("Restart after update", "manual"), lambda: rau() == "manual"))
    refresh(d)
    ok("and at-login-screen again",
       doing(lambda: d.choose("Restart after update", "at-login-screen"), lambda: rau() == "at-login-screen"))

    # -- Pixel zoom per display (Blit ADR 0204): a slider snapped to 25 % ----
    disp = api.get("/v1/displays")["displays"][0]
    zoom = lambda: api.get("/v1/displays/%s" % disp["id"])["configuration"]["zoom"]
    refresh(d)
    ok("zoom at 190 on the slider snaps to 200",
       doing(lambda: d.slide(d.labelled(" zoom ("), 3), lambda: zoom() == 200), zoom())
    refresh(d)
    ok("and the row says so", "(200%)" in (d.labelled(" zoom (") or ""), d.labelled(" zoom ("))
    ok("160 snaps to 150", doing(lambda: d.slide(d.labelled(" zoom ("), 2), lambda: zoom() == 150), zoom())
    refresh(d)
    ok("the slider's end takes zoom off, 100",
       doing(lambda: d.slide(d.labelled(" zoom ("), 0), lambda: zoom() == 100), zoom())

    # -- Program Windows: the compositor, running, older, gone ---------------
    refresh(d)
    ok("the compositor on PATH is shown with its version",
       d.wait(lambda: d.val("Compositor") == "blit-compositor 9.9.9", 8), d.dump())
    ok("running the installed build", d.nudged(lambda: d.val("Running") == "Yes, 9.9.9", 12), d.dump())
    os.unlink(os.path.join(fake, "run", "blit-compositor"))
    ok("running a build an upgrade replaced",
       d.nudged(lambda: d.val("Running") == "An older build: Restart Desktop for 9.9.9", 14), d.dump())
    stand_in.kill()
    stand_in.wait()
    ok("not running", d.nudged(lambda: d.val("Running") == "No", 14), d.dump())
    ok("no retired Wayland Screen bridge or gamescope rows",
       not d.row("Wayland Screen bridge") and not d.row("gamescope"))

    # -- states the gate's Blit is never in: its answer rewritten in passing --
    def states(doc):
        doc["settings"]["effective"]["presentation_configuration"] = {
            "backend_source": "saved-settings", "backend_environment_valid": False}
        doc.setdefault("diagnostics", {}).setdefault("render", {})["outputs"] = [
            {"display_id": "display-93", "compositor": {"active": "gles", "requested": "gles", "reason": "",
             "renderer": "AMD Radeon Graphics (radeonsi, rembrandt) | OpenGL ES 3.2 Mesa 25.0.7"}},
            {"display_id": "display-102", "compositor": {"active": "cpu", "requested": "gles",
             "reason": "no GBM scanout surface for the output", "renderer": ""}},
            {"display_id": "display-7", "compositor": {"active": "cpu", "requested": "cpu", "reason": "", "renderer": ""}}]
        doc["diagnostics"]["graphics"] = {"frames": {"dmabuf": {"advertised": False, "unavailable": "cpu compositor"}}}
        doc["sessions"] = {"sessions": [
            {"id": "1", "pane_id": "pane-display-93-2", "frames": {"accepted": 120, "dmabuf": {"accepted": 100},
             "input": {"events": 42, "last_error": "", "routes": [{"image": 7, "state": "live"}]}}},
            {"id": "2", "pane_id": "pane-display-93-1", "frames": {"accepted": 0, "dmabuf": {"accepted": 0},
             "input": {"events": 0, "routes": []}}},
            {"id": "3", "pane_id": "pane-display-102-1", "frames": {"accepted": 5, "dmabuf": {"accepted": 0},
             "input": {"events": 0, "last_error": "sock-disconnected", "routes": []}}}]}
        doc["fonts"] = {"active": {"id": "legacy", "scale": 1.0}}
    px.rewrite[OBS] = states
    refresh(d)
    d.wait(lambda: d.row("display-93"), 6)
    ok("an environment backend that is not valid: Invalid; display disabled",
       d.val("Startup default") == "Invalid; display disabled", d.dump())
    ok("a display on the GPU: its renderer", d.val("display-93") == "GPU (GLES): AMD Radeon Graphics", d.val("display-93"))
    ok("a display that fell back: why",
       d.val("display-102") == "Software (CPU); GPU unavailable: no GBM scanout surface for the output", d.val("display-102"))
    ok("a display asked to compose on the CPU", d.val("display-7") == "Software (CPU)", d.val("display-7"))
    ok("GPU frames not offered, and why", d.val("GPU frames") == "Not offered: cpu compositor", d.val("GPU frames"))
    ok("a pane's frames: by the GPU and copied", d.val("pane-display-93-2 frames") == "100 by the GPU, 20 copied",
       d.val("pane-display-93-2 frames"))
    ok("a pane's input: live, its events", d.val("pane-display-93-2 input") == "Live; 42 events", d.val("pane-display-93-2 input"))
    ok("a pane's input: none, its last error",
       d.val("pane-display-102-1 input") == "None; 0 events; last: sock-disconnected", d.val("pane-display-102-1 input"))
    ok("a pane with no frames gets no row", not d.labelled("pane-display-93-1"), d.dump())
    ok("a font Blit gives no pixel size for: no Font size slider",
       not d.labelled("Font size (") and d.val("Font size") == "Not reported by server", d.dump())
    t = time.time()
    d.act("Font size")
    d.step("Font size", 1)
    time.sleep(1)
    ok("and working its row sends nothing", not px.since(t, "PUT", "/v1/fonts"), px.since(t))
    del px.rewrite[OBS]
    refresh(d)

    # -- Rendering choices: staged, and saved with the grid -----------------
    CMP, FT = "Compositor (save, then restart)", "Frame timing (Save applies)"
    ok("the compositor and frame timing rows are there", d.row(CMP) and d.row(FT), d.dump())
    t = time.time()
    d.choose(CMP, "gles")
    d.choose(CMP, "cpu")
    d.choose(FT, "late")
    d.choose(FT, "immediate")
    ok("each offers its list", d.offered(CMP) == ["gles", "cpu"] and d.offered(FT) == ["late", "immediate"])
    d.step(FT, 1)
    ok("frame timing steps on the arrows, as its list: immediate to late",
       d.wait(lambda: d.val(FT).startswith("late"), 3), d.val(FT))
    d.choose(FT, "immediate")
    d.choose("Fallback", "wait")
    ok("rendering choices are staged, never sent", d.val(CMP).startswith("cpu") and d.val(FT).startswith("immediate")
       and not px.since(t, "PUT") and not px.since(t, "POST") and not px.since(t, "PATCH"), px.since(t))
    output = disp.get("state", {}).get("connector") or disp.get("name")
    d.slide("Columns", 3, prefix=True)
    d.slide("Rows", 2, prefix=True)
    ok("columns and rows staged from their sliders",
       d.wait(lambda: d.row("Columns (3)") and d.row("Rows (2)"), 3) and not px.since(t, "PUT"), d.dump())
    rev0 = settings()["revision"]
    ok("Save as Default writes the staged grid, the compositor and the login choices",
       doing(lambda: d.act("Save as Default"), lambda: settings()["revision"] != rev0)
       and settings()["document"]["display_layouts"][output]["columns"] == 3
       and settings()["document"]["display_layouts"][output]["rows"] == 2
       and settings()["document"]["server"]["kms_compositor"] == "cpu"
       and settings()["document"]["login"]["fallback"] == "wait", settings()["document"])
    ok("frame timing applied", d.wait(lambda: settings()["effective"]["kms_frame_timing"] == "immediate", 4))
    ok("and the pane's revision is Blit's", d.wait(lambda: d.val("Save as Default") == "rev %s" % settings()["revision"], 6),
       d.val("Save as Default"))

    # -- Auxiliaries: Apply is live, Save keeps them -------------------------
    # Named by output and pane: its size, which follows the grid, is not
    # part of the name.
    aux = ["%s pane %s (" % (output, l.split(" pane ")[1].split(" ")[0]) for r, l, v in d.rows()
           if l.startswith("%s pane " % output) and v in ("[ ]", "[x]")]
    ok("an auxiliary pane row per pane Blit can bind", aux, d.dump())
    rev0 = settings()["revision"]
    d.act(aux[0], prefix=True)
    ok("an auxiliary staged", d.wait(lambda: d.val(aux[0], True) == "[x]", 3), d.dump())
    bound = lambda: any(b.get("state") == "waiting_authentication"
                        for b in api.get("/v1/auxiliary-displays").get("bindings", []))
    ok("Apply binds it live: Blit waits for its login",
       doing(lambda: d.act("Apply auxiliaries now"), bound), api.get("/v1/auxiliary-displays"))
    ok("Apply does not save", settings()["revision"] == rev0)
    ok("Save as Default saves it",
       doing(lambda: d.act("Save as Default"), lambda: settings()["revision"] != rev0)
       and settings()["document"].get("auxiliary_displays"), settings()["document"])
    ok("and the pane's revision is Blit's again",
       d.wait(lambda: d.val("Save as Default") == "rev %s" % settings()["revision"], 6), d.val("Save as Default"))

    # -- Export and import: the staged configuration, never the token --------
    exported = os.path.join(home, "blit.json")
    d.act("Export staged configuration")
    if d.shows("Export Blit Configuration", 5):
        d.button("Save")
    ok("Export writes the staged configuration where it was asked to",
       d.wait(lambda: os.path.exists(exported), 5), d.dump())
    doc = json.load(open(exported)) if os.path.exists(exported) else {}
    ok("an export holds no token", os.path.exists(exported) and api.token not in open(exported).read())
    ok("an export is the structured settings", isinstance(doc.get("auxiliary_displays"), list), doc)
    d.act(aux[0], prefix=True)
    ok("an edit staged", d.wait(lambda: d.val(aux[0], True) == "[ ]", 3), d.dump())
    d.act("Import configuration (stage only)")
    if d.shows("Import Blit Configuration", 5):
        d.wait(lambda: any("blit.json" in d.sc().row(y) for y in range(d.sc().rows)), 3)
        r = [y for y in range(d.sc().rows) if "blit.json" in d.sc().row(y)]
        if r:
            y = r[0]
            d.click(y, d.sc().row(y).find("blit.json"))
        d.button("Open")
    ok("Import stages what was exported: the auxiliary bound again, unsaved",
       d.wait(lambda: d.val(aux[0], True) == "[x]", 6) and d.val("Save as Default") == "rev %s" % settings()["revision"],
       d.dump())

    # -- A save over somebody else's: 409, the draft kept -------------------
    d.act(aux[0], prefix=True)
    d.wait(lambda: d.val(aux[0], True) == "[ ]", 3)
    cur = settings()
    st, _ = api.req("PUT", "/v1/settings", {"document": cur["document"]}, cur["revision"])
    ok("a save over a revision somebody else moved is refused, and said",
       st == 200 and doing(lambda: d.act("Save as Default"), lambda: (d.status() or "").startswith("HTTP 409:")),
       (st, d.dump()))
    ok("the refused save keeps the draft", d.val(aux[0], True) == "[ ]", d.dump())
    refresh(d)

    # -- Font: live, with Blit's own automatic save -------------------------
    font = lambda: api.get("/v1/fonts")["active"]
    size0 = font()["size_px"]
    ok("Font size steps up one pixel",
       doing(lambda: d.step(d.labelled("Font size ("), 1), lambda: font()["size_px"] == size0 + 1), font())
    refresh(d)
    # A drag: shown while held, written once when let go (#368).
    r, c = d.slide(d.labelled("Font size ("), 2, hold=True)
    t = time.time()
    d.t.send(screen.drag(r, c + 3), settle=0.1, collect=0.1)
    d.t.send(screen.drag(r, c + 4), settle=0.1, collect=0.1)
    held = d.wait(lambda: d.row("Font size (30 px)"), 3)
    time.sleep(0.5)
    ok("a font size dragged is shown while held, and nothing is written",
       held and not px.since(t, "PUT", "/v1/fonts") and font()["size_px"] != 30, (px.since(t), d.dump()))
    d.t.send(screen.release(r, c + 4), settle=0.1, collect=0.1)
    ok("let go, the last value is written, once",
       d.wait(lambda: font()["size_px"] == 30, 6) and len(px.since(t, "PUT", "/v1/fonts")) == 1, px.since(t))
    refresh(d)
    ok("and steps down", doing(lambda: d.step(d.labelled("Font size ("), -1), lambda: font()["size_px"] == 29), font())
    refresh(d)
    t = time.time()
    d.step(d.labelled("Font size ("), 3)
    ok("three quick steps land on the third", d.wait(lambda: font()["size_px"] == 32, 8), (font(), px.since(t)))
    refresh(d)
    ok("the slider's ends are 8",
       doing(lambda: d.slide(d.labelled("Font size ("), 0), lambda: font()["size_px"] == 8), font())
    refresh(d)
    ok("and 64 pixels", doing(lambda: d.slide(d.labelled("Font size ("), 10), lambda: font()["size_px"] == 64), font())
    refresh(d)
    t = time.time()
    d.step(d.labelled("Font size ("), 1)
    time.sleep(1)
    ok("past the end nothing is sent", not px.since(t, "PUT", "/v1/fonts") and font()["size_px"] == 64, px.since(t))
    # Hinting (Blit 0.3.47+): a choice, applied live through the font API.
    ok("a hinting row offering Blit's three, and no other",
       d.row("Hinting") and d.offered("Hinting") == ["full", "light", "none"], d.dump())
    ok("hinting light reaches Blit", doing(lambda: d.choose("Hinting", "light"), lambda: font().get("hinting") == "light"), font())
    refresh(d)
    ok("and full", doing(lambda: d.choose("Hinting", "full"), lambda: font().get("hinting") == "full"), font())

    # -- #364: Blit saving the pane's own font change is not somebody else's --
    refresh(d)
    other = "first_available" if d.val("Fallback").startswith("wait") else "wait"
    d.choose("Fallback", other)
    rev0 = settings()["revision"]
    ok("Blit saves the pane's font change, moving the revision",
       doing(lambda: d.slide(d.labelled("Font size ("), 4), lambda: settings()["revision"] != rev0, 12))
    t = time.time()
    d.wait(lambda: px.since(t + 0.5, "GET", OBS), 20)
    d.t.collect(1)
    ok("the pane takes its own font save as its own: no reload asked, the staged edit kept",
       d.status() != "Saved settings changed; reload before saving" and d.val("Fallback").startswith(other), d.dump())
    cur = settings()
    doc = cur["document"]
    doc["login"]["preferred_pane_id"] = pane0
    st, _ = api.req("PUT", "/v1/settings", {"document": doc}, cur["revision"])
    ok("somebody else's save is said",
       st == 200 and d.wait(lambda: d.status() == "Saved settings changed; reload before saving", 20), (st, d.dump()))
    refresh(d)

    # -- A save Blit cannot write: 503, the draft kept -----------------------
    other = "first_available" if d.val("Fallback").startswith("wait") else "wait"
    d.choose("Fallback", other)
    os.chmod(SETDIR, 0o555)
    try:
        ok("a save Blit cannot write says so",
           doing(lambda: d.act("Save as Default"), lambda: (d.status() or "").startswith("HTTP 503:"), 8), d.dump())
    finally:
        os.chmod(SETDIR, 0o700)
    ok("and keeps the draft", d.val("Fallback").startswith(other), d.dump())
    refresh(d)

    # -- Blit Effects: its own pane, live ------------------------------------
    # The panes of one file are one process (hibr ADR 0050), so the draft the
    # Blit pane stages lives on while the panel shows its other panes: a
    # compositor choice and a fallback staged here are still staged when it
    # is shown again, and the live effects written meanwhile save neither.
    d.choose(CMP, "gles")
    staged_fb = "first_available" if d.val("Fallback").startswith("wait") else "wait"
    d.choose("Fallback", staged_fb)
    d.wait(lambda: d.val(CMP).startswith("gles") and d.val("Fallback").startswith(staged_fb), 3)
    saved_cmp = settings()["document"]["server"]["kms_compositor"]
    saved_fb = settings()["document"]["login"].get("fallback")
    d.pane("Blit Effects")
    ok("Blit Effects: its rows from Blit's own list", d.wait(lambda: d.row("Effects"), 10), d.dump())
    fx = api.get("/v1/effects")
    eo = fx["panes"][0]["output"]
    avail = fx["available"]
    colours = [e for e in avail if e.get("parameter") in ("color", "kind")]
    want = ((len(avail) - len(colours)) * len(fx["panes"]), 1 + len(fx["panes"]))

    def layout():
        rows = d.rows()
        return (sum(1 for r, l, v in rows if "●" in v and ("─" in v or "━" in v)),
                sum(1 for r, l, v in rows if v in ("[ ]", "[x]")))
    ok("a master switch, then per pane a switch and one slider per effect Blit lists",
       d.wait(lambda: layout() == want, 6), (layout(), want, len(avail), len(colours), d.dump()))
    heads = [l for r, l, v in d.rows() if l.startswith("%s pane " % eo)]
    ok("each pane its heading, as Blit numbers them", heads[:2] == ["%s pane 1" % eo, "%s pane 2" % eo], heads)

    def fxrow(name, pane=1):
        """The screen row label of effect name's slider under pane's heading."""
        title = [e for e in avail if e["name"] == name][0].get("title") or name.capitalize()
        rs = d.rows()
        h = [i for i, (r, l, v) in enumerate(rs) if l == "%s pane %d" % (eo, pane)]
        for r, l, v in rs[h[0] + 1:] if h else []:
            if l.startswith("%s pane" % eo):
                break
            if l.startswith(title + " ("):
                return r, l
        return None, None

    def fxsel(name, pane=1):
        """Effect name's row under pane's heading selected, scrolled to: one
        click where it is not selected already, as a second works it."""
        for _ in range(3):
            r, l = fxrow(name, pane)
            if r is not None:
                if not d.selected(r, l):
                    d.click(r, d.labelcol(l, r))
                    d.wait(lambda: d.selected(r, l), 2)
                return r, l
            d.key(b"\x1b[B" * 10)
        fail("no %s row under pane %d" % (name, pane), d.dump())

    def live(pane, name, param):
        for p in api.get("/v1/effects")["panes"]:
            if p["pane_ordinal"] == pane:
                return p.get("effects", {}).get(name, {}).get(param)

    def fxstep(name, pane, n):
        fxsel(name, pane)
        for _ in range(abs(n)):
            d.key(b"\x1b[C" if n > 0 else b"\x1b[D")

    ok("corners stepped to 12 px are applied live",
       doing(lambda: fxstep("corners", 1, 12 - (live(1, "corners", "radius_px") or 0)),
             lambda: live(1, "corners", "radius_px") == 12, 6), api.get("/v1/effects"))
    ok("and its row says 12 px", d.wait(lambda: (fxrow("corners", 1)[1] or "").endswith("(12 px)"), 6), fxrow("corners", 1))
    ok("scanlines on pane 2 stepped by 5 to 35",
       doing(lambda: fxstep("scanlines", 2, (35 - (live(2, "scanlines", "intensity") or 0)) // 5),
             lambda: live(2, "scanlines", "intensity") == 35, 6), api.get("/v1/effects"))
    ok("an effect at 0 is never written", live(1, "scanlines", "intensity") is None)
    ok("the effects wrote no staged edit: Blit's saved compositor is unmoved",
       settings()["document"]["server"]["kms_compositor"] == saved_cmp, settings()["document"]["server"])
    t = time.time()
    r, l = fxsel("corners", 1)
    d.t.collect(0.5)
    sc0 = live(1, "scanlines", "intensity")
    fxsel("scanlines", 1)
    d.key(b"\x1b[D")
    time.sleep(1)
    ok("below an effect's least nothing is sent", not [x for x in px.since(t, "PUT") if x[0] > t + 0.6]
       and live(1, "scanlines", "intensity") == sc0, px.since(t))
    if colours:
        bmin = [e for e in avail if e["name"] == "brightness"]
        ok("brightness runs from -100 (Blit ADR 0207)", bmin and bmin[0].get("minimum") == -100, bmin)
        r, l = fxsel("brightness", 1)
        rr, c, n = d.slider(l)
        ok("its slider runs from -100: at 0 the knob stands in the middle, cell 6 of 11",
           "(0%)" in l and n == 11 and d.sc().row(rr)[c + 5] == "●", (l, d.sc().row(rr)[c:c + n]))
        ok("brightness stepped to -40",
           doing(lambda: fxstep("brightness", 1, (-40 - (live(1, "brightness", "level") or 0)) // 5),
                 lambda: live(1, "brightness", "level") == -40, 6), api.get("/v1/effects"))
        ph = d.labelled("Phosphor (with Chroma)") or "Phosphor (with Chroma)"
        ok("the phosphor is a choice of colours, white first",
           d.val(ph, True).startswith("white") and d.offered(ph, True) == ["white", "green", "amber"], d.val(ph, True))
        ok("amber is stored as 0xFFAF00",
           doing(lambda: d.choose(ph, "amber", True), lambda: live(1, "phosphor", "color") == 16756736), api.get("/v1/effects"))
        doing(lambda: fxstep("brightness", 1, 8), lambda: live(1, "brightness", "level") is None, 6)
        ok("brightness at 0 and white phosphor are not written",
           doing(lambda: d.choose(ph, "white", True), lambda: live(1, "phosphor", "color") is None)
           and live(1, "brightness", "level") is None, api.get("/v1/effects"))
    if any(e["name"] == "mask_type" for e in avail):
        mk = d.labelled("with CRT mask")
        ok("the mask, then its type: a choice of three (Blit ADR 0209)",
           mk and d.offered(mk) == ["aperture grille", "slot mask", "shadow mask"], mk)
        doing(lambda: fxstep("mask", 1, 8), lambda: live(1, "mask", "amount") == 40, 6)
        ok("mask 40, shadow mask, stored as 2",
           doing(lambda: d.choose(mk, "shadow mask"), lambda: live(1, "mask_type", "kind") == 2)
           and live(1, "mask", "amount") == 40, api.get("/v1/effects"))
        doing(lambda: fxstep("mask", 1, -8), lambda: live(1, "mask", "amount") is None, 6)
        ok("and both off again",
           doing(lambda: d.choose(mk, "aperture grille"), lambda: live(1, "mask_type", "kind") is None)
           and live(1, "mask", "amount") is None, api.get("/v1/effects"))
    if "has_view" in fx["panes"][0]:
        empty = sum(1 for p in fx["panes"] if p.get("has_view") is False)
        ok("a pane no session draws in says so",
           empty > 0 and sum(1 for r, l, v in d.rows() if l == "Nothing shown here") == empty, d.dump())
        ok("burn-in at 50 says its fade time",
           doing(lambda: fxstep("burn_in", 1, (50 - (live(1, "burn_in", "amount") or 0)) // 5),
                 lambda: live(1, "burn_in", "amount") == 50, 6)
           and d.wait(lambda: (fxrow("burn_in", 1)[1] or "").endswith("(50%, fades in 0.8 s)"), 6), fxrow("burn_in", 1))
        doing(lambda: fxstep("burn_in", 1, -10), lambda: live(1, "burn_in", "amount") is None, 6)
    master = lambda: api.get("/v1/effects").get("enabled")
    ok("the master switch off: nothing drawn",
       doing(lambda: d.act("Effects"), lambda: master() is False)
       and live(1, "corners", "radius_px") is None, api.get("/v1/effects"))
    ok("and on: the effects come back", doing(lambda: d.act("Effects"), lambda: master() is True)
       and d.wait(lambda: live(1, "corners", "radius_px") == 12, 4), api.get("/v1/effects"))
    pane1 = lambda: [p for p in api.get("/v1/effects")["panes"] if p["pane_ordinal"] == 1][0]
    ok("a pane switched off draws nothing, and keeps its effects in Blit's settings",
       doing(lambda: d.act("On"), lambda: pane1().get("enabled") is False)
       and live(1, "corners", "radius_px") is None
       and settings()["document"]["effects"][eo]["1"]["corners"]["radius_px"] == 12, settings()["document"].get("effects"))
    ok("and on again, they are back",
       doing(lambda: d.act("On"), lambda: pane1().get("enabled", True) is True)
       and d.wait(lambda: live(1, "corners", "radius_px") == 12, 4), api.get("/v1/effects"))
    # A slider still held shows its value; letting go applies it (#368).
    r, l = fxsel("corners", 1)
    t = time.time()
    rr, c, n = d.slider(l)
    d.t.send(screen.press(rr, c + 3), settle=0.1, collect=0.1)
    d.t.send(screen.drag(rr, c + 4), settle=0.1, collect=0.1)
    time.sleep(0.6)
    want = 4 * 64 // 10
    ok("an effect slider held shows its value and writes nothing",
       d.wait(lambda: (fxrow("corners", 1)[1] or "").endswith("(%d px)" % want), 3)
       and not px.since(t, "PUT") and live(1, "corners", "radius_px") == 12, (px.since(t), fxrow("corners", 1)))
    d.t.send(screen.release(rr, c + 4), settle=0.1, collect=0.1)
    ok("let go, it is applied", d.wait(lambda: live(1, "corners", "radius_px") == want, 6), api.get("/v1/effects"))
    ok("and the scanlines of pane 2 kept", live(2, "scanlines", "intensity") == 35)
    doing(lambda: fxstep("corners", 1, -want), lambda: live(1, "corners", "radius_px") is None, 6)
    ok("corners off again, pane 2 untouched",
       live(1, "corners", "radius_px") is None and live(2, "scanlines", "intensity") == 35, api.get("/v1/effects"))

    # -- Back to the Blit pane, by way of Blit Glyphs: the draft kept ----------
    d.pane("Blit Glyphs")
    d.wait(lambda: d.row("Connection") or d.row("Blit is not connected"), 10)
    d.pane("Blit")
    d.wait(lambda: d.row("Backend source"), 10)
    kept = []
    first = (d.val(CMP).startswith("gles") and d.val("Fallback").startswith(staged_fb)
             and settings()["document"]["server"]["kms_compositor"] == saved_cmp
             and settings()["document"]["login"].get("fallback") == saved_fb)
    kept.append((1, "live effects", first, (d.val(CMP), d.val("Fallback"))))
    # Nine more cycles of the same: stage, show Blit Effects then Blit
    # Glyphs, show Blit again, the draft still there and still unsaved.
    # Cycle 9 switches with no settle between the panes; cycle 10 does it
    # with every processor busy (nice'd loops the gate starts and ends).
    for cycle in range(2, 11):
        cmp_v = "cpu" if d.val(CMP).startswith("gles") else "gles"
        fb_v = "first_available" if d.val("Fallback").startswith("wait") else "wait"
        d.choose(CMP, cmp_v)
        d.choose("Fallback", fb_v)
        d.wait(lambda: d.val(CMP).startswith(cmp_v) and d.val("Fallback").startswith(fb_v), 3)
        doc = settings()["document"]
        load = []
        if cycle == 10:
            load = [subprocess.Popen(["nice", "-n", "19", "sh", "-c", "while :; do :; done"])
                    for _ in range(os.cpu_count() or 4)]
        try:
            if cycle == 9:
                d.pane("Blit Effects")
                d.pane("Blit Glyphs")
                d.pane("Blit")
            else:
                d.pane("Blit Effects")
                d.wait(lambda: d.row("Effects"), 15)
                d.pane("Blit Glyphs")
                d.wait(lambda: d.row("Connection") or d.row("Blit is not connected"), 15)
                d.pane("Blit")
            d.wait(lambda: d.row("Backend source") and d.row(CMP), 20)
            ok_c = (d.val(CMP).startswith(cmp_v) and d.val("Fallback").startswith(fb_v)
                    and settings()["document"] == doc)
        finally:
            for x in load:
                x.kill()
                x.wait()
        kept.append((cycle, {9: "no settle", 10: "under load"}.get(cycle, ""), ok_c, (d.val(CMP), d.val("Fallback"))))
    lost = [k for k in kept if not k[2]]
    ok("the Blit pane's staged edits survive showing Blit Effects and Blit Glyphs, ten times over "
       "(live effects, no settle, under load)", not lost,
       ["cycle %d %s: lost, shows %s" % (c, w, v) for c, w, k, v in lost])
    for c, w, k, v in lost:
        print("DRAFT_LOST cycle %d %s shows %s" % (c, w, v))
    # -- A staged save still keeps the live effects ----------------------------
    other = "first_available" if d.val("Fallback").startswith("wait") else "wait"
    d.choose("Fallback", other)
    rev0 = settings()["revision"]
    ok("a staged save after live effects moved the revision still saves, and keeps the effects",
       doing(lambda: d.act("Save as Default"), lambda: settings()["revision"] != rev0)
       and settings()["document"]["login"]["fallback"] == other
       and live(2, "scanlines", "intensity") == 35, settings()["document"])

    # -- Restart Blit: asked first, then Blit comes back --------------------
    d.act("Restart Blit…")
    ok("Restart Blit asks first", d.shows("Restart Blit now?", 5), d.dump())
    d.key(b"\r")
    ok("and says Blit is restarting", d.wait(lambda: (d.status() or "").startswith("Blit is restarting"), 8), d.dump())
    back = False
    end = time.time() + 15
    while time.time() < end and not back:
        try:
            back = api.req("GET", "/v1/version")[0] == 200
        except OSError:
            time.sleep(0.2)
    ok("Blit comes back", back)
    refresh(d)
    ok("and the pane reads it again", d.wait(lambda: (d.status() or "").startswith("Connected"), 10), d.dump())

    # -- The quiet refresh: every 15 s, never said ---------------------------
    t = time.time()
    seen = set()
    while time.time() < t + 33:
        d.t.collect(0.2)
        seen.add(d.status())
    gets = [x[0] for x in px.since(t, "GET", OBS)]
    ok("idle, Blit is read again about every 15 s and no sooner",
       1 <= len(gets) <= 3 and all(b - a >= 14 for a, b in zip(gets, gets[1:])), [g - t for g in gets])
    ok("a quiet refresh never shows Working", not any((s or "").startswith("Working") for s in seen), seen)
    # -- What the pane says when Blit refuses or cannot be reached ----------
    d.pane("Blit")
    d.wait(lambda: d.row("Backend source"), 10)
    d.act("API Token", prefix=True)
    d.ask("wrong-token", "Blit Connection")
    ok("a refused token: HTTP 401", d.wait(lambda: (d.status() or "").startswith("HTTP 401:"), 8), d.dump())
    # Each failed read waits longer: 15, 30, then 60 s, from the requests
    # Blit was sent.
    t0 = px.since(0, "GET", OBS)[-1][0]
    d.wait(lambda: len(px.since(t0 + 1, "GET", OBS)) >= 3, 120)
    g = [t0] + [x[0] for x in px.since(t0 + 1, "GET", OBS)][:3]
    gaps = [round(b - a, 1) for a, b in zip(g, g[1:])]
    ok("failed reads back off 15, 30, 60 s", len(gaps) == 3 and gaps[0] >= 14 and gaps[1] >= 29 and 59 <= gaps[2] < 75, gaps)
    d.act("API Token", prefix=True)
    d.ask(api.token, "Blit Connection")
    t = time.time()
    d.act("Server")
    d.ask("invalid-url", "Blit Connection")
    ok("an address that is not one: said", d.wait(lambda: d.status() == "Use an http(s) server URL without a path", 5),
       d.dump())
    d.act("Server")
    d.ask("http://127.0.0.1:1", "Blit Connection")
    ok("nothing listening: offline", d.wait(lambda: d.status() == "Offline or request timed out", 12), d.dump())
    ok("another server has no saved token", d.val("API Token (remembered)") == "unset", d.dump())
    d.act("Server")
    d.ask(px.url, "Blit Connection")
    ok("the token is this server's again",
       d.wait(lambda: d.val("API Token (remembered)") == "set" and (d.status() or "").startswith("Connected"), 10),
       d.dump())
    # A server that never answers: the window goes on answering.
    px.mode = "hang"
    d.act("Reload (discard draft)")
    moved, took = d.answered(4)
    ok("while a request hangs, its pane's own process answers each key at once", moved == 4 and took < 1, (moved, took, d.dump()))
    ok("and the request gives up: offline", d.wait(lambda: d.status() == "Offline or request timed out", 15), d.dump())
    px.mode = None
    d.close()
    # The pane process ends with its desktop: given up to 5 s to.
    end = time.time() + 5
    while time.time() < end and not (folders_ok(BASES[0]) and folders_ok(BASES[1])):
        time.sleep(0.2)
    ok("after showing Blit Effects and Blit Glyphs many times over and the desktop closing, no pane "
       "folder is left: one more for none of their processes",
       folders_ok(BASES[0]) and folders_ok(BASES[1]), (pidfolders(BASES[0]), pidfolders(BASES[1])))

    # -- The token in a new process: restored, and private ------------------
    d = desk()
    ok("a new desktop restores the Server and the token, and connects",
       d.wait(lambda: d.val("Server") == px.url and d.val("API Token (remembered)") == "set"
              and (d.status() or "").startswith("Connected"), 12), d.dump())
    # A search reaching a pane not drawn this session has its process build
    # that pane's rows to read them (hibr wm/rtkinds.hibr's dt_rvrowsask):
    # Blit Glyphs, with the token saved, must start no read for it.
    t = time.time()
    d.key(b"/")
    d.t.send(b"zzzz", settle=0.2, collect=0.2)
    d.t.collect(3)
    ok("a search builds the hidden Blit Glyphs pane's rows with no request",
       d.shows("Nothing found", 2) and not [x for x in px.since(t) if x[2].startswith(("/v1/version", "/v1/fonts"))],
       px.since(t))
    d.key(b"\x1b")  # the search closed
    d.close()
    os.chmod(conn, 0o644)
    d = desk()
    ok("a token file others can read is refused",
       d.wait(lambda: d.val("API Token (remembered)") == "unset", 8) and not (d.status() or "").startswith("Connected"),
       d.dump())
    d.close()
    os.chmod(conn, 0o600)
    ok("the token never reached the desktop's settings", api.token not in open(dtconf).read())
    ok("three more desktops later, still no pane folder left over", folders_ok(BASES[0]) and folders_ok(BASES[1]),
       (pidfolders(BASES[0]), pidfolders(BASES[1])))
finally:
    try:
        d.close()
    except Exception:
        pass
    try:
        stand_in.kill()
    except Exception:
        pass
    alive.kill()
    alive.wait()
    px.stop()

print("BLIT_PANEL_HOSTED_CHECKS %d" % len(DONE))
print("BLIT_PANEL_HOSTED_RETRIES %d" % len(RETRIES))
screen.report()
