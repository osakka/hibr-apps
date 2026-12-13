#!/usr/bin/env python3
# The mcp cli (bundles/cli/mcp.hibr) as a client sees it: stdio and
# Streamable HTTP, MCP 2025-11-25, driven message by message. Not named
# mcp.py: the Python MCP SDK installs a package of that name.
#
#   HIBR=/path/to/hibr python3 tests/mcpserve.py [mcp.hibr]
import base64, http.client, json, os, select, shutil, signal, socket, ssl, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
MCP = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "bundles", "cli", "mcp.hibr")
MCP = os.path.abspath(MCP)
HIBR = os.environ.get("HIBR", "hibr")
HIBR = os.path.abspath(shutil.which(HIBR) or HIBR)
SLOW = 4 if os.environ.get("ASAN_OPTIONS") else 1
FAILS = []
N = [0]
TMP = tempfile.mkdtemp(prefix="mcpserve.")
ENV = dict(os.environ, HOME=TMP, XDG_CONFIG_HOME=TMP + "/c", XDG_STATE_HOME=TMP + "/s",
           XDG_DATA_HOME=TMP + "/d", TMPDIR=TMP)
# Every server runs on hibr alone: a program it started would be "command not
# found", which the last check looks for in everything they logged.
ENV["PATH"] = "/nonexistent"
STARTED = []
ERRS = []


def cleanup():
    for p in STARTED:
        if p.poll() is None:
            p.kill()
    shutil.rmtree(TMP, ignore_errors=True)


import atexit
atexit.register(cleanup)


def check(what, ok, detail=None):
    N[0] += 1
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)
        if detail is not None:
            print("     ", str(detail)[:600])


TOOLS = os.path.join(TMP, "tools.hibr")
open(TOOLS, "w").write(r'''
mcp_server demo 1.0.0 --title "Demo" --instructions "Tools for the suite"
mcp_tool add t_add --description "Add two whole numbers" --read-only --idempotent
mcp_arg add a integer --required --min 0 --description "the first"
mcp_arg add b integer --required --max 1000
mcp_tool pick t_pick --description "Pick a colour" --role act
mcp_arg pick colour string --required --enum red,green
mcp_arg pick note string --pattern "^[a-z]*$" --default none
mcp_tool slow t_slow --description "Count to n tenths, cancellable" --role act
mcp_arg slow n integer --required
mcp_tool pic t_pic --description "A picture and a word"
mcp_tool data t_data --description "Structured content"
mcp_tool fail t_fail --description "Fails three ways"
mcp_arg fail how string --required --enum status,error,shell
mcp_tool noisy t_noisy --description "Prints to stdout"
mcp_tool hide t_hide --description "Hides a process, then hangs" --role act
mcp_on open t_open
mcp_on close t_close
calls=0
fn t_open() { echo "hook open $MCP_SESSION" >&2; }
fn t_close() { echo "hook close $MCP_SESSION" >&2; }
fn t_add() { calls=$((calls + 1)); mcp_text "$(( MCP_ARGS["a"] + MCP_ARGS["b"] )) call=$calls role=$MCP_ROLE token=$MCP_TOKEN_NAME client=$MCP_CLIENT"; }
fn t_pick() { mcp_text "${MCP_ARGS["colour"]}/${MCP_ARGS["note"]}"; }
fn t_slow() {
	local i
	for ((i = 1; i <= MCP_ARGS["n"]; i++)); do
		mcp_cancelled && { echo "saw cancel" >&2; return 0; }
		mcp_progress "$i" "${MCP_ARGS["n"]}" "step $i"
		sleepms 100
	done
	mcp_text "counted ${MCP_ARGS["n"]}"
}
fn t_pic() { mcp_image "$PIC"; mcp_text "word"; }
fn t_data() { mcp_json '{"n":3,"s":"x y"}'; }
fn t_fail() {
	case ${MCP_ARGS["how"]} in
	status) return 4 ;;
	error) mcp_error "it went wrong"; return 0 ;;
	shell) local x; x=$(( 1 / 0 )); mcp_text "after" ;;
	esac
}
fn t_noisy() { echo "this must not reach the client"; printf 'nor this\n'; mcp_text "quiet"; }
fn t_hide() { ( sleepms 300000 & echo $! > "$HIDEF" ); sleepms 60000; mcp_text "never"; }
''')
PIC = os.path.join(TMP, "pic.png")
PICBYTES = os.urandom(2300000)
open(PIC, "wb").write(PICBYTES)
ENV["PIC"] = PIC
HIDEF = os.path.join(TMP, "hide.pid")
ENV["HIDEF"] = HIDEF


