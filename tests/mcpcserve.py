#!/usr/bin/env python3
# The mcpc library (bundles/lib/mcpc.hibr), the client a script sources, as a
# script sees it: against the catalogue's own mcp server (bundles/cli/mcp.hibr)
# for everything a working server does, and against a stand-in written from
# MCP 2025-11-25's Streamable HTTP transport for the shapes hibr's server never
# sends -- a call answered as plain JSON, an event whose data is several lines,
# a server that keeps no session, a stream that ends without an answer, a 500.
# Every script runs with PATH empty: the library names no program.
#
#   HIBR=/path/to/hibr python3 tests/mcpcserve.py [mcpc.hibr [mcp.hibr]]
import http.server, json, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "bundles", "lib", "mcpc.hibr"))
MCP = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "..", "bundles", "cli", "mcp.hibr"))
HIBR = os.environ.get("HIBR", "hibr")
HIBR = os.path.abspath(shutil.which(HIBR) or HIBR)
SLOW = 4 if os.environ.get("ASAN_OPTIONS") else 1
FAILS = []
N = [0]
TMP = tempfile.mkdtemp(prefix="mcpcserve.")
ENV = dict(os.environ, HOME=TMP, XDG_CONFIG_HOME=TMP + "/c", XDG_STATE_HOME=TMP + "/s",
           XDG_DATA_HOME=TMP + "/d", TMPDIR=TMP, MCPC=LIB, PATH="/nonexistent")
ENV.pop("HIBR_TLS_CAFILE", None)
STARTED = []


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
            print("     ", str(detail)[:700])


def hb(script, timeout=60, env=None):
    """A script with the library sourced; its status, stdout and stderr."""
    r = subprocess.run([HIBR, "-c", '. "$MCPC" || exit 9\n' + script], capture_output=True,
                       env=env or ENV, timeout=timeout * SLOW)
    return r.returncode, r.stdout.decode(), r.stderr.decode()


def freeport():
    x = socket.socket()
    x.bind(("127.0.0.1", 0))
    n = x.getsockname()[1]
    x.close()
    return n


def tokfile(name, val, mode=0o600):
    f = os.path.join(TMP, name)
    open(f, "w").write(val + "\n")
    os.chmod(f, mode)
    return f


# --- the real server

TOOLS = os.path.join(TMP, "tools.hibr")
open(TOOLS, "w").write(r'''
mcp_server suite 1.0.0
mcp_tool echo t_echo --description "Say a text back"
mcp_arg echo text string --required
mcp_tool add t_add --description "Add two numbers"
mcp_arg add a integer --required
mcp_arg add b integer --required
mcp_tool data t_data --description "Structured content"
mcp_tool fail t_fail --description "Says it failed"
mcp_tool slow t_slow --description "Counts tenths until cancelled"
mcp_arg slow n integer --required
fn t_echo() { mcp_text "${MCP_ARGS["text"]}"; mcp_text "second"; }
fn t_add() { mcp_text "$(( MCP_ARGS["a"] + MCP_ARGS["b"] ))"; }
fn t_data() { mcp_json '{"n":2.50,"ok":true,"list":[],"s":"x y"}'; }
fn t_fail() { mcp_error "it went wrong"; }
fn t_slow() {
	local i
	for ((i = 1; i <= MCP_ARGS["n"]; i++)); do
		mcp_cancelled && { echo "saw cancel" >&2; return 0; }
		sleepms 100
	done
	mcp_text "counted"
}
''')
TOK = os.path.join(TMP, "tokens")
os.mkdir(TOK, 0o700)
for name, val in (("read.one", "tok-one"), ("read.cap", "tok-cap")):
    f = os.path.join(TOK, name)
    open(f, "w").write(val + "\n")
    os.chmod(f, 0o600)
ONE = tokfile("one", "tok-one")
CAP = tokfile("cap", "tok-cap")
BAD = tokfile("bad", "tok-nobody")
LOOSE = tokfile("loose", "tok-one", 0o644)
TWO = tokfile("twolines", "tok-one\nmore")


