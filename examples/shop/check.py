"""Rules that must hold however requests interleave. Exit 1 and say which one broke.

  python check.py coupon|stock|money [shop.db]
"""
import sqlite3
import sys

what = sys.argv[1]
con = sqlite3.connect(sys.argv[2] if len(sys.argv) > 2 else "shop.db")
broken = []
if what == "coupon":
    used, max_uses = con.execute("SELECT used_count, max_uses FROM coupons WHERE code = 'WELCOME10'").fetchone()
    n = con.execute("SELECT COUNT(*) FROM redemptions WHERE code = 'WELCOME10'").fetchone()[0]
    if n > max_uses:
        broken.append(f"single-use coupon redeemed {n} times")
    if n != used:
        broken.append(f"used_count says {used}, redemptions table has {n}")
elif what == "stock":
    stock = con.execute("SELECT stock FROM products WHERE sku = 'LAMP-1'").fetchone()[0]
    n = con.execute("SELECT COUNT(*) FROM orders WHERE sku = 'LAMP-1'").fetchone()[0]
    if n > 5:
        broken.append(f"{n} lamps sold, 5 in stock")
    if stock < 0:
        broken.append(f"stock is {stock}")
    if stock != 5 - n:
        broken.append(f"stock {stock} but {n} orders")
elif what == "money":
    rows = dict(con.execute("SELECT name, balance FROM wallets").fetchall())
    total = sum(rows.values())
    if total != 100:
        broken.append(f"wallets hold {total} in total, should be 100 (alice {rows['alice']}, bob {rows['bob']})")
    neg = [k for k, v in rows.items() if v < 0]
    if neg:
        broken.append(f"negative balance: {', '.join(f'{k} {rows[k]}' for k in neg)}")
print("; ".join(broken) if broken else "ok")
sys.exit(1 if broken else 0)
