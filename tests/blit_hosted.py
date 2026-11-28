"""The Blit panes hosted as Hibr hosts every pane (hibr ADR 0050): a real
desktop on a pty (Hibr's own tests/screen.py, never a copy of it), the pane
files registered by being read (dt_regload), each running in its own
process, and driven through the Control Panel window with keys and clicks as
a person drives it. What a check reads is what the window shows and what
Blit itself records, through its API.

Which Hibr: HIBR_BIN, HIBR_MODPATH and HIBR_DESKTOP (a tree's build/hibr,
build/mods and programs/desktop), or the installed one. screen.py is found
in HIBR_TREE/tests, else beside HIBR_DESKTOP (TREE/programs/desktop ->
TREE/tests).
"""
import json, os, re, sys, time, urllib.request, urllib.error

DESKTOP = os.environ.get("HIBR_DESKTOP", "/usr/share/hibr/desktop")
# The panes are registered the one way Hibr 0.99.560 has (ADR 0050): read,
# with dt_regload. A desktop without it hosts no pane this way.
if not any("fn dt_regload(" in open(os.path.join(DESKTOP, "wm", f), errors="replace").read()
           for f in os.listdir(os.path.join(DESKTOP, "wm")) if f.endswith(".hibr")):
    sys.exit("blit_hosted: the desktop at %s has no dt_regload: the panes need Hibr 0.99.560 or "
             "later, which reads them and runs them in a process of their own" % DESKTOP)
_tree = os.environ.get("HIBR_TREE") or os.path.dirname(os.path.dirname(os.path.abspath(DESKTOP)))
TESTS = os.path.join(_tree, "tests")
if not os.path.exists(os.path.join(TESTS, "screen.py")):
    sys.exit("blit_hosted: no Hibr tests/screen.py at %s (set HIBR_TREE to a Hibr tree; "
             "an installed Hibr ships no test harness)" % TESTS)
os.environ["HIBR"] = os.environ.get("HIBR_BIN", "/usr/bin/hibr")
if os.environ.get("HIBR_MODPATH"):
    os.environ["HIBR_TESTMODS"] = os.environ["HIBR_MODPATH"]
sys.path.insert(0, TESTS)
import screen  # noqa: E402
if not hasattr(screen, "Panel"):
    sys.exit("blit_hosted: %s/screen.py has no Panel: the gates need Hibr's tree at 77e37c20 or later" % TESTS)
from screen import Term, load, tree, scratch  # noqa: E402,F401

BUNDLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bundles")
PANEL = os.path.join(DESKTOP, "system/panel.hibr")
WM = os.path.join(DESKTOP, "desktop.hibr")
COLS = 230
# Where the session puts the Control Panel: row 2, column 1, 68 rows (more
# with tall) by 210.
PR, PC, PW = 2, 1, 210
SLOW = 4 if os.environ.get("ASAN_OPTIONS") else 1


def fail(what, show=None):
    sys.stdout.flush()
    if show is not None:
        sys.stderr.write("%s\n" % (show,))
    sys.stderr.write("FAIL: %s\n" % what)
    sys.exit(1)


def check(ok, what, show=None):
    if not ok:
        fail(what, show)


