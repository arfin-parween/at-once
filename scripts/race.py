#!/usr/bin/env python3
"""Send the same request N times at the same instant and check a rule that must always hold.

  python race.py --url http://127.0.0.1:{port}/redeem --json '{"code": "WELCOME10", "user": "u{i}"}' \\
      --serve "python server.py --port {port}" --setup "python seed.py" --check "python check.py coupon" \\
      [-n 20] [--trials 10] [--max-success 1]

  python race.py --py mymodule:withdraw --args '{"account": "a1", "amount": 30}' --setup ... --check ...
  python race.py --cmd "python cli.py reserve seat-12 --user u{i}" --setup ... --check ...

For each trial: run --setup (reset the data), fire N requests released together, run --check (exit 0 if the
rule holds). HTTP requests are sent on pre-opened connections, all but the last byte first, then the last
bytes together, so they reach the server within a millisecond. Before the concurrent trials it sends the
same N requests one after another: if that already breaks the rule, it's a logic bug, not a race.

{i} in the URL, JSON, args or command is replaced by the request number (0..N-1); {port} by a free port
(used by --serve, which starts your server once and stops it at the end).

Exit status: 0 if the rule held in every trial, 1 if it broke, 2 on a setup problem.
"""
import argparse
import importlib
import json
import os
import re
import shlex
import socket
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from http.client import HTTPResponse


