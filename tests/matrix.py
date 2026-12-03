#!/usr/bin/env python3
"""matrix 1.0.0 against a stand-in homeserver written from the Client-Server
API spec v1.19 (the facts pinned in the suite's notes, never from memory):
login once and kept, send with replies, threads and notices, a 429 waited
out, a lost reply retried under the same transaction id, history paged,
watch from now, across a restart, through a gap, a token renewed.
    python3 tests/matrix.py [path/to/matrix.hibr]
Every endpoint it does not know answers 404 M_UNRECOGNIZED and is logged, a
wrong token is 401 M_UNKNOWN_TOKEN, and an alias that reaches it unencoded is
refused, so nothing is accepted unconditionally."""
import json, os, select, subprocess, sys, tempfile, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
MX = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "bundles", "cli", "matrix.hibr")
HIBR = os.environ.get("HIBR", "hibr")
SLOW = 4 if os.environ.get("ASAN_OPTIONS") else 1
FAILS = []
N = [0]
SERVER = "test.example"
ME = "@bot:" + SERVER
OTHER = "@alice:" + SERVER
PASSWORD = "s3cret pass"


def check(what, ok, detail=None):
    N[0] += 1
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)
        if detail is not None:
            print("     ", detail)


class Home:
    def __init__(self):
        self.lock = threading.Condition()
        self.events = []          # global stream; position N = after N events
        self.rooms = {"!lab:test.example": "#lab:test.example", "!two:test.example": "#two:test.example"}
        self.members = {"!lab:test.example": {ME, OTHER}, "!two:test.example": {OTHER}}
        self.tokens = {}          # token -> (user, device)
        self.devices = 0
        self.logins = []          # device_id asked for, per login
        self.txns = {}            # (user, device, txn) -> event_id
        self.sends = 0
        self.unknown = []
        self.rawpaths = []
        self.limit429 = set()     # endpoints ("send", "sync") answering 429 once
        self.drop = set()         # "send": store, then close without a reply, once
        self.fail500 = 0          # syncs answering 500
        self.msgfail = 0          # /messages answering 500
        self.whoamis = 0
        self.syncfilters = []

    def post(self, room, sender, content, etype="m.room.message"):
        with self.lock:
            n = len(self.events)
            ev = {"type": etype, "room_id": room, "sender": sender, "event_id": "$e%d" % n,
                  "origin_server_ts": 1700000000000 + n, "content": content}
            self.events.append(ev)
            self.lock.notify_all()
            return ev["event_id"]


H0 = Home()