def sessions():
    """A session is a process with a server's command line that leads a
    process group of its own and whose parent is the server's owner."""
    out = []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            c = open("/proc/%s/cmdline" % p, "rb").read().split(b"\0")
            st = open("/proc/%s/stat" % p, "rb").read()
        except OSError:
            continue
        f = st[st.rindex(b")") + 2:].split()
        if MCP.encode() not in c or not any(x.startswith(TMP.encode()) for x in c) or f[0] == b"Z" or int(f[2]) != int(p):
            continue
        try:
            pc = open("/proc/%d/cmdline" % int(f[1]), "rb").read().split(b"\0")
        except OSError:
            continue
        if MCP.encode() in pc:
            out.append(int(p))
    return out


def gone_to(n, secs=5):
    end = time.time() + secs * SLOW
    while len(sessions()) > n and time.time() < end:
        time.sleep(0.1)
    return len(sessions())


# --- stdio

class Stdio:
    def __init__(self, *extra):
        self.p = subprocess.Popen([HIBR, MCP, "serve", "stdio", "--tools", TOOLS] + list(extra),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)
        STARTED.append(self.p)
        self.buf = b""
        self.got = []

    def send(self, msg):
        self.p.stdin.write((json.dumps(msg) if not isinstance(msg, str) else msg).encode() + b"\n")
        self.p.stdin.flush()

    def line(self, timeout):
        end = time.time() + timeout * SLOW
        while b"\n" not in self.buf:
            left = end - time.time()
            if left <= 0:
                return None
            r, _, _ = select.select([self.p.stdout], [], [], left)
            if not r:
                return None
            d = os.read(self.p.stdout.fileno(), 1 << 20)
            if not d:
                return None
            self.buf += d
        l, self.buf = self.buf.split(b"\n", 1)
        m = json.loads(l)
        self.got.append(m)
        return m

    def until(self, rid, timeout=10):
        while True:
            for m in self.got:
                if m.get("id") == rid:
                    self.got.remove(m)
                    return m
            if self.line(timeout) is None:
                return None

    def call(self, rid, name, args=None, meta=None):
        p = {"name": name}
        if args is not None:
            p["arguments"] = args
        if meta:
            p["_meta"] = meta
        self.send({"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": p})

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(20 * SLOW)
        except subprocess.TimeoutExpired:
            self.p.kill()
        err = self.p.stderr.read().decode(errors="replace")
        ERRS.append(err)
        rest = self.buf + self.p.stdout.read()
        return err, rest


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "suite", "version": "1"}}}


def text(m):
    try:
        return m["result"]["content"][-1]["text"]
    except Exception:
        return None


def iserr(m):
    return m is not None and m.get("result", {}).get("isError") is True


s = Stdio()
s.send({"jsonrpc": "2.0", "id": 0, "method": "server/discover"})
m = s.until(0)
check("server/discover is -32601, so a newer client falls back to initialize",
      m and m.get("error", {}).get("code") == -32601, m)
s.send(INIT)
m = s.until(1)
r = (m or {}).get("result", {})
check("initialize answers 2025-11-25, tools, the server's name, title and instructions",
      r.get("protocolVersion") == "2025-11-25" and r.get("capabilities") == {"tools": {}}
      and r.get("serverInfo") == {"name": "demo", "version": "1.0.0", "title": "Demo"}
      and r.get("instructions") == "Tools for the suite", m)
s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
s.send({"jsonrpc": "2.0", "id": "L", "method": "tools/list"})
m = s.until("L")
tools = {t["name"]: t for t in (m or {}).get("result", {}).get("tools", [])}
check("tools/list on stdio offers every tool (role all), in the order declared",
      list(tools) == ["add", "pick", "slow", "pic", "data", "fail", "noisy", "hide"], list(tools))
check("a default is in the schema, so the client knows it",
      tools.get("pick", {}).get("inputSchema", {}).get("properties", {}).get("note", {}).get("default") == "none",
      tools.get("pick"))
a = tools.get("add", {})
check("an inputSchema is built from mcp_arg: types, required, bounds, descriptions, no extras",
      a.get("inputSchema") == {"type": "object", "properties": {
          "a": {"type": "integer", "description": "the first", "minimum": 0},
          "b": {"type": "integer", "maximum": 1000}},
          "required": ["a", "b"], "additionalProperties": False}
      and a.get("annotations") == {"readOnlyHint": True, "idempotentHint": True}, a)