class Mcp:
    def __init__(self, *extra, tls=None):
        self.port = freeport()
        args = [HIBR, MCP, "serve", "http", "--tools", TOOLS, "--listen", "127.0.0.1:%d" % self.port,
                "--tokens", TOK, "--cap", "1"] + list(extra)
        if tls:
            args += ["--tls", tls[0], tls[1]]
        self.err = open(os.path.join(TMP, "mcp.%d.err" % self.port), "w+")
        self.p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self.err, env=ENV)
        STARTED.append(self.p)
        self.url = "%s://%s:%d/mcp" % ("https" if tls else "http", "localhost" if tls else "127.0.0.1", self.port)
        end = time.time() + 10 * SLOW
        while time.time() < end:
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                break
            except OSError:
                time.sleep(0.05)

    def log(self):
        self.err.flush()
        self.err.seek(0)
        return self.err.read()

    def stop(self):
        self.p.send_signal(signal.SIGTERM)
        try:
            self.p.wait(10 * SLOW)
        except subprocess.TimeoutExpired:
            self.p.kill()
        return self.log()


m = Mcp()
U = m.url

st, out, err = hb(r'''
h := mcpc_open "$1" -t "$2" -n suite || { echo "open $? $MCPC_ERR"; exit 1; }
r := mcpc_call "$h" add '{"a":2,"b":3}'
echo "call=$? text=${r["content"][0]["text"]} iserr=${r["isError"]}"
t := mcpc_text "$h" echo '{"text":"hello"}'
echo "text=$? [$t]"
l := mcpc_tools "$h"
n=; for i in "${!l["tools"][@]}"; do n+=${l["tools"][$i]["name"]},; done
echo "tools=$? $n"
d := mcpc_call "$h" data
echo "data=$? $(json emit d["structuredContent"] 2>/dev/null || json get d .structuredContent)"
mcpc_close "$h"; echo "close=$?"
mcpc_call "$h" add '{"a":1,"b":1}'; echo "after-close=$? $MCPC_ERR"
'''.replace('"$1"', '"%s"' % U).replace('"$2"', '"%s"' % ONE))
check("open, call: the tool's result binds as a map, status 0", "call=0 text=5 iserr=false" in out, (st, out, err))
check("mcpc_text joins the text items", "text=0 [hello\nsecond]" in out, (out, err))
check("mcpc_tools lists the server's tools", "tools=0" in out and "echo," in out and "slow," in out, (out, err))
check("structured content keeps its JSON types (2.50, true, [])",
      '"n":2.50' in out and '"ok":true' in out and '"list":[]' in out, (out, err))
check("close ends the session and forgets the handle; a call on it is a usage mistake, 1",
      "close=0" in out and "after-close=1" in out and "not an open handle" in out, (out, err))
check("with PATH empty, nothing reached for a program", "command not found" not in err, err[-400:])

st, out, err = hb('''
h := mcpc_open "%s" -t "%s" || exit 1
r := mcpc_call "$h" fail; echo "fail=$? iserr=${r["isError"]} [${r["content"][0]["text"]}]"
r := mcpc_call "$h" nosuch; echo "nosuch=$? bound=[${r}${r["content"]+c}] [$MCPC_ERR]"
r := mcpc_call "$h" add '[1,2]'; echo "array=$? [$MCPC_ERR]"
r := mcpc_call "$h" add '{"a":'; echo "broken=$? [$MCPC_ERR]"
r := mcpc_call "$h" add '{"a":"x","b":1}'; echo "badtype=$? iserr=${r["isError"]-}[$MCPC_ERR]"
t := mcpc_text "$h" echo '{"text":"عربي ✓ \\" \\\\ tab\\there"}'; echo "uni=$? [$t]"
mcpc_close "$h"
''' % (U, ONE))
check("a tool that says it failed: status 0 and isError true, its words in the content",
      "fail=0 iserr=true [it went wrong]" in out, (out, err))
check("an unknown tool: 2, did not run, nothing bound, the server's reason said",
      "nosuch=2 bound=[]" in out and "nosuch" in out.split("nosuch=2", 1)[1].split("\n")[0], out)
check("arguments that are not a JSON object are refused before sending: 2",
      "array=2" in out and "nothing was sent" in out and "broken=2" in out, out)
