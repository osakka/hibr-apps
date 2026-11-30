#!/usr/bin/env python3
"""forgesync 2.0.1 against a stand-in Gitea (1.25's API, the fields read from
its own swagger, never from memory): branch protection, collaborators and
labels, declared, dry-run, applied, changed, left alone and removed.
    python3 tests/forgesync.py [path/to/forgesync.hibr]
Every endpoint it does not know answers 404 and is logged, so nothing is
accepted unconditionally."""
import json, os, subprocess, sys, tempfile, threading, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
FS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "bundles", "cli", "forgesync.hibr")
HIBR = os.environ.get("HIBR", "hibr")
TOKEN = "t0ken"
FAILS = []
N = [0]


def check(what, ok, detail=None):
    N[0] += 1
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)
        if detail is not None:
            print("     ", detail)


class Forge:
    def __init__(self):
        self.decl = {}
        self.repos = {"myorg/tools": {"name": "tools", "full_name": "myorg/tools", "description": "",
                                      "website": "", "private": False, "default_branch": "main"}}
        self.orgs = {"myorg": {"username": "myorg", "full_name": "", "description": "", "visibility": "public"}}
        self.prot = {}      # repo -> {branch: dict}
        self.collab = {}    # repo -> {user: perm}
        self.labels = {}    # repo -> {id: dict}
        self.nextid = 1
        self.writes = []
        self.unknown = []

    def canpush(self, repo, names):
        """As Gitea does: a name that cannot write to the repository -- not
        its owner, nor a collaborator with write or admin -- is dropped
        from a push allowlist, silently."""
        cs = self.collab.get(repo, {})
        return sorted(n for n in names if n == "osakka" or cs.get(n) in ("write", "admin"))


F = Forge()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body=None):
        b = b"" if body is None else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def route(self, method):
        if self.headers.get("Authorization") != "token " + TOKEN:
            return self.send(401, {"message": "no token"})
        path = self.path.split("?")[0]
        q = dict(kv.split("=", 1) for kv in self.path.split("?")[1].split("&")) if "?" in self.path else {}
        page = int(q.get("page", "1"))
        p = path[len("/api/v1"):]
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/raw/(.+)", p)
        if m and method == "GET":
            return self.send(200, F.decl)
        m = re.fullmatch(r"/orgs/([^/]+)", p)
        if m:
            o = F.orgs.get(m.group(1))
            if method == "GET":
                return self.send(200, o) if o else self.send(404, {})
            if method == "PATCH" and o:
                F.writes.append((method, p))
                o.update(self.body())
                return self.send(200, o)
        if p == "/orgs" and method == "GET":
            return self.send(200, list(F.orgs.values()) if page == 1 else [])
        if p == "/repos/search" and method == "GET":
            return self.send(200, {"data": list(F.repos.values()) if page == 1 else []})
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)", p)
        if m and method == "GET":
            r = F.repos.get(m.group(1))
            return self.send(200, r) if r else self.send(404, {})
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/push_mirrors", p)
        if m and method == "GET":
            return self.send(200, [] if page == 1 else [])
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/branch_protections(?:/([^/]+))?", p)
        if m:
            repo, br = m.group(1), m.group(2)
            pr = F.prot.setdefault(repo, {})
            if method == "GET" and br:
                return self.send(200, pr[br]) if br in pr else self.send(404, {})
            if method == "POST" and not br:
                b = self.body()
                F.writes.append((method, p))
                if "rule_name" not in b or not isinstance(b.get("push_whitelist_usernames"), list):
                    return self.send(422, {"message": "bad body"})
                b["push_whitelist_usernames"] = F.canpush(repo, b["push_whitelist_usernames"])
                pr[b["rule_name"]] = b
                return self.send(201, b)
            if method == "PATCH" and br in pr:
                F.writes.append((method, p))
                b = self.body()
                if "push_whitelist_usernames" in b:
                    b["push_whitelist_usernames"] = F.canpush(repo, b["push_whitelist_usernames"])
                pr[br].update(b)
                return self.send(200, pr[br])
            if method == "DELETE" and br in pr:
                F.writes.append((method, p))
                del pr[br]
                return self.send(204)
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/collaborators/([^/]+)(/permission)?", p)
        if m:
            repo, u, perm = m.groups()
            cs = F.collab.setdefault(repo, {})
            if method == "GET" and perm:
                return self.send(200, {"permission": cs[u]}) if u in cs else self.send(404, {})
            if method == "GET":
                return self.send(204) if u in cs else self.send(404, {})
            if method == "PUT":
                b = self.body()
                F.writes.append((method, p))
                if b.get("permission") not in ("read", "write", "admin"):
                    return self.send(422, {"message": "bad permission"})
                cs[u] = b["permission"]
                return self.send(204)
            if method == "DELETE" and u in cs:
                F.writes.append((method, p))
                del cs[u]
                return self.send(204)
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/labels(?:/(\d+))?", p)
        if m:
            repo, lid = m.group(1), m.group(2)
            ls = F.labels.setdefault(repo, {})
            if method == "GET" and not lid:
                return self.send(200, list(ls.values()) if page == 1 else [])
            if method == "POST" and not lid:
                b = self.body()
                F.writes.append((method, p))
                if not re.fullmatch(r"#[0-9a-f]{6}", b.get("color", "")):
                    return self.send(422, {"message": "bad colour"})
                b["id"] = F.nextid
                F.nextid += 1
                ls[b["id"]] = b
                return self.send(201, b)
            if lid and int(lid) in ls:
                if method == "PATCH":
                    F.writes.append((method, p))
                    ls[int(lid)].update(self.body())
                    return self.send(200, ls[int(lid)])
                if method == "DELETE":
                    F.writes.append((method, p))
                    del ls[int(lid)]
                    return self.send(204)
        F.unknown.append((method, self.path))
        return self.send(404, {"message": "unknown"})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PATCH(self):
        self.route("PATCH")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
