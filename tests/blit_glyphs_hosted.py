#!/usr/bin/env python3
"""Blit Glyphs (control-panel/blitglyphs.hibr) hosted as Hibr hosts it: read
by a real desktop with the Blit pane it needs (`# needs: control-panel/blit`,
so the two run in one process, hibr ADR 0050), and worked through the
Control Panel window with keys and clicks. What its rows show is compared
with what this gate reads from Blit itself, so the pane is never checked
against its own reading. Run by tests/blit_glyphs_gate.rb, which gives:

    BLIT_GATE_URL, BLIT_GATE_TOKEN   a blit-server with glyph sets, and its token
    BLIT_GATE_OLD_URL                Blit 0.3.133, which has none (same token)
    BLIT_GATE_SIGNED, BLIT_GATE_OWN  sets installed in the new Blit's glyph store:
    BLIT_GATE_REFUSED                signed, the administrator's own, and one
                                     whose key was removed (refused); the signed
    BLIT_GATE_USER_UID               set is installed for this uid too (Blit 0.3.140)
    BLIT_GATE_LICENCE                the licence file the signed and the refused carry
    BLIT_GATE_LONG_LICENCE           the administrator's own set's: long enough to
                                     page, a line longer than a row, a tab and
                                     a control character
    BLIT_GLYPHS_SCREEN               optional: where to write the window as drawn
                                     with a set's licence shown (for a person to
                                     look at; not a check)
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
TALL = 240
SIGNED = os.environ["BLIT_GATE_SIGNED"]
UID = int(os.environ["BLIT_GATE_USER_UID"])
OWN = os.environ["BLIT_GATE_OWN"]
REFUSED = os.environ["BLIT_GATE_REFUSED"]
LICENCE = open(os.environ["BLIT_GATE_LICENCE"], encoding="utf-8").read()
LONG = open(os.environ["BLIT_GATE_LONG_LICENCE"], encoding="utf-8").read()
DETAIL = ("Scope", "Origin", "State", "Reason", "Release", "Licence", "Size")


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


def detail(prefix, nth=0):
    """The rows under an installed set's own row (the nth whose label
    starts with prefix): {Scope: (what follows the label, value), ...}, or
    None."""
    rs = gsrows()
    at = [i for i, (l, v) in enumerate(rs) if l.startswith(prefix)]
    if len(at) <= nth:
        return None
    out = {}
    for l, v in rs[at[nth] + 1:]:
        w = l.split(" ", 1)
        if w[0] not in DETAIL or w[0] in out:
            break
        out[w[0]] = (w[1] if len(w) > 1 else "", v)
    return out


def size(n):
    if n < 1024:
        return "%d bytes" % n
    if n < 1048576:
        t = n * 10 // 1024
        return "%d.%d KB" % (t // 10, t % 10)
    t = n * 10 // 1048576
    return "%d.%d MB" % (t // 10, t % 10)


def origin(inst):
    """What the pane says of an installed set's origin, from what Blit says."""
    if inst["origin"] == "own":
        return "unverified, the administrator's"
    if inst["origin"] == "catalogue":
        return "catalogue, signed and verified" if inst["verified"] is True else "catalogue, not verified"
    return inst["origin"]


def cut(text):
    """A licence's lines as a row holds them: control characters as spaces
    (a tab as four), a line over 100 characters packed a word at a time and
    a word over 100 cut; the empty lines at its end dropped. What the
    window must show, worked out here from the text Blit was given."""
    out = []
    for l in text.split("\n"):
        l = l.rstrip("\r").replace("\t", "    ")
        l = "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in l)
        if len(l) <= 100:
            out.append(l)
            continue
        row = ""
        for w in l.split():
            while len(w) > 100:
                if row:
                    out.append(row)
                row = ""
                out.append(w[:100])
                w = w[100:]
            if not row:
                row = w
            elif len(row) + 1 + len(w) <= 100:
                row += " " + w
            else:
                out.append(row)
                row = w
        out.append(row)
    while out and not out[-1]:
        out.pop()
    return out


def words(text):
    return " ".join(text.split())