def fill(s, i, port):
    return s.replace("{i}", str(i)).replace("{port}", str(port))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def run_shell(cmd, timeout, **kw):
    """Like subprocess.run(cmd, shell=True), but a timeout also ends the program, not only the shell that started it."""
    kw.setdefault("stdout", subprocess.PIPE)
    kw.setdefault("stderr", subprocess.PIPE)
    p = subprocess.Popen(cmd, shell=True, stdin=subprocess.DEVNULL, start_new_session=True, **kw)
    try:
        out, err = p.communicate(timeout=timeout)
    except BaseException as e:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        out, err = p.communicate()
        if isinstance(e, subprocess.TimeoutExpired):
            raise subprocess.TimeoutExpired(cmd, timeout, out, err) from None
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def run(cmd, timeout=120):
    p = run_shell(cmd, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


# ------------------------------------------------------------------ ways to fire one request

class Http:
    def __init__(self, a, ports):
        self.a, self.ports = a, ports

    def prepare(self, i):
        a = self.a
        port = self.ports[i % len(self.ports)]  # several instances: spread like a load balancer
        url = urllib.parse.urlsplit(fill(a.url, i, port))
        body = fill(a.json, i, port).encode() if a.json is not None else (
            fill(a.data, i, port).encode() if a.data is not None else b"")
        method = a.method or ("POST" if body else "GET")
        path = (url.path or "/") + (("?" + url.query) if url.query else "")
        head = [f"{method} {path} HTTP/1.1", f"Host: {url.netloc}", "Connection: close",
                f"Content-Length: {len(body)}"]
        if a.json is not None:
            head.append("Content-Type: application/json")
        head += [fill(h, i, port) for h in a.header]
        raw = ("\r\n".join(head) + "\r\n\r\n").encode() + body
        sock = socket.create_connection((url.hostname, url.port or 80), timeout=a.timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(raw[:-1])  # everything but the last byte: the server waits for it
        return sock, raw[-1:]

    def fire(self, prepared):
        sock, last = prepared
        try:
            sock.sendall(last)
            resp = HTTPResponse(sock)
            resp.begin()
            body = resp.read(2000).decode("utf-8", "replace")
            return 200 <= resp.status < 300, f"{resp.status}", body
        finally:
            sock.close()


class Py:
    def __init__(self, a, port):
        mod, _, fn = a.py.partition(":")
        sys.path.insert(0, os.getcwd())
        self.fn = getattr(importlib.import_module(mod), fn)
        self.a, self.port = a, port

    def prepare(self, i):
        return json.loads(fill(self.a.args or "{}", i, self.port))

    def fire(self, kwargs):
        try:
            r = self.fn(**kwargs)
            ok = r is not False and r is not None if self.a.falsy_fails else True
            return ok, "returned" if ok else "refused", repr(r)[:200]
        except Exception as e:
            return False, type(e).__name__, str(e)[:200]


class Cmd:
    def __init__(self, a, port):
        self.a, self.port = a, port

    def prepare(self, i):
        return fill(self.a.cmd, i, self.port)

    def fire(self, cmd):
        p = run_shell(cmd, text=True, timeout=self.a.timeout)
        return p.returncode == 0, f"exit {p.returncode}", (p.stdout + p.stderr).strip()[:200]


def fire_all(way, n, together):
    """Fire n requests, all released at once (together) or one after another."""
    results = [None] * n
    if not together:
        for i in range(n):
            try:
                results[i] = way.fire(way.prepare(i))
            except Exception as e:
                results[i] = (False, "error", f"{type(e).__name__}: {e}")
        return results, 0.0
    prepared = [None] * n
    for i in range(n):
        try:
            prepared[i] = way.prepare(i)
        except Exception as e:
            results[i] = (False, "error", f"{type(e).__name__}: {e}")
    gate = threading.Barrier(sum(p is not None for p in prepared) + 1)
    started = [0.0] * n

    def worker(i):
        gate.wait()
        started[i] = time.perf_counter()
        try:
            results[i] = way.fire(prepared[i])
        except Exception as e:
            results[i] = (False, "error", f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(n) if prepared[i] is not None]
    for t in threads:
        t.start()
    time.sleep(0.05)
    gate.wait()
    for t in threads:
        t.join(timeout=120)
    spread = (max(s for s in started if s) - min(s for s in started if s)) if any(started) else 0.0
    return results, spread


def summarize(results):
    ok = sum(1 for r in results if r and r[0])
    codes = {}
    for r in results:
        if r and not r[0]:
            codes[r[1]] = codes.get(r[1], 0) + 1
    return ok, codes


def wait_ready(url, proc, timeout=20):
    u = urllib.parse.urlsplit(url)
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            return False
        try:
            socket.create_connection((u.hostname, u.port or 80), timeout=0.5).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--url", help="HTTP URL to hit ({port}, {i} allowed)")
    g.add_argument("--py", help="module:function to call in threads")
    g.add_argument("--cmd", help="shell command to run concurrently")
    ap.add_argument("--method")
    ap.add_argument("--json", help="JSON body ({i} allowed)")
    ap.add_argument("--data", help="raw body")
    ap.add_argument("--header", action="append", default=[], help="'Name: value' (repeatable)")
    ap.add_argument("--args", help="--py: JSON object of keyword arguments ({i} allowed)")
    ap.add_argument("--falsy-fails", action="store_true", help="--py: a False/None return counts as refused")
    ap.add_argument("--serve", help="command that starts the server ({port} allowed); stopped at the end")
    ap.add_argument("--instances", type=int, default=1,
                    help="with --serve: start this many copies on different ports and spread requests over "
                         "them, like several workers or pods behind a load balancer")
    ap.add_argument("--setup", help="command run before every trial (reset the data)")
    ap.add_argument("--check", help="command run after every trial: exit 0 if the rule holds, output says why not")
    ap.add_argument("--setup-py", help="module:function called in this process before every trial (for --py state)")
    ap.add_argument("--check-py", help="module:function called after every trial: return True/None if the rule "
                                       "holds, or False / a message if it broke (an exception counts as broken)")
    ap.add_argument("--max-success", type=int, help="at most this many requests may succeed")
    ap.add_argument("-n", type=int, default=20, help="requests per trial (default 20)")
    ap.add_argument("--trials", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--no-sequential", action="store_true", help="skip the one-after-another baseline")
    ap.add_argument("--json-out", action="store_true", help="print results as JSON")
    a = ap.parse_args()
    if not a.check and not a.check_py and a.max_success is None:
        ap.error("give --check / --check-py (verifies the rule) and/or --max-success")

    def load(spec):
        mod, _, fn = spec.partition(":")
        if os.getcwd() not in sys.path:
            sys.path.insert(0, os.getcwd())
        return getattr(importlib.import_module(mod), fn)
    setup_py = load(a.setup_py) if a.setup_py else None
    check_py = load(a.check_py) if a.check_py else None
    ports = [free_port() for _ in range(max(1, a.instances))]
    port = ports[0]
    servers = []
    try:
        if a.serve:
            if not a.url:
                ap.error("--serve needs --url")
            for p in ports:
                servers.append(subprocess.Popen(fill(a.serve, 0, p), shell=True, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.PIPE, text=True,
                                                start_new_session=(os.name != "nt")))
            for p, server in zip(ports, servers):
                if not wait_ready(fill(a.url, 0, p), server):
                    err = server.stderr.read() if server.poll() is not None else ""
                    print(f"race: the server didn't start: {err.strip()[-500:]}", file=sys.stderr)
                    sys.exit(2)
        elif a.instances > 1:
            ap.error("--instances needs --serve")
        way = Http(a, ports) if a.url else Py(a, port) if a.py else Cmd(a, port)

        def trial(together):
            if a.setup:
                code, out = run(fill(a.setup, 0, port))
                if code:
                    print(f"race: setup failed: {out[-500:]}", file=sys.stderr)
                    sys.exit(2)
            if setup_py:
                setup_py()
            results, spread = fire_all(way, a.n, together)
            ok, codes = summarize(results)
            problems = []
            if a.max_success is not None and ok > a.max_success:
                problems.append(f"{ok} requests succeeded, at most {a.max_success} may")
            check_out = ""
            if a.check:
                code, check_out = run(fill(a.check, 0, port))
                if code:
                    problems.append(check_out.splitlines()[-1] if check_out else f"check exited {code}")
            if check_py:
                try:
                    r = check_py()
                    if r is False or isinstance(r, str):
                        problems.append(r if isinstance(r, str) else f"{a.check_py} returned False")
                except Exception as e:
                    problems.append(f"{type(e).__name__}: {e}")
            errors = [r for r in results if r and r[1] == "error"]
            return {"ok": ok, "refused": codes, "broken": problems, "spread_ms": spread * 1000,
                    "errors": [e[2] for e in errors[:3]], "sample": next((r[2] for r in results if r and r[0]), "")}

        report = {"n": a.n, "trials": []}
        if not a.no_sequential:
            report["sequential"] = trial(False)
        for _ in range(a.trials):
            report["trials"].append(trial(True))
    finally:
        for server in servers:
            if os.name == "nt":
                subprocess.run(f"taskkill /F /T /PID {server.pid}", shell=True, capture_output=True)
            else:
                import signal
                try:
                    os.killpg(server.pid, signal.SIGTERM)  # the shell and the server it started
                except ProcessLookupError:
                    pass
            try:
                server.wait(timeout=5)
            except Exception:
                server.kill()

    broken = [t for t in report["trials"] if t["broken"]]
    seq = report.get("sequential")
    if a.json_out:
        print(json.dumps(report, indent=2))
        sys.exit(1 if broken or (seq and seq["broken"]) else 0)

    def refused(t):
        return ", ".join(f"{v}x {k}" for k, v in sorted(t["refused"].items())) or "none"

    print()
    if seq:
        verdict = "ok" if not seq["broken"] else "BROKEN: " + "; ".join(seq["broken"])
        print(f"One after another ({a.n} requests): {seq['ok']} succeeded, refused: {refused(seq)}.  Rule: {verdict}")
        if seq["broken"]:
            print("  The rule breaks without any concurrency: this is a logic bug, fix it first.")
    across = f", across {len(ports)} server instances" if len(servers) > 1 else ""
    print(f"\nAt once ({a.n} requests released together{across}), {len(report['trials'])} trials:\n")
    print(f"  {'trial':>5}  {'succeeded':>9}  {'spread':>7}  rule")
    for k, t in enumerate(report["trials"], 1):
        verdict = "ok" if not t["broken"] else "BROKEN: " + "; ".join(t["broken"])
        print(f"  {k:>5}  {t['ok']:>9}  {t['spread_ms']:>5.1f}ms  {verdict}")
        for e in t["errors"]:
            print(f"         error: {e}")
    print()
    if broken:
        worst = max(report["trials"], key=lambda t: t["ok"])
        print(f"The rule broke in {len(broken)} of {len(report['trials'])} trials"
              + (f" (one after another it held)" if seq and not seq["broken"] else "") + ". "
              + f"Most requests that succeeded in one trial: {worst['ok']}"
              + (f" (allowed: {seq['ok']} one after another)." if seq and not seq["broken"] else "."))
    else:
        print(f"The rule held in all {len(report['trials'])} trials of {a.n} simultaneous requests.")
    sys.exit(1 if broken or (seq and seq["broken"]) else 0)


if __name__ == "__main__":
    main()