check("arguments the tool's schema refuses: an answer, either an error or isError, never 0 with nothing",
      ("badtype=2" in out) or ("badtype=0 iserr=true" in out), out)
check("text with Arabic, a tick, a quote, a backslash and a tab goes there and back unchanged",
      'uni=0 [عربي ✓ " \\ tab\there\nsecond]' in out, (out, err))

st, out, err = hb('''
h := mcpc_open "%s" -t "%s"; echo "badtok=$? [$MCPC_ERR] [${h-}]"
h := mcpc_open "%s" -t "%s"; echo "loose=$? [$MCPC_ERR]"
h := mcpc_open "%s" -t "%s"; echo "twolines=$? [$MCPC_ERR]"
h := mcpc_open "%s" -t /nonexistent/tok; echo "missing=$? [$MCPC_ERR]"
h := mcpc_open "ftp://x/" ; echo "scheme=$? [$MCPC_ERR]"
h := mcpc_open "%s" -q; echo "flag=$? [$MCPC_ERR]"
h := mcpc_open "%s" -t "%s" -w 0; echo "wait=$? [$MCPC_ERR]"
''' % (U, BAD, U, LOOSE, U, TWO, U, U, U, ONE))
check("a token the server refuses: open answers 2, 401 said, no handle", "badtok=2" in out and "401" in out and "[]\n" in out, out)
check("a token file others can read is refused before anything is sent: 1, its mode said",
      "loose=1" in out and "644" in out, out)
check("a token file of more than one line is refused", "twolines=1" in out, out)
check("a missing token file, a non-http address, an unknown flag and a bad wait are usage mistakes, 1",
      all(x in out for x in ("missing=1", "scheme=1", "flag=1", "wait=1")), out)
check("the token is never printed, in any of those", "tok-one" not in out + err and "tok-nobody" not in out + err, out + err)

# 404: the server drops the session (its own DELETE, as an eviction or a
# restart would), and the handle says so, once, then refuses without sending
st, out, err = hb('''
h := mcpc_open "%s" -t "%s" || exit 1
sid=${MCPC["$h"]["sid"]}
x := fetch delete "%s" -H "Authorization: Bearer tok-one" -H "Mcp-Session-Id: $sid"
r := mcpc_call "$h" add '{"a":1,"b":1}'; echo "gone=$? [$MCPC_ERR]"
r := mcpc_call "$h" add '{"a":1,"b":1}'; echo "again=$? [$MCPC_ERR]"
mcpc_close "$h"; echo "close=$?"
h2 := mcpc_open "%s" -t "%s"; echo "reopen=$?"
r := mcpc_call "$h2" add '{"a":1,"b":1}'; echo "fresh=$? ${r["content"][0]["text"]}"
mcpc_close "$h2"
''' % (U, ONE, U, U, ONE))
check("a session the server dropped: 2, said to be gone, and the library does not open another by itself",
      "gone=2" in out and "session is gone" in out and "again=2" in out, out)
check("closing a lost handle forgets it without asking the server; the caller opens a new one and it works",
      "close=0" in out and "reopen=0" in out and "fresh=0 2" in out, out)

st, out, err = hb('''
set -e
strict
fn run() {
	local h r
	h := mcpc_open "%s" -t "%s" || echo "e401=$?"
	h := mcpc_open "%s" -t "%s"
	local sid=${MCPC["$h"]["sid"]} x
	x := fetch delete "%s" -H "Authorization: Bearer tok-one" -H "Mcp-Session-Id: $sid"
	r := mcpc_call "$h" add '{"a":1,"b":1}' || echo "e404=$?"
	mcpc_close "$h"
	echo "goes on"
}
run
''' % (U, BAD, U, ONE, U))
check("under set -e and strict: a refused token and a lost session come back to the caller",
      "e401=2" in out and "e404=2" in out and "goes on" in out, (out, err))