p = tools.get("pick", {}).get("inputSchema", {}).get("properties", {})
check("enum and pattern reach the schema", p.get("colour", {}).get("enum") == ["red", "green"]
      and p.get("note", {}).get("pattern") == "^[a-z]*$", p)

s.call(2, "add", {"a": 2, "b": 3})
m = s.until(2)
check("a call reaches its handler with MCP_ARGS, role all, no token, the client's name",
      text(m) == "5 call=1 role=all token= client=suite" and m["result"]["isError"] is False, m)
s.call(3, "add", {"a": 2, "b": 3})
check("the session keeps its state between calls", text(s.until(3)) == "5 call=2 role=all token= client=suite")
for rid, args, why in ((4, {"a": -1, "b": 1}, "a must be at least 0"),
                       (5, {"a": 1, "b": 1001}, "b must be at most 1000"),
                       (6, {"a": 1}, "b is required"),
                       (7, {"a": "1", "b": 1}, "a must be an integer"),
                       (8, {"a": 1.5, "b": 1}, "a must be an integer"),
                       (9, {"a": 1, "b": 1, "c": 1}, "unknown argument c")):
    m = s.until(rid) if s.call(rid, "add", args) is None else None
    check("invalid arguments are a tool error the model can read, not a protocol error: " + why,
          iserr(m) and text(m) == "invalid arguments: " + why, m)
s.call(10, "pick", {"colour": "blue"})
check("an enum refuses a value outside it", text(s.until(10)) == "invalid arguments: colour must be one of red,green")
s.call(11, "pick", {"colour": "red", "note": "A1"})
check("a pattern refuses what it does not match", iserr(s.until(11)))
s.call(12, "pick", {"colour": "red"})
check("a default fills an argument not given", text(s.until(12)) == "red/none")
s.call(13, "nope", {})
m = s.until(13)
check("an unknown tool is a protocol error, -32602", m and m.get("error", {}).get("code") == -32602, m)
s.call(14, "fail", {"how": "status"})
m = s.until(14)
check("a handler that fails says so as isError with its status", iserr(m) and "status 4" in text(m), m)
s.call(15, "fail", {"how": "error"})
m = s.until(15)
check("mcp_error is isError with its text", iserr(m) and text(m) == "it went wrong", m)
s.call(16, "fail", {"how": "shell"})
m = s.until(16)
check("an arithmetic error inside a handler is kept to its command, as try does: the session lives on",
      m is not None and text(m) == "after", m)
s.call(17, "add", {"a": 1, "b": 1})
check("... the next call still answers, in the same state", text(s.until(17)) == "2 call=3 role=all token= client=suite")
s.call(18, "noisy")
m = s.until(18)
check("a handler's stdout never reaches the protocol", text(m) == "quiet", m)
s.call(19, "data")
m = s.until(19)
check("mcp_json is structuredContent, mirrored as a text item",
      m and m["result"].get("structuredContent") == {"n": 3, "s": "x y"}
      and json.loads(text(m)) == {"n": 3, "s": "x y"}, m)
t0 = time.time()
s.call(20, "pic")
m = s.until(20, 30)
c = (m or {}).get("result", {}).get("content", [{}, {}])
check("a 2.3 MB image arrives whole, as one line, with its mime type and a text after it",
      c[0].get("type") == "image" and c[0].get("mimeType") == "image/png"
      and base64.b64decode(c[0].get("data", "")) == PICBYTES and c[1] == {"type": "text", "text": "word"},
      (time.time() - t0, str(m)[:200]))
s.call(21, "slow", {"n": 30}, {"progressToken": "tk"})
s.line(5)
s.send({"jsonrpc": "2.0", "id": 22, "method": "ping"})
m = s.until(22, 3)
check("a ping is answered while a call runs", m == {"jsonrpc": "2.0", "id": 22, "result": {}}, m)
prog = [x for x in s.got if x.get("method") == "notifications/progress"]
check("progress reaches the client with the token, a total and a message, increasing",
      prog and prog[0]["params"]["progressToken"] == "tk" and prog[0]["params"]["total"] == 30
      and prog[0]["params"]["message"].startswith("step ")
      and [x["params"]["progress"] for x in prog] == sorted(x["params"]["progress"] for x in prog), prog[:2])
s.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 21, "reason": "x"}})
s.call(23, "add", {"a": 0, "b": 0})
m = s.until(23, 10)
check("a cancelled call is never answered, and the next call goes on",
      text(m) == "0 call=4 role=all token= client=suite"
      and not any(x.get("id") == 21 for x in s.got), s.got[-3:])