def tok(s):
    if not s.startswith("s") or not s[1:].isdigit():
        raise ValueError("bad token " + s)
    return int(s[1:])


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send_error(self, code, message=None, explain=None):
        H0.unknown.append("ERR %d %r" % (code, self.raw_requestline[:300]))
        return BaseHTTPRequestHandler.send_error(self, code, message, explain)

    def send(self, code, body=None, headers=None):
        b = b"" if body is None else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def err(self, code, errcode, msg, **extra):
        d = {"errcode": errcode, "error": msg}
        d.update(extra)
        self.send(code, d)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        return json.loads(raw) if raw else {}

    def who(self):
        a = self.headers.get("Authorization", "")
        if not a.startswith("Bearer "):
            self.err(401, "M_MISSING_TOKEN", "Missing access token")
            return None
        t = a[len("Bearer "):]
        if t not in H0.tokens:
            self.err(401, "M_UNKNOWN_TOKEN", "Unrecognised access token.", soft_logout=False)
            return None
        return H0.tokens[t]

    def route(self, method):
        raw = self.path
        H0.rawpaths.append(method + " " + raw)
        u = urllib.parse.urlsplit(raw)
        if "#" in raw:
            return self.err(400, "M_INVALID_PARAM", "unencoded # in the path")
        parts = [urllib.parse.unquote(p) for p in u.path.split("/")]
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        p = parts[1:]
        if p[:3] != ["_matrix", "client", "v3"]:
            return self.unknown(method, raw)
        p = p[3:]
        if method == "POST" and p == ["login"]:
            return self.login()
        u = self.who()
        if u is None:
            return
        if method == "GET" and p == ["account", "whoami"]:
            H0.whoamis += 1
            return self.send(200, {"user_id": u[0], "device_id": u[1]})
        if method == "GET" and len(p) == 3 and p[:2] == ["directory", "room"]:
            alias = p[2]
            for rid, al in H0.rooms.items():
                if al == alias:
                    return self.send(200, {"room_id": rid, "servers": [SERVER]})
            return self.err(404, "M_NOT_FOUND", "Room alias %s not found." % alias)
        if method == "POST" and len(p) == 2 and p[0] == "join":
            self.body()
            target = p[1]
            rid = target if target.startswith("!") else next((r for r, a in H0.rooms.items() if a == target), None)
            if rid is None:
                return self.err(404, "M_NOT_FOUND", "No such room")
            H0.members[rid].add(u[0])
            return self.send(200, {"room_id": rid})
        if method == "PUT" and len(p) == 5 and p[0] == "rooms" and p[2] == "send":
            return self.sendev(u, p[1], p[3], p[4])
        if method == "GET" and len(p) == 3 and p[0] == "rooms" and p[2] == "messages":
            return self.messages(u, p[1], q)
        if method == "GET" and p == ["sync"]:
            return self.sync(u, q)
        return self.unknown(method, raw)

    def unknown(self, method, raw):
        H0.unknown.append(method + " " + raw)
        self.err(404, "M_UNRECOGNIZED", "Unrecognized request")

    def login(self):
        b = self.body()
        idf = b.get("identifier") or {}
        user = idf.get("user", "")
        if b.get("type") != "m.login.password" or idf.get("type") != "m.id.user":
            return self.err(400, "M_UNKNOWN", "Bad login type")
        if not user.startswith("@"):
            user = "@%s:%s" % (user, SERVER)
        if user != ME or b.get("password") != PASSWORD:
            return self.err(403, "M_FORBIDDEN", "Invalid username or password")
        dev = b.get("device_id")
        H0.logins.append(dev)
        if not dev:
            H0.devices += 1
            dev = "DEV%d" % H0.devices
        t = "tok%d" % (len(H0.logins))
        H0.tokens[t] = (user, dev)
        self.send(200, {"user_id": user, "access_token": t, "device_id": dev})

    def sendev(self, u, rid, etype, txn):
        b = self.body()
        H0.sends += 1
        if "send" in H0.limit429:
            H0.limit429.discard("send")
            return self.send(429, {"errcode": "M_LIMIT_EXCEEDED", "error": "Too many requests",
                                   "retry_after_ms": 1200}, {"Retry-After": "1"})
        if rid not in H0.rooms:
            return self.err(404, "M_NOT_FOUND", "Unknown room")
        if u[0] not in H0.members[rid]:
            return self.err(403, "M_FORBIDDEN", "not in the room")
        if etype != "m.room.message" or not isinstance(b.get("body"), str) or b.get("msgtype") not in ("m.text", "m.notice"):
            return self.err(400, "M_BAD_JSON", "bad message")
        rel = b.get("m.relates_to")
        if rel and rel.get("rel_type") == "m.thread":
            root = next((e for e in H0.events if e["event_id"] == rel.get("event_id")), None)
            if root is None or "m.relates_to" in root["content"]:
                return self.err(400, "M_UNKNOWN", "bad thread root")
        key = (u[0], u[1], txn)
        if key in H0.txns:
            return self.send(200, {"event_id": H0.txns[key]})
        eid = H0.post(rid, u[0], b)
        H0.txns[key] = eid
        if "send" in H0.drop:
            H0.drop.discard("send")
            self.close_connection = True
            self.wfile.flush()
            self.connection.shutdown(2)
            return
        self.send(200, {"event_id": eid})

    def visible(self, u, rid):
        return u[0] in H0.members.get(rid, ())

    def messages(self, u, rid, q):
        if H0.msgfail:
            H0.msgfail -= 1
            return self.err(500, "M_UNKNOWN", "Internal server error")
        if not self.visible(u, rid):
            return self.err(403, "M_FORBIDDEN", "not in the room")
        d = q.get("dir")
        if d not in ("b", "f"):
            return self.err(400, "M_INVALID_PARAM", "dir is required")
        lim = int(q.get("limit", "10"))
        with H0.lock:
            total = len(H0.events)
            idx = [i for i, e in enumerate(H0.events) if e["room_id"] == rid]
        if d == "b":
            start = tok(q["from"]) if "from" in q else total
            stop = tok(q["to"]) if "to" in q else 0
            pick = [i for i in idx if stop <= i < start][::-1]
        else:
            start = tok(q["from"]) if "from" in q else 0
            stop = tok(q["to"]) if "to" in q else total
            pick = [i for i in idx if start <= i < stop]
        got = pick[:lim]
        out = {"start": "s%d" % start, "chunk": [H0.events[i] for i in got]}
        if len(pick) > lim:
            out["end"] = "s%d" % (got[-1] if d == "b" else got[-1] + 1)
        self.send(200, out)

    def sync(self, u, q):
        if H0.fail500:
            H0.fail500 -= 1
            return self.err(500, "M_UNKNOWN", "Internal server error")
        f = q.get("filter", "")
        if not f.startswith("{"):
            return self.err(400, "M_INVALID_PARAM", "filter must be inline JSON here")
        f = json.loads(f)
        H0.syncfilters.append(f)
        rooms = f.get("room", {}).get("rooms")
        lim = f.get("room", {}).get("timeline", {}).get("limit", 10)
        if not isinstance(lim, int) or lim < 1:
            return self.err(400, "M_INVALID_PARAM", "timeline limit must be above 0")
        since = tok(q["since"]) if "since" in q else None
        wait = min(int(q.get("timeout", "0")), 2000 * SLOW) / 1000.0
        mine = [r for r in H0.rooms if self.visible(u, r) and (rooms is None or r in rooms)]
        deadline = time.time() + wait
        with H0.lock:
            while since is not None and time.time() < deadline and not any(
                    e["room_id"] in mine for e in H0.events[since:]):
                H0.lock.wait(max(0.01, deadline - time.time()))
            total = len(H0.events)
            join = {}
            for r in mine:
                idx = [i for i in range(since or 0, total) if H0.events[i]["room_id"] == r]
                if since is None:
                    idx = idx[-lim:]
                if since is not None and not idx:
                    continue
                got = idx[-lim:]
                tl = {"events": [{k: v for k, v in H0.events[i].items() if k != "room_id"} for i in got],
                      "limited": len(idx) > lim}
                if got:
                    tl["prev_batch"] = "s%d" % got[0]
                join[r] = {"timeline": tl, "state": {"events": []}}
        self.send(200, {"next_batch": "s%d" % total, "rooms": {"join": join}})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % srv.server_address[1]

