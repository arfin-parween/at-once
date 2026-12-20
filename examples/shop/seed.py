"""Reset shop.db: one single-use coupon, 5 lamps in stock, two wallets with 100 between them.

  python seed.py [shop.db]
"""
import os
import sqlite3
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "shop.db"
for suffix in ("", "-wal", "-shm", "-journal"):
    if os.path.exists(path + suffix):
        os.remove(path + suffix)
con = sqlite3.connect(path)
con.executescript("""
CREATE TABLE coupons (code TEXT PRIMARY KEY, used_count INTEGER NOT NULL, max_uses INTEGER NOT NULL);
CREATE TABLE redemptions (id INTEGER PRIMARY KEY, code TEXT NOT NULL, user TEXT NOT NULL);
CREATE TABLE products (sku TEXT PRIMARY KEY, stock INTEGER NOT NULL);
CREATE TABLE orders (id INTEGER PRIMARY KEY, sku TEXT NOT NULL, user TEXT NOT NULL);
CREATE TABLE wallets (name TEXT PRIMARY KEY, balance INTEGER NOT NULL);
INSERT INTO coupons VALUES ('WELCOME10', 0, 1);
INSERT INTO products VALUES ('LAMP-1', 5);
INSERT INTO wallets VALUES ('alice', 100), ('bob', 0);
""")
con.commit()
con.close()