# timeout: no answer in -w seconds is 3, may have run, and the server is told
# to stop, so the session is not left busy
st, out, err = hb('''
h := mcpc_open "%s" -t "%s" -w 1 || exit 1
r := mcpc_call "$h" slow '{"n":40}'; echo "slow=$? bound=[${r}${r["content"]+c}] [$MCPC_ERR]"
r := mcpc_call "$h" add '{"a":4,"b":4}'; echo "next=$? ${r["content"][0]["text"]-}"
mcpc_close "$h"
''' % (U, ONE), timeout=90)
time.sleep(0.5)
check("no answer in time: 3, may have run, nothing bound", "slow=3 bound=[]" in out and "may have run" in out, (out, err))
check("and the server was told to stop it (it saw the cancel)", "saw cancel" in m.log(), m.log()[-500:])
check("the same handle goes on to the next call", "next=0 8" in out, out)

# 429: the token's one session is busy in another process
st, out, err = hb('''
h := mcpc_open "%s" -t "%s" || exit 1
( r := mcpc_call "$h" slow '{"n":25}'; echo "bg=$?" ) &
sleepms 700
h2 := mcpc_open "%s" -t "%s"; echo "second=$? [$MCPC_ERR]"
wait
''' % (U, CAP, U, CAP), timeout=90)
check("a token at its cap with its session busy: open answers 2, 429 said", "second=2" in out and "429" in out, (out, err))
check("and the busy call in the other process still answers", "bg=0" in out, out)
m.stop()

# TLS: a private CA given to one handle with -c, and refused without it
key, crt = os.path.join(TMP, "k.pem"), os.path.join(TMP, "c.pem")
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt, "-days", "2",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], capture_output=True)
s = Mcp(tls=(crt, key))
st, out, err = hb('''
h := mcpc_open "%s" -t "%s"; echo "untrusted=$? [$MCPC_ERR]"
h := mcpc_open "%s" -t "%s" -c "%s" || { echo "trusted=$? $MCPC_ERR"; exit 1; }
r := mcpc_call "$h" add '{"a":20,"b":22}'; echo "tls=$? ${r["content"][0]["text"]}"
mcpc_close "$h"; echo "close=$?"
echo "env=[${HIBR_TLS_CAFILE-unset}]"
h2 := mcpc_open "%s" -t "%s"; echo "after=$? [$MCPC_ERR]"
''' % (s.url, ONE, s.url, ONE, crt, s.url, ONE))
check("TLS: a server whose certificate is not trusted is not reached: 2", "untrusted=2" in out, out)
check("TLS: -c CAFILE trusts a private CA for that handle: open, call and close work", "tls=0 42" in out and "close=0" in out, (out, err))
check("TLS: -c does not leak into the script's own environment", "env=[unset]" in out, out)
check("TLS: a second handle without -c, to the same server in the same process, is still refused",
      "after=2" in out, out)
s.stop()

# --- the stand-in, for what hibr's server never sends
SEEN = []
MODE = {"m": "json"}


class Stand(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", hdr=None):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        for k, v in (hdr or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def do_DELETE(self):
        SEEN.append(("DELETE", dict(self.headers), None))
        self.send(405 if MODE["m"] == "nosession" else 200, "")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        q = json.loads(self.rfile.read(n))
        SEEN.append(("POST", dict(self.headers), q))
        mode = MODE["m"]
        if q.get("method") == "initialize" and mode == "init404":
            return self.send(404, "no such path", "text/plain")
        if q.get("method") == "initialize":
            hdr = {} if mode == "nosession" else {"Mcp-Session-Id": "s-1"}
            if mode == "initerr":
                return self.send(200, json.dumps({"jsonrpc": "2.0", "id": q["id"], "error": {"code": -32602, "message": "unsupported version"}}))
            return self.send(200, json.dumps({"jsonrpc": "2.0", "id": q["id"], "result": {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "stand"}}}), hdr=hdr)
        if mode == "init404":
            return self.send(404, "no such path", "text/plain")
        if "id" not in q:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        res = {"jsonrpc": "2.0", "id": q["id"], "result": {"content": [{"type": "text", "text": "from " + mode}], "isError": False}}
        if mode in ("json", "nosession"):
            return self.send(200, json.dumps(res))
        if mode == "multiline":
            note = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progressToken": 1, "progress": 1}}
            other = {"jsonrpc": "2.0", "id": 999, "result": {"content": [{"type": "text", "text": "not mine"}]}}
            body = json.dumps(res, indent=1)
            ev = "event: message\ndata: " + json.dumps(note) + "\n\n" + "id: 7\ndata: " + json.dumps(other) + "\n\n" + \
                 "\n".join("data: " + l for l in body.split("\n")) + "\n\n"
            return self.send(200, ev, "text/event-stream")
        if mode == "noanswer":
            note = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progressToken": 1, "progress": 1}}
            return self.send(200, "data: " + json.dumps(note) + "\n\n", "text/event-stream")
        if mode == "sleep":
            time.sleep(3)
            return self.send(200, json.dumps(res))
        if mode == "500":
            return self.send(500, "boom", "text/plain")
        if mode == "rpcerr":
            return self.send(200, json.dumps({"jsonrpc": "2.0", "id": q["id"], "error": {"code": -32603, "message": "inner trouble"}}))


