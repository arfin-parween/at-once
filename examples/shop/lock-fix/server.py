"""A small shop API: coupons, stock and wallet transfers (standard library only).

  python server.py [--port 8000] [--db shop.db]
"""
import argparse
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "shop.db"
LOCK = threading.Lock()  # one request at a time in the critical sections


def db():
    return sqlite3.connect(DB, timeout=10)


def redeem(body):
    """Redeem a coupon code. Each code can be used max_uses times."""
    con = db()
    row = con.execute("SELECT used_count, max_uses FROM coupons WHERE code = ?", (body["code"],)).fetchone()
    if row is None:
        return 404, {"error": "unknown code"}
    used, max_uses = row
    if used >= max_uses:
        return 409, {"error": "coupon already used"}
    con.execute("UPDATE coupons SET used_count = ? WHERE code = ?", (used + 1, body["code"]))
    con.execute("INSERT INTO redemptions (code, user) VALUES (?, ?)", (body["code"], body["user"]))
    con.commit()
    return 200, {"ok": True, "discount": "10%"}


def buy(body):
    """Buy one item if it is in stock."""
    con = db()
    row = con.execute("SELECT stock FROM products WHERE sku = ?", (body["sku"],)).fetchone()
    if row is None:
        return 404, {"error": "unknown product"}
    if row[0] < 1:
        return 409, {"error": "sold out"}
    con.execute("UPDATE products SET stock = stock - 1 WHERE sku = ?", (body["sku"],))
    con.execute("INSERT INTO orders (sku, user) VALUES (?, ?)", (body["sku"], body.get("user", "")))
    con.commit()
    return 200, {"ok": True}


def transfer(body):
    """Move money between two wallets if the sender has enough."""
    con = db()
    amount = int(body["amount"])
    row = con.execute("SELECT balance FROM wallets WHERE name = ?", (body["from"],)).fetchone()
    if row is None or row[0] < amount:
        return 409, {"error": "insufficient funds"}
    con.execute("UPDATE wallets SET balance = ? WHERE name = ?", (row[0] - amount, body["from"]))
    con.execute("UPDATE wallets SET balance = balance + ? WHERE name = ?", (amount, body["to"]))
    con.commit()
    return 200, {"ok": True}


ROUTES = {"/redeem": redeem, "/buy": buy, "/transfer": transfer}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        fn = ROUTES.get(self.path)
        if fn is None:
            return self.reply(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        with LOCK:
            result = fn(body)
        self.reply(*result)

    def do_GET(self):
        self.reply(200, {"ok": True})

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
    ap.add_argument("--db", default="shop.db")
    a = ap.parse_args()
    DB = a.db
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