TMP = tempfile.mkdtemp(prefix="hibr-matrix-%d-" % os.getpid())
PWF = os.path.join(TMP, "pw")
open(PWF, "w").write(PASSWORD + "\n")
STATE = os.path.join(TMP, "state")
ENV = dict(os.environ, HOME=TMP, XDG_STATE_HOME=os.path.join(TMP, "xs"), XDG_CONFIG_HOME=os.path.join(TMP, "xc"),
           MATRIX_HOMESERVER=URL, MATRIX_USER="bot", MATRIX_PASSWORD_FILE=PWF, MATRIX_STATE=STATE)
for k in ("MATRIX_TOKEN_FILE",):
    ENV.pop(k, None)


def mx(*args, env=None, inp=None, timeout=60):
    r = subprocess.run([HIBR, MX] + list(args), env=env or ENV, input=inp, capture_output=True,
                       text=True, timeout=timeout * SLOW)
    return r.returncode, r.stdout, r.stderr


def last(n=1):
    return H0.events[-n:]


# --- settings
e = dict(ENV)
e.pop("MATRIX_HOMESERVER")
rc, out, err = mx("send", "#lab:test.example", "hi", env=e)
check("with no homeserver it stops with status 2, naming MATRIX_HOMESERVER",
      rc == 2 and "MATRIX_HOMESERVER" in err, (rc, err))