s.send("{not json")
m = s.line(5)
check("a line that is not JSON is a parse error, -32700", m and m.get("error", {}).get("code") == -32700, m)
err, rest = s.close()
check("at the end of input the session closes, its close hook runs, and nothing is left",
      s.p.returncode == 0 and "hook close" in err and sessions() == [], (s.p.returncode, err[-300:], sessions()))
audit = [l for l in err.splitlines() if l.startswith("mcp: call ")]
check("one audit line per call, key=value, no argument values",
      len(audit) == 21 and all(" role=all token=- session=" in l and " tool=" in l and " ms=" in l for l in audit)
      and not any("1001" in l or "blue" in l for l in audit), audit[:3])
check("the audit says ok, error, refused and cancelled where each happened",
      {l.split("result=")[1] for l in audit} == {"ok", "error", "refused", "cancelled"}
      and sum("tool=slow" in l and "result=cancelled" in l for l in audit) == 1, audit)
check("nothing on stdout but protocol lines", rest.strip() == b"" and "this must not reach" in err, rest[:200])

s = Stdio("--call-timeout", "1")
s.send(INIT)
s.until(1)
s.call(2, "add", {"a": 1, "b": 1})
s.until(2)
s.call(3, "slow", {"n": 60})
s.call(4, "add", {"a": 1, "b": 1})
m3 = s.until(3, 10)
m4 = s.until(4, 10)
check("a call past --call-timeout is isError 'timed out'", iserr(m3) and "timed out after 1 s" in text(m3), m3)
check("a call queued behind it goes to the new session, whose state started again",
      text(m4) == "2 call=1 role=all token= client=suite", m4)
s.call(5, "hide")
m5 = s.until(5, 10)
time.sleep(0.3)
hp = open(HIDEF).read().strip() if os.path.exists(HIDEF) else ""
check("a timed-out call's processes end with it, even one it hid behind ( ... & )",
      iserr(m5) and hp.isdigit() and not os.path.exists("/proc/" + hp), (m5, hp))
err, _ = s.close()
check("the timeout is audited, and the new session ran its open hook",
      "tool=slow ms=1000 result=timeout" in err and err.count("hook open") == 3, err[-500:])

s = Stdio()
s.send(INIT)
s.until(1)
s.p.send_signal(signal.SIGTERM)
try:
    s.p.wait(5 * SLOW)
except subprocess.TimeoutExpired:
    pass
err, _ = s.close()
time.sleep(0.5)
check("stdio: TERM while it waits for input stops it, closing the session with its hook",
      "mcp: stopped" in err and "hook close" in err and sessions() == [], (s.p.returncode, err[-300:], sessions()))

# --- HTTP

TOK = os.path.join(TMP, "tokens")
os.mkdir(TOK, 0o700)
for name, val, mode in (("act.disp", "tok-act", 0o600), ("read.rev", "tok-read", 0o600),
                        ("read.loose", "tok-loose", 0o644), ("act.two", "tok-two", 0o400),
                        ("act.cap", "tok-cap", 0o600), ("all.root", "tok-all", 0o600)):
    f = os.path.join(TOK, name)
    open(f, "w").write(val + "\n")
    os.chmod(f, mode)


def freeport():
    x = socket.socket()
    x.bind(("127.0.0.1", 0))
    n = x.getsockname()[1]
    x.close()
    return n


class Http:
    def __init__(self, *extra, tls=None):
        self.port = freeport()
        args = [HIBR, MCP, "serve", "http", "--tools", TOOLS, "--listen", "127.0.0.1:%d" % self.port,
                "--tokens", TOK, "--cap", "2", "--max-body", "4096", "--origin", "https://ok.example"] + list(extra)
        if tls:
            args += ["--tls", tls[0], tls[1]]
        self.err = open(os.path.join(TMP, "http.%d.err" % self.port), "w+")
        self.p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self.err, env=ENV)
        STARTED.append(self.p)
        self.ctx = None
        if tls:
            self.ctx = ssl.create_default_context(cafile=tls[0])
        end = time.time() + 10 * SLOW
        while time.time() < end:
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                break
            except OSError:
                time.sleep(0.05)

    def req(self, method, body=None, tok="tok-act", sid=None, extra=None, raw=None):
        if self.ctx:
            c = http.client.HTTPSConnection("localhost", self.port, context=self.ctx, timeout=30 * SLOW)
        else:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30 * SLOW)
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": "2025-11-25"}
        if tok:
            h["Authorization"] = "Bearer " + tok
        if sid:
            h["Mcp-Session-Id"] = sid
        if extra:
            h.update(extra)
        data = raw if raw is not None else (json.dumps(body) if body is not None else None)
        c.request(method, "/mcp", body=data, headers=h)
        r = c.getresponse()
        b = r.read().decode()
        hd = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        return r.status, hd, b

    def init(self, tok="tok-act"):
        st, hd, b = self.req("POST", INIT, tok=tok)
        return st, hd.get("mcp-session-id"), b

    def stop(self):
        self.p.send_signal(signal.SIGTERM)
        try:
            self.p.wait(10 * SLOW)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self.err.seek(0)
        e = self.err.read()
        ERRS.append(e)
        return e


