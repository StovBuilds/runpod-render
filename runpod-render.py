#!/usr/bin/env python3
"""runpod-render: rent a RunPod CPU pod, run one job on it, delete it. by StovBuilds. MIT licence.

  runpod-render.py run <jobdir> [--pull REL ...] [options] -- <command ...>
  runpod-render.py list [--all]
  runpod-render.py cleanup

`run` creates a CPU pod, waits for SSH, rsyncs <jobdir> to /work/<name> on the pod, runs <command> there (output
streams live), rsyncs each --pull path back into <jobdir>, then DELETES the pod and confirms it is gone (DELETE, then
GET must answer 404). Deletion happens in a finally block, on SIGINT/SIGTERM, and when --max-runtime expires.

Options for `run`:
  --pull REL         path inside the job dir to copy back (repeatable), lands at <jobdir>/REL
  --setup CMD        shell command run once on the pod before the job (e.g. "apt-get install -y -qq ffmpeg")
  --vcpu N           vCPUs (default 32; env RUNPOD_RENDER_VCPU)
  --image IMAGE      container image (default mcr.microsoft.com/playwright:v1.63.0-noble; env RUNPOD_RENDER_IMAGE)
  --disk GB          container disk (default 40)
  --pubkey FILE      public key to authorise (default ~/.ssh/id_ed25519.pub)
  --max-runtime SEC  hard limit for the whole run, pod deleted when it hits (default 3600)
  --ssh-timeout SEC  wait this long for SSH per pod, then delete it and try a fresh one, max 3 pods (default 420)
  --stock-timeout SEC  keep retrying when no CPU stock (default 600)

The API key comes from the RUNPOD_API_KEY environment variable only. It is never read from a file or printed.
Pods are named "runpod-render-<timestamp>"; `list` and `cleanup` only ever touch pods with that prefix.
"""
import atexit, json, os, shlex, signal, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request

API = os.environ.get("RUNPOD_API_URL", "https://api.runpod.io/v2").rstrip("/")
PREFIX = "runpod-render-"
DASHBOARD = "https://www.runpod.io/console/pods"
FLAVORS = ["cpu3c", "cpu5c", "cpu3g", "cpu5g"]
DEFAULT_IMAGE = "mcr.microsoft.com/playwright:v1.63.0-noble"
SSH_OPTS = ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
            "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=20", "-o", "BatchMode=yes"]

LIVE = {}   # pod id -> True for every pod this process created and has not confirmed deleted


def say(*a):
    print("[runpod-render]", time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


def key():
    k = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not k:
        sys.exit("RUNPOD_API_KEY is not set. Create a key in the RunPod console and export it in your shell.")
    return k


def _api(method, path, body=None):
    req = urllib.request.Request(
        API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + key(), "Content-Type": "application/json",
                 "User-Agent": "runpod-render/1.0"})  # Cloudflare rejects the default Python UA
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().strip()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode(errors="replace")[:300]


def api(method, path, body=None):
    """GET/DELETE retry on network errors, 5xx and 429. POST is sent once: a blind retry could start a second billed pod."""
    tries = 1 if method == "POST" else 3
    for n in range(tries):
        try:
            st, j = _api(method, path, body)
            if (st >= 500 or st == 429) and n < tries - 1:
                time.sleep(5 * 3 ** n)
                continue
            return st, j
        except (urllib.error.URLError, OSError) as e:
            if n == tries - 1:
                return 0, f"network error: {e}"
            time.sleep(5 * 3 ** n)


def delete_pod(pid):
    """Delete and confirm: DELETE, then GET must answer 404. Loud warning if it cannot be confirmed."""
    for _ in range(6):
        api("DELETE", f"/pods/{pid}")
        st, _ = api("GET", f"/pods/{pid}")
        if st == 404:
            LIVE.pop(pid, None)
            say(f"pod {pid} deleted (confirmed)")
            return True
        time.sleep(3)
    print("\n" + "!" * 70 + f"\nWARNING: could not confirm pod {pid} is deleted. It may still be billing.\n"
          f"Check and delete it by hand: {DASHBOARD}\n" + "!" * 70 + "\n", file=sys.stderr, flush=True)
    return False


def cleanup_live():
    for pid in list(LIVE):
        delete_pod(pid)


def list_pods():
    pods, cursor = [], None
    for _ in range(50):
        st, j = api("GET", "/pods" + (f"?cursor={urllib.parse.quote(cursor)}" if cursor else ""))
        page = j.get("pods") if st == 200 and isinstance(j, dict) else (j if st == 200 and isinstance(j, list) else None)
        if not isinstance(page, list):
            sys.exit(f"could not list pods: HTTP {st} {str(j)[:200]}")
        pods += page
        pg = (j.get("pagination") or {}) if isinstance(j, dict) else {}
        cursor = pg.get("nextCursor") if pg.get("hasNextPage") else None
        if not cursor:
            break
    return pods


