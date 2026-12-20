"""A small shop API: coupons, stock and wallet transfers (standard library only).

  python server.py [--port 8000] [--db shop.db]
"""
import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "shop.db"


def db():
    return sqlite3.connect(DB, timeout=10)


def redeem(body):
    """Redeem a coupon code. Each code can be used max_uses times."""
    con = db()
    with con:  # one transaction: commit on success, roll back on error
        # check and use in ONE statement: the database does it atomically
        cur = con.execute("UPDATE coupons SET used_count = used_count + 1 WHERE code = ? AND used_count < max_uses",
                          (body["code"],))
        if cur.rowcount == 0:
            known = con.execute("SELECT 1 FROM coupons WHERE code = ?", (body["code"],)).fetchone()
            return (409, {"error": "coupon already used"}) if known else (404, {"error": "unknown code"})
        con.execute("INSERT INTO redemptions (code, user) VALUES (?, ?)", (body["code"], body["user"]))
    return 200, {"ok": True, "discount": "10%"}


def buy(body):
    """Buy one item if it is in stock."""
    con = db()
    with con:
        cur = con.execute("UPDATE products SET stock = stock - 1 WHERE sku = ? AND stock > 0", (body["sku"],))
        if cur.rowcount == 0:
            known = con.execute("SELECT 1 FROM products WHERE sku = ?", (body["sku"],)).fetchone()
            return (409, {"error": "sold out"}) if known else (404, {"error": "unknown product"})
        con.execute("INSERT INTO orders (sku, user) VALUES (?, ?)", (body["sku"], body.get("user", "")))
    return 200, {"ok": True}


def transfer(body):
    """Move money between two wallets if the sender has enough."""
    con = db()
    amount = int(body["amount"])
    if amount <= 0:
        return 400, {"error": "amount must be positive"}
    with con:
        # debit only if the money is there, computed by the database, not from an earlier read
        cur = con.execute("UPDATE wallets SET balance = balance - ? WHERE name = ? AND balance >= ?",
                          (amount, body["from"], amount))
        if cur.rowcount == 0:
            return 409, {"error": "insufficient funds"}
        cur = con.execute("UPDATE wallets SET balance = balance + ? WHERE name = ?", (amount, body["to"]))
        if cur.rowcount == 0:
            con.rollback()
            return 404, {"error": "unknown recipient"}
    return 200, {"ok": True}


ROUTES = {"/redeem": redeem, "/buy": buy, "/transfer": transfer}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        fn = ROUTES.get(self.path)
        if fn is None:
            return self.reply(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        self.reply(*fn(body))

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
