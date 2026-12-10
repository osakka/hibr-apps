#!/usr/bin/env python3
"""cli/vml-collector against a stand-in Cix API, VictoriaMetrics and VictoriaLogs.

    python3 -I tests/vml.py [path-to-hibr]

One server plays all three: the Cix reads answer from fixtures shaped as
Cix's own docs/api/openapi.yaml says (Image, PkgDrift, PkgBadVersions, the
rebuild queue), and the two pushes are kept. A VML_ONCE=1 run then prints
what the collector sent. Checks hibr-apps#9: the category label, "" for a
container with none; the build and package series exactly; and a 403 on
/v1/pkg/drift said once and every other series still there.
"""
import http.server, json, os, re, shutil, subprocess, sys, tempfile, threading

HERE = os.path.dirname(os.path.abspath(__file__))
COLL = os.path.join(HERE, "..", "bundles", "cli", "vml-collector.hibr")
HIBR = sys.argv[1] if len(sys.argv) > 1 else shutil.which("hibr") or "/usr/bin/hibr"

FIX = {
    "/v1/system/stats": {"cpu": {"load1": 0.5}},
    "/v1/containers?include_internal=1": {"containers": [
        {"name": "dns", "status": "running", "ready": True, "paused": False,
         "image": "unbound", "image_version": "v7", "category": "network/core"},
        {"name": "old", "status": "stopped", "ready": False, "paused": False,
         "image": "web", "image_version": "v2"},
        {"name": "cache", "status": "running", "ready": True, "paused": False,
         "image": "redis", "image_version": None, "category": None}]},
    "/v1/containers/dns/stats": {"mem": {"rss": 100}},
    "/v1/containers/old/stats": {"mem": {"rss": 0}},
    "/v1/containers/cache/stats": {"mem": {"rss": 5}},
    "/v1/volumes": {"volumes": []},
    "/v1/storage": {"storage": []},
    "/v1/system/logs?tail=2000": [],
    "/v1/pkg/rebuilds": {"queued": ["web"], "depth": 1, "capacity": 64},
    "/v1/pkg/drift": {"installed": 139, "behind": 3, "packages": [
        {"name": "curl", "image": "web", "installed_version": "8.1", "available_version": "8.2"},
        {"name": "zlib", "image": "web", "installed_version": "1.2", "available_version": "1.3"},
        {"name": "ldns", "image": "unbound", "installed_version": "1.8", "available_version": "1.9"}]},
    "/v1/pkg/bad-versions": {"bad_versions": [
        {"package": "nginx", "version": "1.27", "image": "web", "container": "old",
         "from": "v1", "to": "v2", "reason": "crash-loop", "at": 1765000000}]},
    "/v1/images": {"images": [{"name": "unbound"}, {"name": "web"}]},
    "/v1/images/unbound": {"name": "unbound", "manifest": [], "current_version": "v7",
                           "versions": [{"version": "v6", "created_at": 1764000000},
                                        {"version": "v7", "created_at": 1765100000}]},
    "/v1/images/web": {"name": "web", "manifest": [], "current_version": "v2",
                       "versions": [{"version": "v1", "created_at": 1763000000},
                                    {"version": "v2", "created_at": 1765200000},
                                    {"version": "v3", "created_at": 1765300000}]},
}
DENY = set()
PUSHED = []
SEEN = []


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        SEEN.append(self.path)
        if self.headers.get("Authorization") != "Basic dTpw":
            return self.reply(401, '{"error":"unauthorized"}')
        if self.path in DENY:
            return self.reply(403, '{"error":"forbidden"}')
        if self.path not in FIX:
            return self.reply(404, '{"error":"no such read"}')
        self.reply(200, json.dumps(FIX[self.path]))

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode()
        if self.path.startswith("/api/v1/import/prometheus"):
            PUSHED.extend(l for l in body.split("\n") if l)
        self.reply(204 if self.path.startswith("/api") else 200, "")


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % srv.server_address[1]

passed = failed = 0


def check(what, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("ok   " + what)
    else:
        failed += 1
        print("FAIL " + what)
        if detail:
            print("     %r" % (detail,))


def run():
    PUSHED.clear()
    SEEN.clear()
    d = tempfile.mkdtemp(prefix="vml-")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": d, "CIX_API": URL, "CIX_AUTH": "u:p",
           "VM_URL": URL, "VL_URL": URL, "VML_ONCE": "1"}
    if os.environ.get("HIBR_MODPATH"):
        env["HIBR_MODPATH"] = os.environ["HIBR_MODPATH"]
    r = subprocess.run([HIBR, COLL], env=env, capture_output=True, text=True, timeout=120)
    shutil.rmtree(d, True)
    return r


BUILD = {
    "cix_pkg_rebuilds_depth 1",
    "cix_pkg_rebuilds_capacity 64",
    "cix_pkg_drift_installed 139",
    "cix_pkg_drift_behind 3",
    'cix_pkg_drift_behind_by_image{image="web"} 2',
    'cix_pkg_drift_behind_by_image{image="unbound"} 1',
    "cix_pkg_bad_versions 1",
    'cix_image_versions{image="unbound"} 2',
    'cix_image_current_built_seconds{image="unbound"} 1765100000',
    'cix_image_versions{image="web"} 3',
    'cix_image_current_built_seconds{image="web"} 1765200000',
}

r = run()
got = set(PUSHED)
check("one pass runs and exits 0", r.returncode == 0, r.stderr[-800:])
check("cix_container_info carries the container's category",
      'cix_container_info{container="dns",status="running",image="unbound",image_version="v7",category="network/core"} 1' in got,
      [l for l in PUSHED if l.startswith("cix_container_info")])
check("a container with no category field has category=\"\"",
      'cix_container_info{container="old",status="stopped",image="web",image_version="v2",category=""} 1' in got,
      [l for l in PUSHED if l.startswith("cix_container_info")])
check("a null category, or any null label, is \"\" and never the text null",
      'cix_container_info{container="cache",status="running",image="redis",image_version="",category=""} 1' in got,
      [l for l in PUSHED if l.startswith("cix_container_info")])
check("the build and package series are exactly what the reads say",
      {l for l in PUSHED if l.startswith(("cix_pkg_", "cix_image_"))} == BUILD,
      sorted({l for l in PUSHED if l.startswith(("cix_pkg_", "cix_image_"))} ^ BUILD))
check("each image is read once on its own", SEEN.count("/v1/images/web") == 1 and SEEN.count("/v1/images/unbound") == 1, SEEN)
check("the other series are still there", "cix_container_running{container=\"dns\"} 1" in got
      and "cix_host_cpu_load1 0.5" in got, sorted(got)[:20])

DENY.add("/v1/pkg/drift")
r = run()
got = set(PUSHED)
check("a 403 on /v1/pkg/drift still exits 0", r.returncode == 0, r.stderr[-800:])
check("and leaves every other build series", BUILD - {l for l in BUILD if l.startswith("cix_pkg_drift")} <= got,
      sorted(BUILD - got))
check("and no drift series", not [l for l in PUSHED if l.startswith("cix_pkg_drift")])
check("and the container and host series", "cix_container_running{container=\"dns\"} 1" in got
      and "cix_host_cpu_load1 0.5" in got)
check("the failure is said, once", r.stderr.count("/pkg/drift") == 1, r.stderr)

srv.shutdown()
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