def create_pod(args, pubkey, deadline):
    """Try each CPU flavour in order; if nothing is in stock, wait and retry until the stock timeout."""
    start = ("export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq openssh-server rsync >/dev/null; "
             "mkdir -p /root/.ssh /run/sshd; echo \"$PUBLIC_KEY\" > /root/.ssh/authorized_keys; "
             "chmod 600 /root/.ssh/authorized_keys; /usr/sbin/sshd; sleep infinity")
    t0 = time.time()
    while True:
        for flavor in FLAVORS:
            body = {"name": f"{PREFIX}{int(time.time())}", "cloud": "SECURE", "image": args.image, "disk": args.disk,
                    "ports": ["22/tcp"], "env": {"PUBLIC_KEY": pubkey}, "entrypoint": ["/bin/bash", "-c"], "cmd": [start],
                    "cpu": {"id": flavor, "vcpuCount": args.vcpu}}
            st, p = api("POST", "/pods", body)
            if st in (200, 201) and isinstance(p, dict) and p.get("id"):
                LIVE[p["id"]] = True
                return p
            if st in (400, 401, 403, 422):
                sys.exit(f"RunPod refused the create request (HTTP {st}): {str(p)[:300]}")
        if time.time() - t0 > args.stock_timeout or time.time() > deadline:
            sys.exit(f"no CPU stock after {args.stock_timeout}s")
        say("no CPU stock; retrying in 30s")
        time.sleep(30)


def ssh_target(p):
    """Direct TCP SSH endpoint: v2 gives ssh.direct {host, port}; older shapes give publicIp + portMappings."""
    d = (p.get("ssh") or {}).get("direct") or {}
    if d.get("host") and d.get("port"):
        return d["host"], int(d["port"])
    pm = p.get("portMappings") or {}
    if p.get("publicIp") and pm.get("22"):
        return p["publicIp"], int(pm["22"])
    return None, None