rc, out, err = mx("frobnicate")
check("an unknown verb is status 2 with the usage", rc == 2 and "usage:" in err, (rc, err))

# --- login, once
rc, out, err = mx("login")
sj = os.path.join(STATE, "session.json")
mode = oct(os.stat(sj).st_mode & 0o777) if os.path.exists(sj) else None
sess = json.load(open(sj)) if os.path.exists(sj) else {}
check("login prints the user id and keeps the session in a 0600 file",
      rc == 0 and out.strip() == ME and mode == "0o600" and sess.get("access_token") == "tok1", (rc, out, err, mode, sess))

# --- send
rc, out, err = mx("send", "#lab:test.example", "hello there")
ev = last()[0]
check("send by alias prints the event id and the server holds an m.text with the body",
      rc == 0 and out.strip() == ev["event_id"] and ev["content"] == {"msgtype": "m.text", "body": "hello there"}
      and ev["room_id"] == "!lab:test.example", (rc, out, err, ev))
check("the alias reached the server percent-encoded",
      any("/directory/room/%23lab%3Atest.example" in p for p in H0.rawpaths), H0.rawpaths[-4:])
check("a second command used the kept session rather than logging in again", len(H0.logins) == 1, H0.logins)
root = ev["event_id"]

rc, out, err = mx("send", "!lab:test.example", "note this", "--notice")
check("--notice sends an m.notice", rc == 0 and last()[0]["content"].get("msgtype") == "m.notice", (rc, err, last()))

rc, out, err = mx("send", "!lab:test.example", "a reply", "--reply", root)
c = last()[0]["content"]
check("--reply sets m.in_reply_to alone, with no rel_type",
      rc == 0 and c.get("m.relates_to") == {"m.in_reply_to": {"event_id": root}}, (rc, err, c))
replyid = last()[0]["event_id"]

rc, out, err = mx("send", "!lab:test.example", "in a thread", "--thread", root)
c = last()[0]["content"]
check("--thread is an m.thread on the root, falling back to a reply to the root",
      rc == 0 and c.get("m.relates_to") == {"rel_type": "m.thread", "event_id": root, "is_falling_back": True,
                                             "m.in_reply_to": {"event_id": root}}, (rc, err, c))
tev = last()[0]["event_id"]

rc, out, err = mx("send", "!lab:test.example", "replying in it", "--thread", root, "--reply", tev)
c = last()[0]["content"]
check("--thread with --reply is a real reply inside the thread, not a fallback",
      rc == 0 and c.get("m.relates_to") == {"rel_type": "m.thread", "event_id": root,
                                             "m.in_reply_to": {"event_id": tev}}, (rc, err, c))

rc, out, err = mx("send", "!lab:test.example", "x", "--thread", tev)
check("a thread off an event that has a relation is refused by the server, status 1 with its words",
      rc == 1 and "M_UNKNOWN" in err and "bad thread root" in err, (rc, err))

odd = 'quote " back\\slash\nnew line, tab\t, é€😀 and $HOME `x` $(id)'
rc, out, err = mx("send", "!lab:test.example", odd)
check("the text arrives byte for byte: quotes, backslash, newline, unicode, nothing expanded",
      rc == 0 and last()[0]["content"]["body"] == odd, (rc, err, last()[0]["content"]))