def sse(b):
    return [json.loads(l[5:]) for l in b.splitlines() if l.startswith("data:")]


h = Http()
h.err.flush()
start = open(h.err.name).read()
check("HTTP: at start the log names the loose and all.* token files, and only those",
      "token file read.loose is mode 644" in start and "token file all.root: the role all" in start
      and "token file act." not in start and "token file read.rev" not in start
      and "no usable token" not in start, start)
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 0, "method": "server/discover"}, extra={"MCP-Protocol-Version": "2026-07-28"})
check("HTTP: server/discover is a 200 carrying -32601, before any session",
      st == 200 and json.loads(b)["error"]["code"] == -32601, (st, b))
check("HTTP: no token is 401 with WWW-Authenticate: Bearer",
      h.req("POST", INIT, tok=None)[0] == 401 and h.req("POST", INIT, tok=None)[1].get("www-authenticate") == "Bearer")
check("HTTP: a wrong token is 401", h.req("POST", INIT, tok="nope")[0] == 401)
check("HTTP: a token in a file others can read is refused", h.req("POST", INIT, tok="tok-loose")[0] == 401)
check("HTTP: a token file for the role all is refused (all is stdio's)", h.req("POST", INIT, tok="tok-all")[0] == 401)
st, sid, b = h.init()
check("HTTP: initialize mints a 32-hex Mcp-Session-Id", st == 200 and sid and len(sid) == 32
      and json.loads(b)["result"]["protocolVersion"] == "2025-11-25", (st, sid, b[:100]))
pretty = '{\n  "jsonrpc": "2.0",\n  "id": 40,\n  "method": "tools/call",\n  "params": {\n    "name": "pick",\n    "arguments": {"colour": "red"}\n  }\n}\n'
st, hd, b = h.req("POST", raw=pretty, sid=sid)
check("HTTP: a call whose body is indented over several lines reaches its session whole",
      sse(b) and text(sse(b)[-1]) == "red/none", (st, b[:300]))
kc = http.client.HTTPConnection("127.0.0.1", h.port, timeout=30 * SLOW)
kh = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
      "Authorization": "Bearer tok-act", "Mcp-Session-Id": sid}
got = []
for rid in ("é漢 \"q\"", 41):
    kc.request("POST", "/mcp", body=json.dumps({"jsonrpc": "2.0", "id": rid, "method": "ping"}, ensure_ascii=False).encode(), headers=kh)
    r = kc.getresponse()
    try:
        got.append(json.loads(r.read().decode()).get("id"))
    except Exception as e:
        got.append(repr(e))
kc.close()
check("HTTP: a body and an answer holding non-ASCII are counted in bytes, so the next request on the connection is read",
      got == ["é漢 \"q\"", 41], got)