def licence_shown():
    """The licence's lines the pane shows, whole: from the row after Lines
    to the next action or heading."""
    rs = gsrows()
    at = [i for i, (l, v) in enumerate(rs) if l == "Lines"]
    if not at:
        return None
    out = []
    for l, v in rs[at[0] + 1:]:
        if l in ("Next lines", "Previous lines") or l.startswith("Names in "):
            break
        out.append(("%s  %s" % (l, v)) if v else l)
    return "\n".join(out)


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

    # Where each set came from, and the installed sets (Blit ADR 0245 phase 2a).
    glyphs = api.get("/v1/fonts/glyphs")
    byid = {s["id"]: s for s in sets}
    gbyid = {s["id"]: s for s in glyphs["sets"]}
    ok("the test Blit has the three installed sets: two loaded, one refused",
       byid.get(SIGNED, {}).get("source") == "installed" and byid.get(OWN, {}).get("source") == "installed"
       and REFUSED not in byid and gbyid.get(REFUSED, {}).get("install", {}).get("state") == "refused",
       (sorted(byid), glyphs["sets"]))
    ok("each set row says where it came from: shipped or installed, as Blit says",
       [l.rsplit(", ", 1)[-1] for l, v in setrows] == ["%s)" % s.get("source", "shipped") for s in sets], setrows)
    ok("summary: the installed sets in every scope, the refused counted",
       val("Installed sets") == "%d (1 refused)" % len(glyphs["sets"]) and len(glyphs["sets"]) == 4,
       val("Installed sets"))
    si = byid[SIGNED]["install"]
    got = detail(SIGNED + " (")
    ok("a signed set: for everyone, from the catalogue, signed and verified, loaded",
       got and got.get("Scope") == ("", "for everyone") and got.get("Origin") == ("", origin(si))
       and origin(si) == "catalogue, signed and verified"
       and got.get("State") == ("", "loaded") and si["verified"] is True and si["origin"] == "catalogue", (got, si))
    ok("a signed set: its release, its licence (SPDX), its glyphs and size, as Blit says",
       got and got.get("Release") == (si["release"], "") and got.get("Licence") == ("", si["licence"])
       and got.get("Size") == ("", "%d glyphs, %s" % (si["glyphs"], size(si["bytes"]))) and "Reason" not in got, (got, si))
    oi = byid[OWN]["install"]
    got = detail(OWN + " (")
    ok("the administrator's own set: unverified, the administrator's, loaded, for everyone",
       got and got.get("Origin") == ("", origin(oi)) and origin(oi) == "unverified, the administrator's"
       and got.get("State") == ("", "loaded")
       and got.get("Scope") == ("", "for everyone") and oi["verified"] is False and oi["origin"] == "own"
       and got.get("Release") == (oi["release"], ""), (got, oi))
    ri = gbyid[REFUSED]["install"]
    got = detail(REFUSED + " (")
    rrow = [(l, v) for l, v in gsrows() if l.startswith(REFUSED + " ")]
    ok("a refused set is listed, from the glyph store, said refused",
       rrow == [("%s (installed)" % REFUSED, "refused")], rrow)
    ok("a refused set: refused, with Blit's reason (its key removed: the signature)",
       got and got.get("State") == ("", "refused") and got.get("Reason") == (ri["reason"], "")
       and "glyph_signature_invalid" in ri["reason"] and got.get("Scope") == ("", "for everyone"), (got, ri))
    ok("a refused set: its origin, as Blit says it", got and got.get("Origin") == ("", origin(ri)), (got, ri))
    ui = [s["install"] for s in glyphs["sets"] if s["id"] == SIGNED and s["install"].get("scope") == "user"]
    ok("the test Blit has the signed set for uid %d too, not in its system view" % UID,
       len(ui) == 1 and ui[0].get("uid") == UID and ui[0]["state"] == "loaded"
       and [s["id"] for s in sets].count(SIGNED) == 1, (ui, [s["id"] for s in sets]))
    both = [(l, v) for l, v in gsrows() if l.startswith(SIGNED + " ")]
    ok("a user's set with a system set's id: two rows, the user's listed from the glyph store",
       len(both) == 2 and both[0][1] == "%d names" % byid[SIGNED]["count"]
       and both[1] == ("%s (installed)" % SIGNED, "loaded"), both)
    got = detail(SIGNED + " (", 1)
    ok("the user's: for user %d, signed and verified, loaded, its release, licence and size, as Blit says" % UID,
       got and ui and got.get("Scope") == ("", "for user %d" % UID) and got.get("Origin") == ("", origin(ui[0]))
       and got.get("State") == ("", "loaded") and got.get("Release") == (ui[0]["release"], "")
       and got.get("Licence") == ("", ui[0]["licence"])
       and got.get("Size") == ("", "%d glyphs, %s" % (ui[0]["glyphs"], size(ui[0]["bytes"]))), (got, ui))
    ok("and the system's still for everyone", (detail(SIGNED + " (") or {}).get("Scope") == ("", "for everyone"),
       detail(SIGNED + " ("))
    offered = d.offered("Browse")
    ok("the Browse list offers the installed sets that load, not the refused one, the shared id once",
       offered.count(SIGNED) == 1 and OWN in offered and REFUSED not in offered, offered)
    offered = d.offered("Licence of")
    ok("the licence list offers each installed set by where Blit serves it, the two copies apart",
       all(k in offered for k in ("system/%s" % SIGNED, "users/%d/%s" % (UID, SIGNED), "system/%s" % OWN,
                                  "system/%s" % REFUSED)), offered)
    lg = glyphs["ledger"]
    ok("ledger: the machine's block", val("Block") == "U+%s-U+%s" % (lg["first"].upper(), lg["last"].upper()), val("Block"))
    ok("ledger: codepoints used, as Blit counts them", val("Codepoints used") == "%d of %d" % (lg["allocated"], lg["size"]),
       (val("Codepoints used"), lg))
    ok("ledger: codepoints left", val("Codepoints left") == str(lg["free"]), (val("Codepoints left"), lg))
    ok("ledger: the system scope's quota used",
       val("Quota for everyone, used") == "%d of %d" % (lg["system"]["allocated"], lg["system"]["quota"]),
       (val("Quota for everyone, used"), lg))
    ok("ledger: the system scope's quota left",
       val("Quota for everyone, left") == str(lg["system"]["quota"] - lg["system"]["allocated"]),
       (val("Quota for everyone, left"), lg))
    ok("ledger: the users' share used and left, each user's quota",
       val("Users' share, used") == "%d of %d" % (lg["users"]["allocated"], lg["users"]["share"])
       and val("Users' share, left") == str(lg["users"]["share"] - lg["users"]["allocated"])
       and val("Quota for each user") == str(lg["users"]["quota"]) and lg["users"]["allocated"] > 0,
       (val("Users' share, used"), val("Users' share, left"), val("Quota for each user"), lg))
    ok("ledger: the store, ready", val("Glyph store") == "ready" and glyphs["store"]["ready"] is True, val("Glyph store"))
    # One read: the four GETs of one job, and no licence until one is asked for.
    t = time.time()
    d.act("Read again")
    d.wait(lambda: any(x[2] == "/v1/fonts/glyphs" for x in px.since(t)), 10)
    d.t.collect(1.5)
    got = [x[2] for x in px.since(t)]
    four = ["/v1/version", "/v1/fonts", "/v1/fonts/sets", "/v1/fonts/glyphs"]
    ok("a read is one job: version, fonts, sets and the glyph store, as often each, nothing else",
       got and sorted(set(got)) == sorted(four) and len({got.count(p) for p in four}) == 1, got)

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

    # A set's licence text, read when asked for, once.
    lines = LICENCE.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    t = time.time()
    first = [l for l, v in setrows if l.split(" ")[0] in (SIGNED, OWN)][0].split(" ")[0]
    d.act("Licence")
    ok("a set's Licence row shows its licence: the list follows it",
       d.wait(lambda: (d.val("Licence of") or "").startswith("system/%s" % first), 8), d.val("Licence of"))
    ok("its licence text, read from Blit, shown whole",
       d.wait(lambda: words(licence_shown() or "") == words("\n".join(lines)), 10),
       (licence_shown(), d.val("Lines")))
    if os.environ.get("BLIT_GLYPHS_SCREEN"):
        # The window as drawn, for a person to look at (not a check).
        open(os.environ["BLIT_GLYPHS_SCREEN"], "w").write(d.text())
    ok("its lines counted", d.val("Lines") == "1-%d of %d" % (len(lines), len(lines)), d.val("Lines"))
    lic = [x for x in px.since(t) if x[2].endswith("/licence")]
    ok("one request for it, the set's own", [x[2] for x in lic] == ["/v1/fonts/glyphs/system/%s/licence" % first], lic)
    t = time.time()
    d.choose("Licence of", "system/%s" % REFUSED)
    ok("a refused set's licence too, from the list",
       d.wait(lambda: (d.val("Licence of") or "").startswith("system/%s" % REFUSED)
              and words(licence_shown() or "") == words("\n".join(lines)), 10), (d.val("Licence of"), licence_shown()))
    ok("one request for it", [x[2] for x in px.since(t) if x[2].endswith("/licence")]
       == ["/v1/fonts/glyphs/system/%s/licence" % REFUSED], px.since(t))
    # A long licence (the administrator's own set's): a page of 64 lines at
    # a time, its long line packed, its tab and control character spaces;
    # the pages turned with no request.
    # The names browsed are let go first, so the pane's rows fit its
    # window: rows past it draw the window's scroll bar into each row,
    # which screen.Panel.rows() reads as part of a row's value.
    d.choose("Browse", "none")
    d.wait(lambda: not any(l.startswith("Names in ") for l, v in gsrows()), 5)
    want = cut(LONG)
    t = time.time()
    d.choose("Licence of", "system/%s" % OWN)
    ok("a long licence: its first 64 lines",
       d.wait(lambda: d.val("Lines") == "1-64 of %d" % len(want)
              and words(licence_shown() or "") == words("\n".join(want[:64])), 10),
       (d.val("Lines"), len(want), (licence_shown() or "")[:400]))
    ok("a line longer than a row is broken a word at a time, at most 100 a row",
       len(want) > 128 and any(len(l) > 100 for l in LONG.split("\n"))
       and max(len(l) for l in want) <= 100, len(want))
    d.act("Next lines")
    ok("the next 64", d.wait(lambda: d.val("Lines") == "65-128 of %d" % len(want)
                              and words(licence_shown() or "") == words("\n".join(want[64:128])), 8),
       (d.val("Lines"), (licence_shown() or "")[:400]))
    d.act("Next lines")
    ok("the last, with no next", d.wait(lambda: d.val("Lines") == "129-%d of %d" % (len(want), len(want))
                                         and words(licence_shown() or "") == words("\n".join(want[128:]))
                                         and not d.row("Next lines"), 8), (d.val("Lines"), licence_shown()))
    d.act("Previous lines")
    ok("and back", d.wait(lambda: d.val("Lines") == "65-128 of %d" % len(want), 8), d.val("Lines"))
    ok("one request for the long licence, none for its pages",
       [x[2] for x in px.since(t) if x[2].endswith("/licence")] == ["/v1/fonts/glyphs/system/%s/licence" % OWN],
       px.since(t))

    # The user's copy of the signed set (the same id as the system's), read
    # in the system view: listed from the glyph store, for that user, keyed
    # by scope, and its licence read from the user's path.
    t = time.time()
    d.choose("Licence of", "users/%d/%s" % (UID, SIGNED))
    ok("a user's set's licence, read where Blit serves it, shown whole",
       d.wait(lambda: (d.val("Licence of") or "").startswith("users/%d/%s" % (UID, SIGNED))
              and words(licence_shown() or "") == words("\n".join(lines)), 10), (d.val("Licence of"), licence_shown()))
    ok("one request for it, the user's path",
       [x[2] for x in px.since(t) if x[2].endswith("/licence")] == ["/v1/fonts/glyphs/users/%d/%s/licence" % (UID, SIGNED)],
       px.since(t))
    d.choose("Licence of", "system/%s" % SIGNED)
    d.wait(lambda: d.row("Lines") and d.val("Lines") != "Reading", 8)
    d.choose("Licence of", "none")
    ok("none chosen: no licence shown", d.wait(lambda: not d.row("Lines"), 5), gsrows())
    slow = [int(m.group(1)) for m in re.finditer(r"slow: pane:blit_glyphs took (\d+) ms", d.log())]
    ok("with the installed sets and the ledger, each frame drawn within 100 ms", not slow or max(slow) < 100, slow)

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