class Blit:
    """Blit's own API, read by the gate: never the pane's reading."""

    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token

    def req(self, method, path, body=None, revision=None, token=None):
        h = {"Authorization": "Bearer %s" % (token or self.token)}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if revision is not None:
            h["If-Match"] = '"%s"' % revision
        r = urllib.request.Request(self.url + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as f:
                return f.status, json.loads(f.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    def get(self, path):
        st, doc = self.req("GET", path)
        check(st == 200, "GET %s: %s" % (path, st), doc)
        return doc


class Desk:
    """One desktop with the Blit pane files read and the Control Panel open,
    read and driven through Hibr's own screen.Panel (77e37c20 on): every
    method of it is the Desk's, and where it answers None or False for a row,
    list or slider that is not there, the gate fails here, saying which.
    What screen.Panel does not have, and the gate uses, is below it:
    the pane's status row, a row found by part of its label, a wait that
    has the pane drawn again, keys answered while a request hangs, the
    desktop's one-line question, and the dump a failure shows."""

    # Panel's drivers that answer None or False when what they were asked
    # for is not on the screen: a failure of the gate's.
    MUST = ("find", "select", "act", "step", "slider", "slide", "choose", "pane", "button", "ask")

    def __init__(self, files, pane, env=None, config=None, home=None, tall=0):
        rows, ph = 72 + tall, 68 + tall
        self.mark = scratch("blitpane-%s.hibr" % pane)
        regs = "".join("dt_regload %s\n" % f for f in files)
        open(self.mark, "w").write(
            "%s. %s\ndt_open\nDT_NOTEMS=60000\nDT_SAVERSECS=100000\n"
            "dt_regload %s\n%s"
            "P := dt_launch panel %s\n"
            "dt_move \"$P\" %d %d\ndt_resize \"$P\" %d %d\n"
            "dt_run\ndt_close\n"
            % (load(tree("build/mods/console.so")), WM, PANEL, regs, pane, PR, PC, ph, PW))
        # The panes' private folders (hibr-blit-UID, hibr-blitglyphs-UID)
        # go under XDG_RUNTIME_DIR: a scratch one of this session's, never
        # the person's own, so nothing is left there.
        rt = scratch("blitrt-%s" % pane)
        os.makedirs(rt, mode=0o700, exist_ok=True)
        e = {"DT_BARTIME": "12:00", "DT_TICK": "100", "XDG_RUNTIME_DIR": rt}
        if config:
            e["XDG_CONFIG_HOME"] = config
        # Never the person's own home: an export is saved in it.
        if home:
            e["HOME"] = home
        e.update(env or {})
        self.t = Term(self.mark, rows=rows, cols=COLS, settle=0.6, env=e)
        self.p = screen.Panel(self.t, PR, PC, ph, PW)
        if not self.wait(lambda: "Control Panel" in self.text(), 20):
            fail("the Control Panel never opened", self.dump())

    def __getattr__(self, name):
        if name in ("p", "t"):
            raise AttributeError(name)
        f = getattr(self.p, name)
        if name not in self.MUST:
            return f

        def must(*a, **k):
            x = f(*a, **k)
            if x is None or x is False:
                fail("screen.Panel.%s%r: not on the screen" % (name, a), self.dump())
            return x
        return must

    # -- what screen.Panel does not have ------------------------------------
    def log(self):
        return open(self.t.log, errors="replace").read() if os.path.exists(self.t.log) else ""

    def status(self):
        """A Blit pane's status: the line above Reload (discard draft)."""
        rs = self.rows()
        for i, (r, l, v) in enumerate(rs):
            if l == "Reload (discard draft)" and i > 0:
                return rs[i - 1][1]
        return None

    def labelled(self, part):
        """The label of the first row whose label holds part, or None."""
        for r, l, v in self.rows():
            if part in l:
                return l
        return None

    def nudged(self, cond, secs):
        """Wait for what a pane shows when it is next drawn: a key (down,
        then up) has it drawn now and again, as a person looking would."""
        end = time.time() + secs
        while time.time() < end:
            if self.wait(cond, 1):
                return True
            self.key(b"\x1b[B")
            self.key(b"\x1b[A")
        return False

    def answered(self, n=4):
        """Down pressed n times on the pane's rows: how many moved the
        selection the pane's own process draws, and the longest any key
        took to be answered -- the desktop's idle marker after it, which
        waits for what the pane's process owes the screen."""
        moved, worst = 0, 0.0
        for _ in range(n):
            before = self.lit()
            t = time.time()
            self.key(b"\x1b[B")
            worst = max(worst, time.time() - t)
            if self.wait(lambda: self.lit() != before, 1):
                moved += 1
        return moved, worst

    def typed(self, value, title):
        """The desktop's one-line question answered as screen.Panel.ask
        answers it, with the screen as it was before Enter returned: what
        a person sees typed (or masked)."""
        if not self.shows(title, 5):
            fail("no question was asked: %s" % title, self.dump())
        self.key(b"\x1b[F", b"\x15")
        self.t.send(value.encode(), settle=0.1, collect=0.1)
        shown = self.text()
        self.key(b"\r")
        return shown

    def close(self):
        """The desktop ended; its files are screen.py's to sweep."""
        try:
            self.t.close()
        except Exception:
            pass


import http.server, socketserver, threading  # noqa: E402


class Proxy:
    """A pass-through in front of the real Blit: every request forwarded as
    it came, logged with its time, method, path and status -- what the pane
    sent, read from outside -- and, for a state the gate's Blit cannot be
    put in (a GPU it has not got, a font it does not serve), a named field
    of one GET's answer rewritten on its way back. mode "hang" holds every
    request unanswered; "refuse" closes each at once."""

    def __init__(self, upstream):
        self.up = upstream.rstrip("/")
        self.log = []
        self.rewrite = {}
        self.mode = None
        proxy = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def any(self):
                if proxy.mode == "hang":
                    time.sleep(30)
                    return
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                h = {k: v for k, v in self.headers.items()
                     if k.lower() not in ("host", "connection", "content-length", "accept-encoding")}
                r = urllib.request.Request(proxy.up + self.path, data=body, headers=h, method=self.command)
                try:
                    with urllib.request.urlopen(r, timeout=20) as f:
                        st, data, ct = f.status, f.read(), f.headers.get("Content-Type", "application/json")
                except urllib.error.HTTPError as e:
                    st, data, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
                except OSError:
                    proxy.log.append((time.time(), self.command, self.path, 0, body))
                    self.close_connection = True
                    return
                fix = proxy.rewrite.get(self.path.split("?")[0]) if self.command == "GET" else None
                if fix and st == 200:
                    doc = json.loads(data)
                    fix(doc)
                    data = json.dumps(doc).encode()
                proxy.log.append((time.time(), self.command, self.path, st, body))
                self.send_response(st)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_PUT = do_POST = do_PATCH = do_DELETE = any

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.srv = S(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def since(self, t, method=None, path=None):
        return [x for x in self.log if x[0] >= t and (method is None or x[1] == method)
                and (path is None or x[2].split("?")[0] == path)]

    def stop(self):
        self.srv.shutdown()
