#!/usr/bin/env python3
"""Blit Glyphs (control-panel/blitglyphs.hibr) hosted as Hibr hosts it: read
by a real desktop with the Blit pane it needs (`# needs: control-panel/blit`,
so the two run in one process, hibr ADR 0050), and worked through the
Control Panel window with keys and clicks. What its rows show is compared
with what this gate reads from Blit itself, so the pane is never checked
against its own reading. Run by tests/blit_glyphs_gate.rb, which gives:

    BLIT_GATE_URL, BLIT_GATE_TOKEN   a blit-server with glyph sets, and its token
    BLIT_GATE_OLD_URL                Blit 0.3.133, which has none (same token)
"""
import json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blit_hosted as H
from blit_hosted import screen

api = H.Blit(os.environ["BLIT_GATE_URL"], os.environ["BLIT_GATE_TOKEN"])
old = H.Blit(os.environ["BLIT_GATE_OLD_URL"], os.environ["BLIT_GATE_TOKEN"])
B = os.path.join(H.BUNDLES, "control-panel")
FILES = [os.path.join(B, "blit.hibr"), os.path.join(B, "blitglyphs.hibr")]
px = H.Proxy(api.url)
# Every file the gate makes is under a scratch name of screen.py's, which
# its exit -- a pass, a failure or SIGTERM -- sweeps away.
work = H.scratch("blitglyphs")
os.makedirs(work)
cfg = os.path.join(work, "config")
home = os.path.join(work, "home")
os.makedirs(home)
DONE = []
TALL = 150


def ok(name, cond, show=None):
    screen.check(name, bool(cond), show)
    if cond:
        DONE.append(name)
    return cond


def glyph(cp):
    return chr(int(cp, 16))


def status():
    """The pane's status: the row under its Server."""
    rs = d.rows()
    for i, (r, l, v) in enumerate(rs):
        if l == "Server" and i + 1 < len(rs):
            return rs[i + 1][1]
    return None


def pane(title):
    d.pane(title)
    d.wait(lambda: d.row("Connection") or d.row("Blit is not connected") or d.row("Blit"), 10)


def gsrows():
    """The pane's rows below its Connection rows, whole: (label, value)."""
    return [(l, v) for r, l, v in d.rows()]


def names():
    out = []
    rs = d.rows()
    h = [i for i, (r, l, v) in enumerate(rs) if l.startswith("Names in ")]
    for r, l, v in rs[h[0] + 1:] if h else []:
        if l.startswith("Page ") or not v.startswith(("U+",)) and " U+" not in v:
            continue
        out.append((l, v))
    return out


def blitpane_ask(row, value):
    pane("Blit")
    d.act(row, prefix=True)
    d.ask(value, "Blit Connection")
    d.t.collect(1)