D = tempfile.mkdtemp(prefix="fs-")
tok = os.path.join(D, "token")
open(tok, "w").write(TOKEN + "\n")
os.chmod(tok, 0o600)
ENV = dict(os.environ, FORGESYNC_API="http://127.0.0.1:%d/api/v1" % srv.server_port,
           FORGESYNC_SOURCE="myorg/config:forge.json", FORGESYNC_TOKEN_FILE=tok,
           HOME=D, XDG_CONFIG_HOME=os.path.join(D, "c"), XDG_STATE_HOME=os.path.join(D, "s"))


def run(*args):
    r = subprocess.run([HIBR, FS] + list(args), env=ENV, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stderr


def decl(repo):
    F.decl = {"orgs": {"myorg": {"full_name": "", "description": "", "visibility": "public"}},
              "repos": {"myorg/tools": repo}}


BASE = {"description": "", "website": "", "private": False, "default_branch": "main"}
LABELS = {"agent:ready": {"color": "#0E8A16", "description": "Ready for an agent"},
          "agent:blocked": {"color": "#b60205", "description": "Waiting on something"}}
decl(dict(BASE, protect={"main": {"push": ["osakka", "worker"], "approvals": 1}},
          collaborators={"worker": "write"}, labels=LABELS))
F.labels["myorg/tools"] = {99: {"id": 99, "name": "bug", "color": "#d73a4a", "description": ""}}
F.nextid = 100

st, err = run("--dry-run", "--once")
check("a dry run says each change it would make and makes none",
      F.writes == [] and "would: protected myorg/tools main" in err and
      "would: collaborator worker on myorg/tools: none -> write" in err and
      "would: added label agent:ready" in err, (F.writes, err))

st, err = run("--once")
pm = F.prot.get("myorg/tools", {}).get("main", {})
check("main is protected: pushes by osakka and the worker added on the same pass, "
      "one approval, admins not exempt",
      sorted(pm.get("push_whitelist_usernames") or []) == ["osakka", "worker"] and pm.get("enable_push_whitelist") is True
      and pm.get("required_approvals") == 1 and pm.get("block_admin_merge_override") is True, (pm, err))
check("the worker is a collaborator with write", F.collab.get("myorg/tools") == {"worker": "write"}, err)
names = {l["name"]: l for l in F.labels["myorg/tools"].values()}
check("the labels are made, colour in lower case with its #, and the description",
      names.get("agent:ready", {}).get("color") == "#0e8a16" and
      names.get("agent:blocked", {}).get("description") == "Waiting on something", names)
check("a label the file does not name is reported and left alone",
      "bug" in names and "undeclared label bug on myorg/tools (left alone)" in err, err)
check("no endpoint it called was unknown to a 1.25 forge", F.unknown == [], F.unknown)

F.writes.clear()
st, err = run("--once")
check("a second pass changes nothing", F.writes == [] and "pass done: 0 change(s)" in err, (F.writes, err))

decl(dict(BASE, protect={"main": {"push": ["osakka", "release"], "approvals": 2, "admins_bypass": True}},
          collaborators={"worker": "read", "gone": "absent", "release": "write"},
          labels={"agent:ready": {"color": "#00ff00", "description": "Ready"},
                  "agent:blocked": {"absent": True}}))
F.collab["myorg/tools"]["gone"] = "write"
st, err = run("--once")
pm = F.prot["myorg/tools"]["main"]
check("a changed protection is updated in place: two pushers, two approvals, admins may bypass",
      sorted(pm["push_whitelist_usernames"]) == ["osakka", "release"] and pm["required_approvals"] == 2
      and pm["block_admin_merge_override"] is False, pm)
check("a collaborator's permission changes, and one marked absent is removed",
      F.collab["myorg/tools"] == {"worker": "read", "release": "write"}, F.collab)
names = {l["name"]: l for l in F.labels["myorg/tools"].values()}
check("a label changes in place, and one marked absent is removed",
      names["agent:ready"]["color"] == "#00ff00" and "agent:blocked" not in names, names)

decl(dict(BASE, protect={"main": {"absent": True}}))
st, err = run("--once")
check("a protection marked absent is removed; collaborators and labels not named are left",
      "main" not in F.prot["myorg/tools"] and F.collab["myorg/tools"] == {"worker": "read", "release": "write"}, (F.prot, err))
check("no line ever shows the token", TOKEN not in err, err)

# A name the forge drops from the allowlist -- one with no write access, as
# the forge does -- is said as a problem, from what the forge kept.
decl(dict(BASE, protect={"main": {"push": ["osakka", "nobody-here"]}}))
st, err = run("--once")
check("a pusher the forge drops is reported, from what the forge kept",
      "the forge keeps pushes by osakka of nobody-here osakka" in err, err)
# Declared in another order than the forge answers -- the forge sorts --
# it is the same set: no change, no problem, pass after pass.
F.collab["myorg/tools"]["zed"] = "write"
decl(dict(BASE, protect={"main": {"push": ["zed", "osakka"]}}))
run("--once")
F.writes.clear()
st, err = run("--once")
check("a protection the forge holds in its own order is the same set: no change, no problem",
      F.writes == [] and "pass done: 0 change(s), 0 problem(s)" in err, (F.writes, err))

srv.shutdown()
print("\n%d passed, %d failed" % (N[0] - len(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