st, rsid, b = h.init("tok-read")
lst = lambda tok, sid: [t["name"] for t in json.loads(h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, tok=tok, sid=sid)[2])["result"]["tools"]]
check("HTTP: tools/list is scoped by role", lst("tok-act", sid) == ["add", "pick", "slow", "pic", "data", "fail", "noisy", "hide"]
      and lst("tok-read", rsid) == ["add", "pic", "data", "fail", "noisy"])
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "slow", "arguments": {"n": 1}}}, tok="tok-read", sid=rsid)
check("HTTP: a role cannot call a tool not offered to it (-32602)", sse(b) and sse(b)[0]["error"]["code"] == -32602, b)
check("HTTP: a session belongs to its token: another token's id is 404",
      h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, tok="tok-read", sid=sid)[0] == 404)
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "add", "arguments": {"a": 40, "b": 2}}}, sid=sid)
ev = sse(b)
check("HTTP: a call answers as an event stream with the result, and its handler sees the token's name",
      st == 200 and hd.get("content-type") == "text/event-stream" and ev
      and ev[-1]["result"]["content"][0]["text"] == "42 call=1 role=act token=disp client=suite", (st, hd, b[:300]))
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "slow", "arguments": {"n": 3}, "_meta": {"progressToken": 9}}}, sid=sid)
ev = sse(b)
check("HTTP: progress arrives in the stream before the result",
      [e.get("method") for e in ev] == ["notifications/progress"] * 3 + [None]
      and ev[0]["params"]["progressToken"] == 9 and ev[-1]["result"]["content"][0]["text"] == "counted 3", ev)
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 30, "method": "tools/call", "params": {"name": "x\nmcp: call time=0 role=act token=forged session=0 tool=add ms=0 result=ok"}}, sid=sid)
check("HTTP: an undeclared tool's name cannot write a line of its own into the audit", sse(b) and sse(b)[0]["error"]["code"] == -32602)
# two requests on one kept connection, and two sessions answering at once
kc = http.client.HTTPConnection("127.0.0.1", h.port, timeout=30 * SLOW)
kh = {"Authorization": "Bearer tok-act", "Mcp-Session-Id": sid, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
got = []
for i in (31, 32):
    kc.request("POST", "/mcp", body=json.dumps({"jsonrpc": "2.0", "id": i, "method": "ping"}), headers=kh)
    rr = kc.getresponse()
    got.append(json.loads(rr.read()).get("id"))
kc.close()
check("HTTP: two requests on one kept connection are both answered", got == [31, 32], got)
st, sid2, _ = h.init()
res = {}
def longcall():
    res["a"] = h.req("POST", {"jsonrpc": "2.0", "id": 33, "method": "tools/call", "params": {"name": "slow", "arguments": {"n": 20}}}, sid=sid)[2]
th = threading.Thread(target=longcall)
th.start()
time.sleep(0.5)
t0 = time.time()
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 34, "method": "tools/call", "params": {"name": "add", "arguments": {"a": 1, "b": 2}}}, sid=sid2)
quick = time.time() - t0
th.join()
check("HTTP: one session's call answers while another session's call runs",
      sse(b) and sse(b)[-1]["result"]["content"][0]["text"].startswith("3 ") and quick < 1.0 * SLOW
      and "counted 20" in res.get("a", ""), (quick, b[-200:]))
check("HTTP: a request after initialize with no session id is 400",
      h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"})[0] == 400)
check("HTTP: an unknown session id is 404",
      h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid="0" * 32)[0] == 404)
check("HTTP: an Origin not allowed is 403, an allowed one is served",
      h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid=sid, extra={"Origin": "http://evil"})[0] == 403
      and h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid=sid, extra={"Origin": "https://ok.example"})[0] == 200)
check("HTTP: a body over --max-body is 413", h.req("POST", raw="x" * 5000, sid=sid)[0] == 413)
check("HTTP: an unknown MCP-Protocol-Version is 400",
      h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid=sid, extra={"MCP-Protocol-Version": "1999-01-01"})[0] == 400)
check("HTTP: a body that is not JSON is 400 with -32700",
      (lambda r: r[0] == 400 and json.loads(r[2])["error"]["code"] == -32700)(h.req("POST", raw="{x", sid=sid)))
check("HTTP: a notification is 202", h.req("POST", {"jsonrpc": "2.0", "method": "notifications/initialized"}, sid=sid)[0] == 202)
check("HTTP: GET is 405 (no server stream in v1)", h.req("GET", sid=sid)[0] == 405)
TWO = []
st, ca, _ = h.init("tok-cap")
st, cb, _ = h.init("tok-cap")
st, cx, _ = h.init("tok-cap")
USE = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "add", "arguments": {"a": 1, "b": 2}}}
fresh = [h.req("POST", USE, tok="tok-cap", sid=x)[0] for x in (ca, cb)]
check("HTTP: at --cap a session that has had no call yet is not closed for room: the next initialize is 429, "
      "and the client that was just given one still has it",
      st == 429 and not cx and fresh == [200, 200], (st, cx, fresh))
time.sleep(1.1)
h.req("POST", USE, tok="tok-cap", sid=cb)
time.sleep(1.1)
st, cc, _ = h.init("tok-cap")
check("HTTP: at --cap the token's least recently used idle session is closed to make room",
      st == 200 and cc and h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, tok="tok-cap", sid=ca)[0] == 404
      and h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, tok="tok-cap", sid=cb)[0] == 200, (st, cc))
busy = [threading.Thread(target=h.req, args=("POST", {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "slow", "arguments": {"n": 30}}}),
                         kwargs={"tok": "tok-cap", "sid": x}) for x in (cb, cc)]