rc, out, err = mx("send", "!lab:test.example", "- first\n- second")
check("a text that begins with a dash (a markdown list) is the text, not an option",
      rc == 0 and last()[0]["content"]["body"] == "- first\n- second", (rc, err))
rc, out, err = mx("send", "!lab:test.example", "--", "--notice")
check("after --, even an option's name is the text",
      rc == 0 and last()[0]["content"] == {"msgtype": "m.text", "body": "--notice"}, (rc, err, last()))
n0 = len(H0.events)
rc, out, err = mx("send", "!lab:test.example", "x", "--reply", "")
rc2, out2, err2 = mx("send", "!lab:test.example", "x", "--thread=")
check("an empty --reply or --thread is a usage error, never a message sent without its relation",
      rc == 2 and rc2 == 2 and len(H0.events) == n0, (rc, err, rc2, err2))
rc, out, err = mx("send", "!lab:test.example", "-", inp="from\nstandard input\n")
check("TEXT - reads standard input", rc == 0 and last()[0]["content"]["body"] == "from\nstandard input", (rc, err, last()))

n0, s0 = len(H0.events), H0.sends
H0.limit429.add("send")
t0 = time.time()
rc, out, err = mx("send", "!lab:test.example", "after a 429")
check("a 429 is waited out and the message goes once",
      rc == 0 and len(H0.events) == n0 + 1 and H0.sends == s0 + 2 and time.time() - t0 >= 0.9
      and "rate limited" in err, (rc, err, len(H0.events) - n0, H0.sends - s0))

n0 = len(H0.events)
H0.drop.add("send")
rc, out, err = mx("send", "!lab:test.example", "reply lost once")
check("a reply lost after the server stored the message is retried under the same transaction id: one message",
      rc == 0 and len(H0.events) == n0 + 1 and out.strip() == last()[0]["event_id"], (rc, out, err, len(H0.events) - n0))

rc, out, err = mx("send", "#nope:test.example", "x")
check("an alias nobody has is status 1 with the server's M_NOT_FOUND",
      rc == 1 and "M_NOT_FOUND" in err, (rc, err))
rc, out, err = mx("send", "lab", "x")
check("a room that is neither an id nor an alias is status 2", rc == 2, (rc, err))

# --- history
labev = [x for x in H0.events if x["room_id"] == "!lab:test.example"]
rc, out, err = mx("history", "#lab:test.example", "-n", "3")
lines = [json.loads(l) for l in out.splitlines()]
check("history -n 3 prints the last three, oldest first, own included, each with its room",
      rc == 0 and [x["event_id"] for x in lines] == [x["event_id"] for x in labev[-3:]]
      and all(x["room_id"] == "!lab:test.example" for x in lines), (rc, out, err))
for i in range(130):
    H0.post("!two:test.example", OTHER, {"msgtype": "m.text", "body": "two %d" % i})
rc, out, err = mx("join", "#two:test.example")
check("join prints the room id", rc == 0 and out.strip() == "!two:test.example", (rc, out, err))
before = sum(1 for p in H0.rawpaths if "/messages" in p)
rc, out, err = mx("history", "!two:test.example", "-n", "150")
lines = [json.loads(l) for l in out.splitlines()]
pages = sum(1 for p in H0.rawpaths if "/messages" in p) - before
check("history pages until the room has no more: all 130, in order, over two requests",
      rc == 0 and [x["content"]["body"] for x in lines] == ["two %d" % i for i in range(130)] and pages == 2,
      (rc, len(lines), pages, err[-300:]))