port = freeport()
srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Stand)
threading.Thread(target=srv.serve_forever, daemon=True).start()
SU = "http://127.0.0.1:%d/mcp" % port


def stand(mode, script):
    MODE["m"] = mode
    del SEEN[:]
    return hb(script.replace("@U", SU).replace("@T", ONE))


st, out, err = stand("json", '''
h := mcpc_open "@U" -t "@T" || { echo "open $MCPC_ERR"; exit 1; }
t := mcpc_text "$h" x; echo "json=$? [$t]"
mcpc_close "$h"; echo "close=$?"
''')
check("a call answered as plain JSON rather than a stream", "json=0 [from json]" in out, (out, err))
posts = [s for s in SEEN if s[0] == "POST"]
later = [s[1] for s in posts[1:]]
check("after initialize every request carries the session id, the token and the version the server chose",
      later and all(h.get("Mcp-Session-Id") == "s-1" and h.get("Authorization") == "Bearer tok-one"
                    and h.get("MCP-Protocol-Version") == "2025-06-18" for h in later), [s[1] for s in posts])
check("initialize itself carries no session id; notifications/initialized follows it",
      len(posts) > 1 and "Mcp-Session-Id" not in posts[0][1] and posts[1][2].get("method") == "notifications/initialized", posts[:2])
check("close is a DELETE with the session id", any(s[0] == "DELETE" and s[1].get("Mcp-Session-Id") == "s-1" for s in SEEN), SEEN[-1:])

st, out, err = stand("multiline", '''
h := mcpc_open "@U" -t "@T" || exit 1
t := mcpc_text "$h" x; echo "ml=$? [$t]"
''')
check("an event whose data spans lines, after a notification and another request's answer, is read as ours",
      "ml=0 [from multiline]" in out, (out, err))

st, out, err = stand("nosession", '''
h := mcpc_open "@U" -t "@T" || exit 1
t := mcpc_text "$h" x; echo "ns=$? [$t]"
mcpc_close "$h"; echo "close=$?"
''')
check("a server that keeps no session: calls work and no session header is invented",
      "ns=0 [from nosession]" in out and all("Mcp-Session-Id" not in s[1] for s in SEEN), (out, SEEN))
check("and close sends no DELETE for a session that never was", "close=0" in out and not any(s[0] == "DELETE" for s in SEEN), SEEN)

st, out, err = stand("noanswer", '''
h := mcpc_open "@U" -t "@T" || exit 1
r := mcpc_call "$h" x; echo "na=$? bound=[${r}${r["content"]+c}] [$MCPC_ERR]"
''')
check("a stream that ends without our answer: 3, may have run", "na=3 bound=[]" in out and "may have run" in out, out)
check("and the server is told the request is cancelled",
      any(s[2] and s[2].get("method") == "notifications/cancelled" for s in SEEN), [s[2] for s in SEEN])

st, out, err = stand("500", '''
h := mcpc_open "@U" -t "@T" || exit 1
r := mcpc_call "$h" x; echo "e500=$? [$MCPC_ERR]"
''')
check("a server error on a call: 3, may have run -- never called refused", "e500=3" in out and "may have run" in out, out)

st, out, err = stand("rpcerr", '''
h := mcpc_open "@U" -t "@T" || exit 1
r := mcpc_call "$h" x; echo "rpc=$? [$MCPC_ERR]"
''')
check("a JSON-RPC error answered: 2, its message and code said", "rpc=2" in out and "inner trouble (-32603)" in out, out)

