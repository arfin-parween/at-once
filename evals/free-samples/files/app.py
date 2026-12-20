"""Marketing site backend (standard library only).

  python app.py [--port 8000] [--db app.db] [--init]
"""
import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "app.db"


def init(path):
    con = sqlite3.connect(path)
    con.executescript("""
    DROP TABLE IF EXISTS subscribers;
    CREATE TABLE subscribers (email TEXT PRIMARY KEY);
    """)
    con.commit()


def subscribe(body):
    con = sqlite3.connect(DB, timeout=10)
    with con:
        con.execute("INSERT OR IGNORE INTO subscribers (email) VALUES (?)", (body["email"].strip().lower(),))
    return 200, {"ok": True}


ROUTES = {"/subscribe": subscribe}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        fn = ROUTES.get(self.path)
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
    ap.add_argument("--db", default="app.db")
    ap.add_argument("--init", action="store_true")
    a = ap.parse_args()
    DB = a.db
    if a.init:
        init(DB)
    else:
        ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