# --- watch
class Watch:
    def __init__(self, *args):
        self.mark = len(H0.rawpaths)
        self.p = subprocess.Popen([HIBR, MX, "watch"] + list(args), env=ENV, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=False)
        self.buf = b""
        self.lines = []

    def read(self, want, secs=8):
        deadline = time.time() + secs * SLOW
        while len(self.lines) < want and time.time() < deadline:
            r, _, _ = select.select([self.p.stdout], [], [], 0.1)
            if r:
                b = os.read(self.p.stdout.fileno(), 65536)
                if not b:
                    break
                self.buf += b
                while b"\n" in self.buf:
                    l, self.buf = self.buf.split(b"\n", 1)
                    self.lines.append(json.loads(l))
        return self.lines

    def stop(self):
        # A watcher stopped between printing a batch and saving its position
        # prints that batch again next time (at least once, as promised);
        # the checks want each run to start where the last one ended.
        settle(self, len(H0.events), secs=1)
        self.p.terminate()
        try:
            _, err = self.p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.p.kill()
            _, err = self.p.communicate()
        return err.decode()


def settle(w, base, secs=1.5):
    """Until this watcher has asked for a sync with a position at or past base."""
    deadline = time.time() + secs * 4 * SLOW
    while time.time() < deadline:
        if any("since=s" in p and int(urllib.parse.parse_qs(urllib.parse.urlsplit(p.split(" ", 1)[1]).query)["since"][0][1:]) >= base
               for p in H0.rawpaths[w.mark:] if "/sync?" in p):
            return True
        time.sleep(0.05)
    return False


base = len(H0.events)
w = Watch("#lab:test.example")
settle(w, base)
check("the first watch prints nothing that was there before it started", w.read(1, secs=1) == [], w.lines[:2])
H0.post("!lab:test.example", OTHER, {"msgtype": "m.text", "body": "live one"})
got = w.read(1)
check("an event arriving is printed at once, as a line of its own: the server's event with room_id added",
      len(got) == 1 and got[0]["content"]["body"] == "live one" and got[0]["room_id"] == "!lab:test.example"
      and got[0]["sender"] == OTHER and got[0]["event_id"].startswith("$"), got)
H0.post("!two:test.example", OTHER, {"msgtype": "m.text", "body": "elsewhere"})
rc, out, err = mx("send", "#lab:test.example", "my own")
H0.post("!lab:test.example", OTHER, {"msgtype": "m.text", "body": "live two"})
got = w.read(2)
check("an unwatched room and the account's own message are left out",
      [x["content"]["body"] for x in got] == ["live one", "live two"], [x["content"].get("body") for x in got])
check("the sync filter named only the watched room", H0.syncfilters[-1].get("room", {}).get("rooms") == ["!lab:test.example"],
      H0.syncfilters[-1])
err = w.stop()

for i in range(3):
    H0.post("!lab:test.example", OTHER, {"msgtype": "m.text", "body": "while down %d" % i})
w = Watch("#lab:test.example")
got = w.read(3)
check("restarted, it prints what came while it was down, from the position it kept",
      [x["content"]["body"] for x in got] == ["while down 0", "while down 1", "while down 2"],
      [x["content"].get("body") for x in got])
w.stop()

for i in range(60):
    H0.post("!lab:test.example", OTHER, {"msgtype": "m.text", "body": "gap %d" % i})
w = Watch("#lab:test.example")
got = w.read(60)
bodies = [x["content"]["body"] for x in got]
gerr = w.stop()
check("a gap the server reports (60 events against a timeline of 50) is filled: all 60, in order, none twice",
      bodies == ["gap %d" % i for i in range(60)], (len(bodies), bodies[:3], bodies[-3:], gerr[-600:]))
check("and the gap was asked of the room's history, forwards, between the old position and prev_batch",
      any("/messages?dir=f" in p and "&to=s" in p for p in H0.rawpaths), [p for p in H0.rawpaths if "/messages" in p][-2:])

for i in range(60):
    H0.post("!lab:test.example", OTHER, {"msgtype": "m.text", "body": "gap2 %d" % i})
H0.msgfail = 1
w = Watch("#lab:test.example")
deadline = time.time() + 15 * SLOW
while time.time() < deadline and not any(x["content"].get("body") == "gap2 59" for x in w.lines):
    w.read(len(w.lines) + 1, secs=1)