def wait_ssh(pid, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st, p = api("GET", f"/pods/{pid}")
        host, port = ssh_target(p if isinstance(p, dict) else {})
        if host:
            r = subprocess.run(["ssh", "-p", str(port), *SSH_OPTS, f"root@{host}", "true"], capture_output=True)
            if r.returncode == 0:
                return host, port
        time.sleep(8)
    return None, None


def cost_per_hour(p):
    for k in ("cost", "costPerHr"):
        try:
            if p.get(k):
                return float(p[k])
        except (TypeError, ValueError):
            pass
    return 0.0


def rsync(host, port, *a):
    r = subprocess.run(["rsync", "-a", "-e", "ssh -p %d %s" % (port, " ".join(SSH_OPTS)), *a], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"rsync failed: {r.stderr.strip()[-300:]}")


def cmd_run(args):
    job = os.path.abspath(args.jobdir)
    if not os.path.isdir(job):
        sys.exit(f"job dir not found: {job}")
    if not args.command:
        sys.exit("no command given. Usage: runpod-render.py run <jobdir> [--pull REL] -- <command ...>")
    key()
    pubkey = open(os.path.expanduser(args.pubkey)).read().strip()
    remote = "/work/" + os.path.basename(job)
    deadline = time.time() + args.max_runtime
    T = {}
    t_start = time.time()
    rc = 1
    pod, cost_hr, t_created = None, 0.0, None

    def on_signal(signum, frame):
        say(f"signal {signum}: deleting pod and exiting")
        cleanup_live()
        os._exit(130)
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
        signal.signal(s, on_signal)
    signal.alarm(args.max_runtime)
    atexit.register(cleanup_live)

    try:
        for attempt in range(1, 4):
            pod = create_pod(args, pubkey, deadline)
            t_created = time.time()
            cost_hr = cost_per_hour(pod)
            say(f"pod {pod['id']} created, ${cost_hr:.2f}/h (try {attempt}/3), waiting for SSH")
            host, port = wait_ssh(pod["id"], args.ssh_timeout)
            if host:
                break
            say(f"no SSH after {args.ssh_timeout}s; deleting {pod['id']} and trying a fresh pod")
            delete_pod(pod["id"])
            pod = None
        if not pod:
            sys.exit("no pod came up with SSH in 3 tries")
        T["pod up"] = time.time() - t_start
        say(f"ssh ready {host}:{port}")

        sshbase = ["ssh", "-p", str(port), *SSH_OPTS, f"root@{host}"]
        if args.setup:
            t = time.time()
            r = subprocess.run(sshbase + [args.setup])
            if r.returncode:
                raise RuntimeError(f"--setup failed (rc {r.returncode})")
            T["setup"] = time.time() - t

        t = time.time()
        subprocess.run(sshbase + [f"mkdir -p {shlex.quote(remote)}"], check=True)
        rsync(host, port, "--delete", f"{job}/", f"root@{host}:{remote}/")
        T["push"] = time.time() - t

        t = time.time()
        inner = f"cd {shlex.quote(remote)} && " + " ".join(shlex.quote(c) for c in args.command)
        rc = subprocess.run(sshbase + [inner]).returncode          # output streams straight to this terminal
        T["run"] = time.time() - t
        say(f"command exited rc={rc}")

        t = time.time()
        for rel in args.pull:
            rel = rel.strip("/")
            dest = os.path.dirname(os.path.join(job, rel))
            os.makedirs(dest, exist_ok=True)
            try:
                rsync(host, port, f"root@{host}:{remote}/{rel}", dest + "/")
            except RuntimeError as e:
                say(f"pull {rel}: {e}")
                rc = rc or 1
        T["pull"] = time.time() - t
    finally:
        signal.alarm(0)
        deleted = True
        for pid in list(LIVE):
            deleted = delete_pod(pid) and deleted
        if t_created:
            hours = (time.time() - t_created) / 3600
            T["total"] = time.time() - t_start
            print("\n--- timing ---", file=sys.stderr)
            for k in ("pod up", "setup", "push", "run", "pull", "total"):
                if k in T:
                    print(f"{k:>7}: {T[k]:6.1f}s", file=sys.stderr)
            print(f"   cost: ${hours * cost_hr:.3f}  ({hours * 60:.1f} min of pod time at ${cost_hr:.2f}/h, billed by the second; pod {'deleted' if deleted else 'NOT CONFIRMED DELETED'})",
                  file=sys.stderr, flush=True)
    sys.exit(rc)


def mine():
    return [p for p in list_pods() if str(p.get("name", "")).startswith(PREFIX)]


def cmd_list(args):
    pods = list_pods() if args.all else mine()
    if not pods:
        print(f"no {'' if args.all else PREFIX + ' '}pods")
        return
    for p in pods:
        print(f"{p.get('id')}  {p.get('name')}  {p.get('status') or p.get('desiredStatus')}  ${cost_per_hour(p):.2f}/h  {p.get('createdAt', '')}")


def cmd_cleanup(args):
    pods = mine()
    if not pods:
        print(f"no {PREFIX} pods to delete")
        return
    bad = [p["id"] for p in pods if not delete_pod(p["id"])]
    sys.exit(1 if bad else 0)


def parse(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sub, rest = argv[0], argv[1:]
    if sub == "list":
        return type("A", (), {"cmd": "list", "all": "--all" in rest})
    if sub == "cleanup":
        return type("A", (), {"cmd": "cleanup"})
    if sub != "run":
        sys.exit(__doc__)
    cmd = []
    if "--" in rest:
        i = rest.index("--")
        rest, cmd = rest[:i], rest[i + 1:]
    a = type("A", (), {})()
    a.cmd, a.command, a.pull, a.setup, a.jobdir = "run", cmd, [], None, None
    a.vcpu = int(os.environ.get("RUNPOD_RENDER_VCPU", "32"))
    a.image = os.environ.get("RUNPOD_RENDER_IMAGE", DEFAULT_IMAGE)
    a.disk, a.pubkey, a.max_runtime, a.ssh_timeout, a.stock_timeout = 40, "~/.ssh/id_ed25519.pub", 3600, 420, 600
    types = {"--vcpu": ("vcpu", int), "--image": ("image", str), "--disk": ("disk", int), "--pubkey": ("pubkey", str),
             "--max-runtime": ("max_runtime", int), "--ssh-timeout": ("ssh_timeout", int),
             "--stock-timeout": ("stock_timeout", int), "--setup": ("setup", str)}
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "--pull" and i + 1 < len(rest):
            a.pull.append(rest[i + 1]); i += 2
        elif t in types and i + 1 < len(rest):
            n, f = types[t]; setattr(a, n, f(rest[i + 1])); i += 2
        elif not t.startswith("--") and a.jobdir is None:
            a.jobdir = t; i += 1
        else:
            sys.exit(f"unknown argument: {t}")
    if a.jobdir is None:
        sys.exit("missing <jobdir>")
    return a


if __name__ == "__main__":
    args = parse(sys.argv[1:])
    {"run": cmd_run, "list": cmd_list, "cleanup": cmd_cleanup}[args.cmd](args)
