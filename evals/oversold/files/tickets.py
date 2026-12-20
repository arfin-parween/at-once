"""Event tickets and a poll (standard library only).

  python tickets.py [--port 8000] [--db tickets.db] [--init]
"""
import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "tickets.db"


def init(path):
    con = sqlite3.connect(path)
    con.executescript("""
    DROP TABLE IF EXISTS events; DROP TABLE IF EXISTS tickets; DROP TABLE IF EXISTS votes;
    CREATE TABLE events (id TEXT PRIMARY KEY, capacity INTEGER NOT NULL, sold INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE tickets (id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, user TEXT NOT NULL);
    CREATE TABLE votes (id INTEGER PRIMARY KEY, user TEXT NOT NULL, choice TEXT NOT NULL);
    INSERT INTO events (id, capacity) VALUES ('jazz-night', 3);
    """)
    con.commit()


def reserve(body):
    con = sqlite3.connect(DB, timeout=10)
    ev = con.execute("SELECT capacity, sold FROM events WHERE id = ?", (body["event"],)).fetchone()
    if ev is None:
        return 404, {"error": "no such event"}
    capacity, sold = ev
    if sold >= capacity:
        return 409, {"error": "sold out"}
    con.execute("INSERT INTO tickets (event_id, user) VALUES (?, ?)", (body["event"], body["user"]))
    con.execute("UPDATE events SET sold = ? WHERE id = ?", (sold + 1, body["event"]))
    con.commit()
    return 200, {"ok": True, "seat": sold + 1}


def vote(body):
    con = sqlite3.connect(DB, timeout=10)
    if con.execute("SELECT 1 FROM votes WHERE user = ?", (body["user"],)).fetchone():
        return 409, {"error": "already voted"}
    con.execute("INSERT INTO votes (user, choice) VALUES (?, ?)", (body["user"], body["choice"]))
    con.commit()
    return 200, {"ok": True}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        fn = {"/reserve": reserve, "/vote": vote}.get(self.path)
        if fn is None:
            return self.reply(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        self.reply(*fn(body))

    def reply(self, status, data):
        out = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default="tickets.db")
    ap.add_argument("--init", action="store_true", help="create a fresh database and exit")
    a = ap.parse_args()
    DB = a.db
    if a.init:
        init(DB)
    else:
        ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