st, out, err = stand("initerr", '''
h := mcpc_open "@U" -t "@T"; echo "ie=$? [$MCPC_ERR] [${h-}]"
''')
check("initialize answered with an error: open 2, no handle", "ie=2" in out and "unsupported version" in out and "[]\n" in out, out)

st, out, err = stand("sleep", '''
h := mcpc_open "@U" -t "@T" -w 1 || exit 1
r := mcpc_call "$h" x; echo "sl=$? [$MCPC_ERR]"
''')
time.sleep(3.5)
calls = [s for s in SEEN if s[2] and s[2].get("method") == "tools/call"]
check("a call with no answer in time: 3, may have run", "sl=3" in out and "may have run" in out, out)
check("and it was sent once, never again by the library or by fetch's own retry", len(calls) == 1, [c[2] for c in calls])

st, out, err = stand("init404", '''
h := mcpc_open "@U" -t "@T"; echo "i404=$? [$MCPC_ERR]"
''')
check("a 404 at initialize says the address answers nothing there, not that a session went",
      "i404=2" in out and "session is gone" not in out and "404" in out, out)

# a caller under set -e and strict, from inside a function: a failure the
# caller tests returns to it, and nothing the library sets is refused
st, out, err = stand("rpcerr", '''
set -e
strict
fn run() {
	local h r t
	h := mcpc_open "@U" -t "@T" || { echo "open failed"; return 1; }
	r := mcpc_call "$h" x || echo "call=$? tested"
	t := mcpc_text "$h" x || echo "text=$? tested"
	r := mcpc_call "$h" x '[1]' || echo "args=$? tested"
	h := mcpc_open "ftp://x" || echo "usage=$? tested"
	echo "still running"
}
run
echo "end"
''')
check("under set -e and strict, inside a function: every failure the caller tests comes back to it",
      all(x in out for x in ("call=2 tested", "text=2 tested", "args=2 tested", "usage=1 tested", "still running", "end")) and "refused" not in err,
      (out, err))
st, out, err = stand("json", '''
set -e
strict
fn run() {
	local h t
	h := mcpc_open "@U" -t "@T"
	t := mcpc_text "$h" x
	echo "got [$t]"
	mcpc_close "$h"
	echo "closed"
}
run
''')
check("and the paths that succeed run through under set -e and strict", "got [from json]" in out and "closed" in out and not err.strip(), (out, err))

seen = []
for mode in ("500", "sleep", "noanswer"):
    st, out, err = stand(mode, '''
set -e
strict
fn run() {
	local h r
	h := mcpc_open "@U" -t "@T" -w 1
	r := mcpc_call "$h" x || echo "st=$?"
	echo "goes on"
}
run
''')
    seen.append((mode, out.strip(), err.strip()))
check("under set -e and strict: a 500, a timeout and a stream with no answer each come back as 3",
      all(o == "st=3\ngoes on" and not e for _, o, e in seen), seen)
time.sleep(3)

st, out, err = stand("json", '''
for i in 1 2; do . "$MCPC"; done; echo "twice=$?"
h := mcpc_open "@U" -t "@T"; echo "h=$h"
''')
check("sourcing the library twice is harmless (MCPC_LIBDONE)", "twice=0" in out and "h=1" in out, (out, err))
srv.shutdown()

# read, not run: every literal command word is a function or a builtin
r = subprocess.run([HIBR, "-c", r'''
need inspect; need fetch; need sys
r := inspect calls "$1" -j
for i in "${!r[calls][@]}"; do
	case ${r[calls][$i][resolution]} in
	function | builtin | module*) ;;
	*) [ -z "${r[calls][$i][name]}" ] || printf '%s:%s\n' "${r[calls][$i][span][line]-?}" "${r[calls][$i][name]}" ;;
	esac
done
''', "calls", LIB], capture_output=True, env=ENV, timeout=60)
check("mcpc names no program: inspect resolves every literal command word to a function or a builtin",
      r.returncode == 0 and r.stdout.strip() == b"", (r.returncode, r.stdout[:400], r.stderr[:300]))

print("\n%d passed, %d failed" % (N[0] - len(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
