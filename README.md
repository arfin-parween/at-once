# at-once

**Day 15 of [30 Days of Claude Skills](https://github.com/arfin-parween/30-days-of-claude-skills)**

![Before and after: 20 requests sent at the same instant redeemed a single-use coupon 20 times, sold 20 lamps with 5 in stock, and turned a 100 balance into 670; after the fix all three rules held in every trial, across 4 server instances](assets/before-after.png)

Every test sends one request at a time, so this code passes all of them:

```python
row = con.execute("SELECT used_count, max_uses FROM coupons WHERE code = ?", (code,)).fetchone()
if row[0] >= row[1]:
    return 409, {"error": "coupon already used"}
con.execute("UPDATE coupons SET used_count = ? WHERE code = ?", (row[0] + 1, code))
```

Send the same request 20 times at the same instant and **a single-use coupon gets redeemed 20 times**. All 20 read `used_count = 0` before any of them writes. It's a race condition (check-then-act), and it's in most coupon, stock, balance, vote and "only once" code an assistant writes. Load tests don't find it either: they spread requests out. One user with a double-click or a script does.

`at-once` makes Claude **fire the requests together** before it calls a limit "enforced": all at the same instant, many trials, checking the rule that must hold after each one. Then it fixes the race where the data lives, in the database, and **re-runs it across several server instances**, because the fix that works on a laptop usually doesn't in production.

## The demo

A small shop: redeem a single-use coupon, buy a lamp (5 in stock), send money between wallets. Standard library server and SQLite. Each endpoint checks, then writes, the way they usually get written.

```
$ python ../../../scripts/race.py --url "http://127.0.0.1:{port}/redeem" \
    --json '{"code": "WELCOME10", "user": "u{i}"}' --serve "python server.py --port {port}" \
    --setup "python ../seed.py" --check "python ../check.py coupon" -n 20 --trials 10

One after another (20 requests): 1 succeeded, refused: 19x 409.  Rule: ok

At once (20 requests released together), 10 trials:

  trial  succeeded   spread  rule
      1         15    1.7ms  BROKEN: single-use coupon redeemed 15 times; used_count says 1, redemptions table has 15
      2         16    1.7ms  BROKEN: single-use coupon redeemed 16 times; used_count says 1, redemptions table has 16
      3         20    1.7ms  BROKEN: single-use coupon redeemed 20 times; used_count says 1, redemptions table has 20
      ...
      7         11    1.3ms  BROKEN: single-use coupon redeemed 11 times; used_count says 1, redemptions table has 11
      ...
     10         20    1.1ms  BROKEN: single-use coupon redeemed 20 times; used_count says 1, redemptions table has 20

The rule broke in 10 of 10 trials (one after another it held). Most requests that succeeded in one trial: 20 (allowed: 1 one after another).
```

Sent one after another, every endpoint behaves. Sent together (20 requests, 10 trials each):

| endpoint | rule | one after another | at once |
|---|---|---|---|
| `/redeem` | a single-use coupon is used once | 1 redeemed | **11 to 20 redemptions**, broke in 10/10 trials |
| `/buy` | never sell more than the stock (5) | 5 sold | **20 sold, stock -15**, 10/10 trials |
| `/transfer` | money is never created (alice 100, bob 0) | 3 transfers of 30 | **wallets hold 670** (alice 70, bob 600), 10/10 trials |

The transfer one costs real money: 20 transfers of 30 from a balance of 100 all go through. Alice ends with 70, Bob receives 600.

### The lock that works on your laptop

The quick fix is a lock around the handler ([`lock-fix/`](examples/shop/lock-fix/server.py)):

```python
LOCK = threading.Lock()
...
with LOCK:
    status, data = fn(body)
```

With one server process it holds in every trial. Production runs several workers (gunicorn, uvicorn workers, pods), and a lock in memory only stops threads of the same process. Same test with `--instances 4`, four server processes sharing the database:

```
At once (20 requests released together, across 4 server instances), 10 trials:

  trial  succeeded   spread  rule
      1          4    0.9ms  BROKEN: single-use coupon redeemed 4 times; used_count says 1, redemptions table has 4
      2          4    1.4ms  BROKEN: single-use coupon redeemed 4 times; used_count says 1, redemptions table has 4
      ...
The rule broke in 10 of 10 trials (one after another it held). Most requests that succeeded in one trial: 4 (allowed: 1 one after another).
```

One redemption per worker, every time.

### The fix: let the database decide

[`after/`](examples/shop/after/server.py) puts the check and the write in one statement, inside a transaction, and reads the answer from the row count:

```python
with con:
    cur = con.execute("UPDATE coupons SET used_count = used_count + 1 "
                      "WHERE code = ? AND used_count < max_uses", (code,))
    if cur.rowcount == 0:
        return 409, {"error": "coupon already used"}
    con.execute("INSERT INTO redemptions (code, user) VALUES (?, ?)", (code, user))
```

Stock is `SET stock = stock - 1 WHERE sku = ? AND stock > 0`. The transfer debits with `WHERE balance >= ?` and rolls back if the credit fails.

| version | 1 instance | 4 instances |
|---|---|---|
| before | broke 10/10 (all three endpoints) | broke |
| lock-fix | held 10/10 | **broke 10/10** |
| after | **held 10/10** (all three) | **held 10/10** (all three) |

One after another, the fixed endpoints give the same results as before: 1 redemption, 5 lamps, 3 transfers.

Run it yourself (Python 3.8+, nothing to install; on Windows use `python`):

```bash
git clone https://github.com/arfin-parween/at-once
cd at-once/examples/shop/before        # or lock-fix, or after
python3 ../../../scripts/race.py --url "http://127.0.0.1:{port}/redeem" \
  --json '{"code": "WELCOME10", "user": "u{i}"}' --serve "python3 server.py --port {port}" \
  --setup "python3 ../seed.py" --check "python3 ../check.py coupon" -n 20 --trials 10
# add --instances 4 to run four server processes
# /buy:      --json '{"sku": "LAMP-1", "user": "u{i}"}'                  --check "python3 ../check.py stock"
# /transfer: --json '{"from": "alice", "to": "bob", "amount": 30}'      --check "python3 ../check.py money"
```

How many succeed changes from run to run. That the rule breaks doesn't.

## How it works

[`scripts/race.py`](scripts/race.py) runs one trial like this:

1. `--setup` resets the data (a seed script, a fixture, a SQL file).
2. It opens N connections and sends each request **except its last byte**. A barrier releases the last bytes together, so the server gets all N within a millisecond or two (the `spread` column). A plain thread pool spreads them over tens of milliseconds, and most races never show.
3. `--check` runs a command that exits non-zero if the rule broke and says how ("20 lamps sold, 5 in stock").

Before that it sends the same N requests one after another. If that already breaks the rule, it's a logic bug, not a race, and it says so. `--serve` starts your server on a free port and stops it at the end, and `--instances K` starts K copies and spreads the requests over them. Besides HTTP it can call a Python function from threads (`--py module:func`) or run a command many times at once (`--cmd`, for CLIs, jobs and files). Exit code 0 means the rule held in every trial, 1 means it broke.

Claude names the rule first: what must stay true no matter how many requests arrive. Then it writes the check, reproduces the race, and fixes it in the database (conditional update plus row count, unique constraint, `SELECT ... FOR UPDATE`, idempotency key). It re-runs across instances and reports the before/after table. [The reference](references/fixes.md) has the patterns for plain SQL, Postgres, MySQL, SQLite, Django, SQLAlchemy, Rails, Prisma, Node, Redis and files, plus the fixes that don't work.

It triggers when you write or review code that enforces a limit or a "once": coupons, stock, seats, balances, votes, sign-up, rate limits. It also triggers on *"users got charged twice"*, *"stock went negative"* or *"the coupon was used more than once"*.

## Install

**Claude Code** (all projects):

```bash
git clone https://github.com/arfin-parween/at-once ~/.claude/skills/at-once
```

For one project only, clone it into `.claude/skills/at-once` inside that project. To update: `git -C ~/.claude/skills/at-once pull`

**Claude.ai**: download the repo as a ZIP (Code → Download ZIP) and upload it under Settings → Capabilities → Skills.

## Requirements and limits

- Python 3.8+, standard library only. Works with servers in any language, since it only speaks HTTP or runs commands.
- Plain HTTP/1.1 against a local or staging server. For HTTPS, point it at the app server behind the proxy. Don't fire it at production or at anything you don't own.
- A race that breaks in no trial isn't proven absent. More trials, more requests and `--instances` make it more likely to show. The fix is right because the database enforces it, and the test confirms that.
- The demo uses SQLite. On Postgres and MySQL the same check-then-act code breaks the same way, and the fixes in the reference are written for each.

## Contributing

Contributions are welcome, including your first one. [CONTRIBUTING.md](CONTRIBUTING.md) shows how to set up and check a change.

## License

MIT