got = w.lines
gerr = w.stop()
bodies = []
for x in got:
    if x["content"]["body"].startswith("gap2 ") and x["content"]["body"] not in bodies:
        bodies.append(x["content"]["body"])
check("a gap whose filling fails keeps the position, so nothing is lost: all 60 once the history answers",
      bodies == ["gap2 %d" % i for i in range(60)] and "kept where it was" in gerr,
      (len(bodies), bodies[:2], gerr[-400:]))

H0.fail500 = 1
w = Watch("--include-own", "#lab:test.example", "!two:test.example")
settle(w, len(H0.events))
rc, out, err = mx("send", "#lab:test.example", "mine, included")
H0.post("!two:test.example", OTHER, {"msgtype": "m.text", "body": "two live"})
got = w.read(2, secs=10)
err = w.stop()
check("a failed sync is said and retried; --include-own keeps the account's own; two rooms watched at once",
      sorted(x["content"]["body"] for x in got) == ["mine, included", "two live"] and "trying again" in err,
      ([x["content"].get("body") for x in got], err[-300:]))

sf = os.path.join(TMP, "custom.since")
w = Watch("--since-file", sf, "#lab:test.example")
settle(w, len(H0.events))
w.stop()
check("--since-file keeps the position where it is told", os.path.exists(sf) and open(sf).read().startswith("s"),
      os.listdir(TMP))

# --- a token the server forgets
dev = sess.get("device_id")
H0.tokens.clear()
rc, out, err = mx("send", "#lab:test.example", "after the token went")
check("a token the server no longer knows is renewed by logging in again with the same device, and the send goes",
      rc == 0 and len(H0.logins) == 2 and H0.logins[-1] == dev and last()[0]["content"]["body"] == "after the token went",
      (rc, err, H0.logins))

# --- another process renewed the session while a watcher held the old token
w = Watch("--since-file", os.path.join(TMP, "renew.since"), "#lab:test.example")
settle(w, len(H0.events))
olds = json.load(open(sj))
ss = dict(olds, access_token="renewed")
H0.tokens["renewed"] = (ME, olds["device_id"])
json.dump(ss, open(sj, "w"))
H0.tokens.pop(olds["access_token"], None)
nlog = len(H0.logins)
H0.post("!lab:test.example", OTHER, {"msgtype": "m.text", "body": "wake"})
w.read(1, secs=10)
H0.post("!lab:test.example", OTHER, {"msgtype": "m.text", "body": "after renewal"})
got = w.read(2, secs=10)
werr = w.stop()
check("a watcher whose token another process renewed takes the new one from the session file, without logging in",
      "after renewal" in [x["content"]["body"] for x in got] and len(H0.logins) == nlog and "another process renewed" in werr,
      ([x["content"]["body"] for x in got], H0.logins, werr[-300:]))

# --- token file
tf = os.path.join(TMP, "token")
H0.tokens["plaintok"] = (ME, "TOKDEV")
open(tf, "w").write("plaintok\n")
te = dict(ENV, MATRIX_TOKEN_FILE=tf, MATRIX_STATE=os.path.join(TMP, "tstate"))
te.pop("MATRIX_PASSWORD_FILE")
rc, out, err = mx("send", "#lab:test.example", "by token file", env=te)
check("a token file is used as it is, asked whoami, and no session file is written",
      rc == 0 and last()[0]["content"]["body"] == "by token file" and H0.whoamis >= 1
      and not os.path.exists(os.path.join(TMP, "tstate", "session.json")), (rc, err))
open(tf, "w").write("wrongtok\n")
rc, out, err = mx("send", "#lab:test.example", "x", env=te)
check("a token file the server refuses is status 1, saying so", rc == 1 and "refused" in err and "M_UNKNOWN_TOKEN" in err, (rc, err))

check("no request went to an endpoint the stand-in does not know", H0.unknown == [], H0.unknown)

srv.shutdown()
print("\n%d passed, %d failed" % (N[0] - len(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