[t.start() for t in busy]
time.sleep(1)
check("HTTP: with every session of the token in a call, the next initialize is 429; another token is unaffected",
      h.init("tok-cap")[0] == 429 and (lambda r: r[0] == 200 and TWO.append(r[1]))(h.init("tok-two")) is None and TWO)
[t.join() for t in busy]
# a cancel while a call streams, from a second connection
c = http.client.HTTPConnection("127.0.0.1", h.port, timeout=30 * SLOW)
c.request("POST", "/mcp", body=json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "slow", "arguments": {"n": 50}, "_meta": {"progressToken": 1}}}),
          headers={"Authorization": "Bearer tok-act", "Mcp-Session-Id": sid, "Content-Type": "application/json"})
r = c.getresponse()
first = r.fp.readline()
t0 = time.time()
st2 = h.req("POST", {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 6}}, sid=sid)[0]
rest = r.read().decode()
c.close()
check("HTTP: a cancel on another connection ends a streaming call with no result",
      st2 == 202 and first.startswith(b"event:") and '"id":6' not in rest and time.time() - t0 < 4 * SLOW, (st2, rest[-200:]))
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "add", "arguments": {"a": 1, "b": 1}}}, sid=sid)
check("... and the session's next call is answered", sse(b) and "2 call=2 role=act" in sse(b)[-1]["result"]["content"][0]["text"], b)
check("HTTP: DELETE ends a session; its id is then 404",
      h.req("DELETE", tok="tok-read", sid=rsid)[0] == 200 and (time.sleep(0.5) or h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, tok="tok-read", sid=rsid)[0]) == 404)
# counted before the file goes: the owner's own tick closes a revoked
# token's session too, and may do so before the request below
n0 = len(sessions())
os.unlink(os.path.join(TOK, "act.two"))
st = h.req("POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"}, tok="tok-two", sid=TWO[0] if TWO else None)[0]
n1 = gone_to(n0 - 1)
check("HTTP: deleting a token file revokes it: the next request is 401, and its session closes within the owner's poll",
      st == 401 and n1 == n0 - 1, (st, n0, n1))
n = len(sessions())
err = h.stop()
time.sleep(0.5)
check("HTTP: TERM stops the server, closing every session with its close hook",
      h.p.returncode == 0 and "mcp: stopped" in err and err.count("hook close") >= n - 1 and sessions() == [],
      (h.p.returncode, n, sessions(), err[-400:]))
check("HTTP: the loose token file is named once, at start", err.count("read.loose") == 1, err[:300])
check("HTTP: the audit carries role and token name",
      "role=act token=disp" in err and "role=read token=rev" in err and "result=refused" in err, err[-600:])
check("HTTP: the forged audit line never appeared", "token=forged" not in err and "tool=- ms=" in err, err[-600:])

# a session outlives a server that is killed outright by no more than its watch
h = Http()
st, sid, b = h.init()
h.p.kill()
h.p.wait()
end = time.time() + 40 * SLOW
while sessions() and time.time() < end:
    time.sleep(0.5)
check("a session whose server was killed closes itself within its watch", sessions() == [], sessions())

# a session started again after a timeout is still its client's, and can
# still be closed for room: at the cap, both restarted, a third gets one
h = Http("--call-timeout", "1")
ids = [h.init(tok="tok-cap")[1] for _ in range(2)]
for x in ids:
    h.req("POST", {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "hide"}}, tok="tok-cap", sid=x)
st3 = h.init(tok="tok-cap")[0]
check("HTTP: sessions started again after a timeout can still be closed for room: a third initialize at the cap gets one",
      all(ids) and st3 == 200, (ids, st3))
h.stop()

# four initialize at once on one token: the owner settles them one at a time
h = Http()
res = []
ths = [threading.Thread(target=lambda: res.append(h.init(tok="tok-cap")[0])) for _ in range(4)]
for t in ths:
    t.start()
for t in ths:
    t.join()
n = gone_to(2)
check("HTTP: four initialize at once never take a token past its cap, and none fails: each gets a session or 429",
      len(res) == 4 and set(res) <= {200, 429} and res.count(200) >= 2 and n == 2, (res, n))
h.stop()

# TLS
key, crt, other = (os.path.join(TMP, x) for x in ("k.pem", "c.pem", "o.pem"))
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt, "-days", "2",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], capture_output=True)
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", other + ".key", "-out", other,
                "-days", "2", "-subj", "/CN=other"], capture_output=True)