try:
    sets = api.get("/v1/fonts/sets")["sets"]
    fonts = api.get("/v1/fonts")
    version = api.get("/v1/version")["server_version"]
    blit1 = api.get("/v1/fonts/sets/blit?limit=128")
    blit2 = api.get("/v1/fonts/sets/blit?limit=128&after=%s" % blit1["names"][-1]["name"])
    dev1 = api.get("/v1/fonts/sets/nerd-dev?limit=128")
    ok("Blit serves blit in pages of 128", blit1["more"] is True and len(blit1["names"]) == 128
       and len(blit2["names"]) == 128)
    ok("the older Blit is 0.3.133", old.get("/v1/version")["server_version"] == "0.3.133")

    d = H.Desk(FILES, "blit_glyphs", env={"BCP_URL": px.url}, config=cfg, home=home, tall=TALL)
    side = [s for r, s in d.listside()]
    hw = [i for i, s in enumerate(side) if s.strip() == "Hardware"]
    gl = [i for i, s in enumerate(side) if s.strip().endswith("Blit Glyphs")]
    ok("Blit Glyphs is listed under Hardware, beside the Blit pane it needs",
       hw and gl and gl[0] > hw[0] and any(s.strip().endswith("Blit") for s in side), side)
    ok("its icon is Blit's logo glyph, drawn as its text where no Blit catalogue maps it (@blit:▦)",
       gl and side[gl[0]].strip().startswith("▦"), side[gl[0]] if gl else side)

    # No connection saved: the setup row, and no request at all.
    t = time.time()
    ok("no connection: the heading and the row saying where to set it up, nothing else",
       d.wait(lambda: gsrows() == [("Blit is not connected", ""),
                                   ("Set up the server and API token in the Blit pane", "")], 6), d.dump())
    d.key(b"/")
    d.t.send(b"Glyph", settle=0.2, collect=0.2)
    d.t.collect(1.5)
    d.key(b"\x1b")  # the search closed
    ok("and no request without a connection, drawn or searched", not px.since(t), px.since(t))

    # The token saved by the Blit pane: read on the next draw.
    blitpane_ask("API Token", api.token)
    pane("Blit Glyphs")
    ok("the token the Blit pane saved is read, in the background",
       d.wait(lambda: status() == "Connected: Blit %s" % version, 10), d.dump())
    val = lambda label: d.val(label)
    ok("summary: Blit version", val("Blit") == version, val("Blit"))
    ok("summary: text fonts", val("Text fonts") == str(len(fonts["profiles"])), val("Text fonts"))
    ok("summary: faces", val("Faces") == str(len(fonts["registry"])), val("Faces"))
    ok("summary: glyph sets", val("Glyph sets") == str(len(sets)), val("Glyph sets"))
    rows = gsrows()
    active = [p for p in fonts["profiles"] if p["id"] == fonts["active"]["id"]][0]
    ok("the text font in use", ("%s (%s)" % (active["title"], active["id"]), "%s px" % fonts["active"]["size_px"]) in rows,
       rows)
    for p in fonts["profiles"]:
        ok("text font %s" % p["id"], any(l.startswith("%s (%s" % (p["title"], p["id"])) and v.startswith(p["source"])
                                         for l, v in rows), rows)
    for f in fonts["registry"]:
        want = "%s (%s)" % (f["family"], f["id"]) if f.get("family") else f["id"]
        ok("face %s by its role" % f["id"], (want, f["role"]) in rows, rows)
    setrows = [(l, v) for l, v in rows if any(l.startswith("%s (%s, %s, " % (s["id"], s["owner"], s["scope"])) for s in sets)]
    ok("a row per set, in Blit's order, with its owner and scope",
       [l.split(" ")[0] for l, v in setrows] == [s["id"] for s in sets], setrows)
    ok("each set's count", [v for l, v in setrows] == [("1 name" if s["count"] == 1 else "%d names" % s["count"]) for s in sets],
       setrows)
    ok("the Browse list, nothing browsed", d.val("Browse") == "none" or (d.val("Browse") or "").startswith("none"), d.val("Browse"))
    ok("installing: the row that explains it", any(l.startswith("Installing and removing sets come later") for l, v in rows))

    # A set chosen from the Browse list: its pages, as Blit pages them.
    def page_ok(tag, page):
        got = names()
        want = page["names"]
        ok("%s: the names Blit pages, in order" % tag, [l.split(" ")[0] for l, v in got] == [n["name"] for n in want],
           ([l for l, v in got][:5], len(got)))
        bad = []
        for (l, v), n in zip(got, want):
            w = "%s %s" % ("".join(glyph(c) for c in n["codepoints"]), " ".join("U+%s" % c.upper() for c in n["codepoints"]))
            if v != w:
                bad.append((n["name"], v, w))
            if n.get("alias_of") and l != "%s (alias of %s)" % (n["name"], n["alias_of"]):
                bad.append((n["name"], l))
        ok("%s: each name its glyph and codepoints, an alias marked" % tag, not bad, bad[:5])

    t = time.time()
    d.choose("Browse", "blit")
    d.wait(lambda: len(names()) == 128, 10)
    page_ok("blit page 1", blit1)
    ok("page numbers: 1-128", (d.val("Page 1", True) or "").startswith("1-128") or
       any(l.startswith("Page") and v.startswith("1-128") for l, v in gsrows()), [x for x in gsrows() if x[0].startswith("Page")])
    ok("a next page and no previous", d.row("Next page") and not d.row("Previous page"))
    d.act("Next page")
    d.wait(lambda: names()[:1] == [(blit2["names"][0]["name"], names()[0][1])] if names() else False, 10)
    page_ok("blit page 2", blit2)
    ok("page numbers: 129-256", any(l.startswith("Page") and v.startswith("129-256") for l, v in gsrows()),
       [x for x in gsrows() if x[0].startswith("Page")])
    ok("and a previous page", d.row("Previous page"))
    d.act("Previous page")
    d.wait(lambda: names() and names()[0][0].split(" ")[0] == blit1["names"][0]["name"], 10)
    page_ok("blit page 1 again", blit1)
    ok("the Browse list follows the set", (d.val("Browse") or "").startswith("blit"), d.val("Browse"))
    slow = [int(m.group(1)) for m in re.finditer(r"slow: pane:blit_glyphs took (\d+) ms", d.log())]
    ok("a page of 128 names drawn within 100 ms a frame", not slow or max(slow) < 100, slow)
    # A set chosen from its own row.
    d.act([l for l, v in setrows if l.startswith("nerd-dev ")][0])
    d.wait(lambda: names() and names()[0][0].split(" ")[0] == dev1["names"][0]["name"], 10)
    page_ok("nerd-dev page 1", dev1)
    ok("the Browse list follows it", (d.val("Browse") or "").startswith("nerd-dev"), d.val("Browse"))
    ok("an alias is marked", any(l == "aws (alias of amazonwebservices)" for l, v in names()))

    # Names looked up.
    def look(q):
        d.act("Set and name")
        typed = d.typed(q, "Set and name:")
        d.wait(lambda: (d.val("Set and name") or "").startswith(q.split()[0]) and
               not any(v == "looking up" for l, v in gsrows()), 8)
        d.t.collect(0.3)
        return typed

    def found(label):
        rs = gsrows()
        i = [k for k, (l, v) in enumerate(rs) if l == "Set and name"]
        return rs[i[0] + 1] if i and i[0] + 1 < len(rs) else None

    typed = look("blit/bluetooth")
    ok("the lookup asks for a set and name", "Set and name:" in typed, typed)
    ok("blit/bluetooth is U+101006", found("blit/bluetooth") == ("blit/bluetooth", "%s U+101006" % glyph("101006")),
       found(""))
    look("nerd-fa/bluetooth")
    ok("nerd-fa/bluetooth is U+F293", found("") == ("nerd-fa/bluetooth", "%s U+F293" % glyph("f293")), found(""))
    look("blit/no-such-name")
    ok("an unknown name says so", found("") == ("blit/no-such-name", "unknown name"), found(""))
    look("blit/wifi-1")
    ok("a deprecated name and its replacement", found("")[0] == "blit/wifi-1 (deprecated, use cellular-1)", found(""))
    look("aws")
    ok("a bare name, in the set browsed", found("")[0] == "nerd-dev/aws (alias of amazonwebservices)", found(""))
    t = time.time()
    look("Blit/Bluetooth")
    ok("an address Blit would refuse is not sent", found("")[1] == "not a set and name"
       and not [x for x in px.since(t) if "Bluetooth" in x[2]], (found(""), px.since(t)))

    # Failures, as the Blit pane's connection changes.
    blitpane_ask("API Token", "wrong-token")
    pane("Blit Glyphs")
    ok("the Blit pane's token changed: Blit Glyphs reads again by itself, and is refused, HTTP 401", d.wait(lambda: "HTTP 401" in (status() or ""), 10), d.dump())
    blitpane_ask("API Token", api.token)
    d.act("Server")
    d.ask("http://127.0.0.1:1", "Blit Connection")
    pane("Blit Glyphs")
    ok("the Blit pane pointed at a server with no saved token: Blit Glyphs drops the old server's sets by itself, the setup row, and why",
       d.wait(lambda: d.row("Set up the server and API token in the Blit pane")
              and d.row("The Blit pane's server has no saved token")
              and not any(v.endswith((" names", " name")) for l, v in gsrows()), 8), d.dump())
    blitpane_ask("API Token", api.token)
    pane("Blit Glyphs")
    ok("its token saved for that server: Blit Glyphs reads it by itself, offline", d.wait(lambda: status() == "Offline or request timed out", 12), d.dump())
    blitpane_ask("Server", px.url)
    blitpane_ask("API Token", api.token)
    pane("Blit Glyphs")
    d.wait(lambda: (status() or "").startswith("Connected"), 10)
    # A server that never answers: drawing goes on while it waits.
    px.mode = "hang"
    d.act("Read again")
    moved, took = d.answered(4)
    ok("while a read hangs, its pane's own process answers each key at once", moved == 4 and took < 1, (moved, took, d.dump()))
    ok("and the read gives up: offline", d.wait(lambda: status() == "Offline or request timed out", 15), d.dump())
    px.mode = None
    d.close()

    # Blit 0.3.133: its fonts, and the row that says what glyph sets need.
    ocfg = os.path.join(work, "oldconfig")
    cdir = os.path.join(ocfg, "hibr/blit")
    os.makedirs(cdir, mode=0o700)
    os.chmod(os.path.dirname(cdir), 0o700)
    os.chmod(cdir, 0o700)
    cf = os.path.join(cdir, "connection.json")
    opx = H.Proxy(old.url)
    open(cf, "w").write(json.dumps({"url": opx.url, "token": old.token}))
    os.chmod(cf, 0o600)
    ofonts = old.get("/v1/fonts")
    d = H.Desk(FILES, "blit_glyphs", env={"BCP_URL": opx.url}, config=ocfg, home=home, tall=TALL)
    ok("older Blit: said", d.wait(lambda: status() == "Connected: Blit 0.3.133, without glyph sets", 10), d.dump())
    ok("older Blit: the row saying what glyph sets need",
       d.val("Glyph sets need Blit 0.3.134 or newer", True) is not None
       and any(l == "Glyph sets need Blit 0.3.134 or newer (this is 0.3.133)" for l, v in gsrows()), gsrows())
    ok("older Blit: no set, browse or lookup rows",
       not d.row("Browse") and not d.row("Set and name") and not d.row("Look up a name")
       and not any(" names" in v for l, v in gsrows()), gsrows())
    ok("older Blit: its faces", sum(1 for f in ofonts["registry"]
                                    if ("%s (%s)" % (f["family"], f["id"]) if f.get("family") else f["id"], f["role"]) in gsrows())
       == len(ofonts["registry"]), gsrows())
    # A search reaching a pane not drawn this session has its process build
    # that pane's rows to read them (hibr wm/rtkinds.hibr's dt_rvrowsask):
    # the Blit pane, its token saved, must start no read for it.
    t = time.time()
    d.key(b"/")
    d.t.send(b"zzzz", settle=0.2, collect=0.2)
    d.t.collect(3)
    ok("a search builds the hidden Blit pane's rows with no request",
       d.shows("Nothing found", 2) and not opx.since(t), opx.since(t))
    d.key(b"\x1b")  # the search closed
    d.close()
    opx.stop()
finally:
    try:
        d.close()
    except Exception:
        pass
    px.stop()

print("BLIT_GLYPHS_HOSTED_CHECKS %d version=%s sets=%d" % (len(DONE), version, len(sets)))
screen.report()
