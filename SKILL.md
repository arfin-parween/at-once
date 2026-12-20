---
name: at-once
description: Find and fix race conditions in code that reads, decides, then writes (check-then-act) - single-use coupons, stock and inventory, balances and transfers, seat or slot booking, rate limits, "only one per user", signup uniqueness, counters - by firing the same request N times at the same instant (HTTP, a Python function, or a command), checking a rule that must always hold, and comparing with the same requests sent one after another; then fixing it with atomic conditional updates, transactions with row locks, unique constraints or idempotency keys, and re-running across several server instances until the rule holds every time. Use when writing or reviewing endpoints or jobs that change money, stock, quotas, bookings or "used" flags, code with a SELECT followed by an UPDATE, an await between a check and a write, threading or async workers, or when "a coupon got used twice", "stock went negative", "duplicate orders/charges" or "balances don't add up".
---

# At Once

Code that reads, decides, then writes is correct when requests come one at a time:

```python
used, max_uses = con.execute("SELECT used_count, max_uses FROM coupons WHERE code = ?", ...).fetchone()
if used >= max_uses:
    return 409
con.execute("UPDATE coupons SET used_count = ? WHERE code = ?", (used + 1, code))
```

Every test passes, because tests send one request at a time. Twenty requests that arrive in the same millisecond all read `used = 0`, and all succeed. In the demo, a single-use coupon was redeemed 20 times, 5 lamps in stock sold 20, and a wallet with 100 sent 30 twenty times. Double-clicks, retries, mobile apps on bad networks and anyone with a script do exactly this.

This skill **fires the requests at once** and checks a rule that must hold, compares it with the same requests one after another, fixes the code where the database can enforce the rule, and repeats it across several server instances.

## The workflow

### 1. Name the rule

For each endpoint or job that changes shared state, write down what must always be true. That rule is what you'll check, not the response codes:

- a coupon is used at most `max_uses` times, and the redemptions table agrees
- stock never goes below 0, and orders = initial stock − stock
- money is neither created nor lost: the sum of balances stays the same, none negative
- one booking per seat, one account per email, one vote per user
- at most N requests per minute pass the rate limit

Write a small check that exits 1 and prints what broke (`check.py coupon` in the demo reads the database). Also write a setup that resets the data.

### 2. Fire at once

```bash
python3 <skill-dir>/scripts/race.py --url "http://127.0.0.1:{port}/redeem" \
    --json '{"code": "WELCOME10", "user": "u{i}"}' \
    --serve "python server.py --port {port}" --setup "python seed.py" --check "python check.py coupon" \
    -n 20 --trials 10
```

- `--serve` starts the app on a free port, and stops it at the end. Or point `--url` at an app that's already running.
- Every trial runs `--setup`, then opens N connections and sends each request except its last byte. Then it releases all the last bytes together, so the requests reach the server within about a millisecond. Then it runs `--check`.
- It first sends the same N requests **one after another**. If the rule breaks there, it's a logic bug, not a race: fix that first.
- `{i}` gives each request its own user or key. Use it when the real attack is many users. Leave it out for the "same user, double-click" case. Try both if the rule is per user.
- `--max-success K` adds "at most K requests may succeed", for when no database check is easy to write.
- Other targets: `--py module:function --args '{...}'` runs the calls in threads. Reset and check its in-process state with `--setup-py` and `--check-py`. `--cmd "..."` runs commands concurrently: process start-up spreads them out, so use more trials.

Report it before changing anything: *"Single-use coupon: redeemed 14 to 20 times in each of 10 trials of 20 simultaneous requests (1 one after another)."*

### 3. Fix it where the data lives

The check and the write must be **one atomic step**, enforced by the database (or whatever holds the state), not by the application process. In order of preference (patterns per database and ORM in `references/fixes.md`):

1. **A conditional update, then check the row count**:
   - `UPDATE coupons SET used_count = used_count + 1 WHERE code = ? AND used_count < max_uses`. 0 rows means refused.
   - `UPDATE products SET stock = stock - 1 WHERE sku = ? AND stock > 0`.
   - `UPDATE wallets SET balance = balance - ? WHERE name = ? AND balance >= ?`. Compute in SQL, never `SET balance = <value read earlier>`.
2. **A constraint**: `UNIQUE(seat_id)`, `UNIQUE(user_id, coupon_id)`, `CHECK (stock >= 0)`. Insert and handle the conflict (`ON CONFLICT DO NOTHING`, catch `IntegrityError`). It's the strongest fix, because nothing can bypass it.
3. **A transaction with a row lock** when the decision needs several reads: `SELECT ... FOR UPDATE` (Postgres, MySQL), `select_for_update()` (Django), `with_for_update()` (SQLAlchemy), `lock!` (Rails), `BEGIN IMMEDIATE` (SQLite). A transaction **alone** is not enough at the default isolation level.
4. **Idempotency keys** for payments and order creation: the client sends a key, and the server stores it with a unique constraint and returns the first result for repeats.

Put related writes (use the coupon + record the redemption, debit + credit) in **one transaction**.

**Not fixes:**
- **A lock in the app** (`threading.Lock`, a mutex, a JS flag) protects one process. With several workers, pods or servers it does nothing. In the demo it held with one instance and failed with four.
- **"Check again just before writing"** makes the window smaller, but it doesn't close it.
- **Disabling the button**: the server still gets retries and scripts.
- **A sleep or a retry.**

### 4. Re-run, with several instances

Same command, plus `--instances 4`. That starts 4 copies of the server and spreads the requests across them, like workers behind a load balancer. Done means:

- the rule holds in **every trial**, with 1 instance and with several, with and without `{i}`
- one after another still gives the same results as before (the same number of successes: the fix must not refuse legitimate requests)
- refused requests get a clear error (409 or similar), not a 500. Check the response codes in the output.

Then add a regression test that does the same thing (N threads behind a barrier, then assert the rule), so it stays fixed.

### 5. Report

```
## Race check: shop API (20 simultaneous requests, 10 trials)

| endpoint | rule | before | after (1 and 4 instances) |
|---|---|---|---|
| POST /redeem | single-use coupon used once | broken 10/10, up to 20 uses | held 10/10 |
| POST /buy | stock ≥ 0, orders = 5 − stock | broken 10/10, stock −15 | held 10/10 |
| POST /transfer | balances sum to 100, none negative | broken 10/10, 670 in total | held 10/10 |

Fix: conditional UPDATEs in one transaction (rowcount decides), no read-then-write.
A threading.Lock version held with 1 instance and broke with 4 (coupon used 4 times).
```

## Scope

- It finds races that show up when identical requests overlap. Races between *different* operations (cancel during checkout, refund during payout) need one run per pair, or a `--cmd` script that does both.
- No race found in 10 trials is evidence, not proof: the timing window may be narrower on your machine than in production. Look for the pattern too: a read, a decision, then a write of the value that was read.
- For distributed state (several databases, a cache in front of the database, external APIs), the fix is usually an idempotency key and a unique constraint at the point of record, not a distributed lock.