open(os.path.join(TOK, "act.two"), "w").write("tok-two\n")
os.chmod(os.path.join(TOK, "act.two"), 0o600)
h = Http(tls=(crt, key))
st, sid, b = h.init()
check("TLS: initialize over --tls", st == 200 and sid, (st, b[:200]))
st, hd, b = h.req("POST", {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "pic"}}, sid=sid)
c = sse(b)[-1]["result"]["content"] if sse(b) else [{}]
check("TLS: a 2.3 MB image arrives whole", base64.b64decode(c[0].get("data", "")) == PICBYTES, (st, b[:200]))
try:
    x = http.client.HTTPSConnection("localhost", h.port, context=ssl.create_default_context(cafile=other), timeout=10)
    x.request("POST", "/mcp", body="{}")
    x.getresponse()
    bad = "answered"
except ssl.SSLError:
    bad = "refused"
check("TLS: a client that does not trust the certificate is refused", bad == "refused", bad)
x = socket.create_connection(("127.0.0.1", h.port), 10)
x.sendall(b"POST /mcp HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}")
try:
    got = x.recv(100)
except OSError:
    got = b""
x.close()
check("TLS: plain HTTP to the TLS port gets no HTTP answer", not got.startswith(b"HTTP"), got)
err = h.stop()
check("TLS: TERM stops the server and closes its session", "mcp: stopped" in err and "hook close" in err
      and sessions() == [], (h.p.returncode, err[-400:]))

rc = subprocess.run([HIBR, MCP, "serve", "http", "--tools", TOOLS, "--listen", "127.0.0.1:1", "--tokens", TOK,
                     "--tls", os.path.join(TMP, "missing.pem"), key], capture_output=True, env=ENV, timeout=20)
check("TLS: a certificate that cannot be read stops the server at start, saying why",
      rc.returncode != 0 and b"missing.pem" in rc.stderr, rc.stderr[-300:])
r = subprocess.run([HIBR, MCP, "tools", "--tools", TOOLS, "--role", "read"], capture_output=True, env=ENV, timeout=20)
check("mcp tools prints tools/list for a role", r.returncode == 0
      and [t["name"] for t in json.loads(r.stdout)["tools"]] == ["add", "pic", "data", "fail", "noisy"], r.stdout[:200])
bad = os.path.join(TMP, "bad.hibr")
open(bad, "w").write('mcp_server x 1\nmcp_tool add t --description d\nmcp_tool add t --description d\n')
r = subprocess.run([HIBR, MCP, "tools", "--tools", bad], capture_output=True, env=ENV, timeout=20)
check("a tool declared twice is refused at start", r.returncode == 2 and b"declared twice" in r.stderr, r.stderr)
open(bad, "w").write('mcp_tool add t --description d\n')
r = subprocess.run([HIBR, MCP, "tools", "--tools", bad], capture_output=True, env=ENV, timeout=20)
check("a tools file without mcp_server is refused at start", r.returncode == 2 and b"mcp_server" in r.stderr, r.stderr)
open(bad, "w").write('mcp_server x 1\nmcp_tool t h --description d\nmcp_arg t n integer --default ten\n')
r = subprocess.run([HIBR, MCP, "tools", "--tools", bad], capture_output=True, env=ENV, timeout=20)
check("a default not of its argument's type is refused at start", r.returncode == 2 and b"not of type integer" in r.stderr, r.stderr)

# read, not run: every command word mcp names literally is one of its own
# functions or a builtin (a module's included); a call through a variable --
# a tools file's hook, the writer handed to a forwarder -- names none
r = subprocess.run([HIBR, "-c", r'''
need inspect; need sys; need bytes
r := inspect calls "$1" -j
for i in "${!r[calls][@]}"; do
	case ${r[calls][$i][resolution]} in
	function | builtin | module*) ;;
	*) [ -z "${r[calls][$i][name]}" ] || printf '%s:%s\n' "${r[calls][$i][span][line]-?}" "${r[calls][$i][name]}" ;;
	esac
done
''', "calls", MCP], capture_output=True, env=ENV, timeout=60)
check("mcp names no program: inspect resolves every literal command word to a function or a builtin",
      r.returncode == 0 and r.stdout.strip() == b"", (r.returncode, r.stdout[:400], r.stderr[:300]))
check("no server ran a program outside hibr: PATH was empty and nothing was 'command not found'",
      len(ERRS) > 5 and not any("command not found" in e for e in ERRS), [e[-300:] for e in ERRS if "command not found" in e])
for p in STARTED:
    if p.poll() is None:
        p.kill()
print("\n%d passed, %d failed" % (N[0] - len(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
