# Race fixes by database and framework

The idea everywhere: **the database decides**, in one statement or under a lock, using the current value, not a value the application read earlier.

## Plain SQL

```sql
-- use a coupon (0 rows updated = already used up)
UPDATE coupons SET used_count = used_count + 1 WHERE code = ? AND used_count < max_uses;

-- take one from stock
UPDATE products SET stock = stock - 1 WHERE sku = ? AND stock > 0;

-- debit only if there's enough, then credit, in one transaction
BEGIN;
UPDATE wallets SET balance = balance - :amt WHERE name = :from AND balance >= :amt;  -- 1 row or refuse
UPDATE wallets SET balance = balance + :amt WHERE name = :to;
COMMIT;

-- one per user / per seat: let a unique constraint refuse the second
CREATE UNIQUE INDEX one_redemption_per_user ON redemptions (code, user_id);
INSERT INTO bookings (seat_id, user_id) VALUES (?, ?) ON CONFLICT (seat_id) DO NOTHING;  -- rowcount 0 = taken

-- belt and braces
ALTER TABLE products ADD CONSTRAINT stock_not_negative CHECK (stock >= 0);
```

Postgres and MySQL (InnoDB), at their default isolation levels: a conditional `UPDATE ... WHERE stock > 0` waits for the row lock and then re-checks the condition against the committed value, so it is safe. A `SELECT` followed by an `UPDATE` in the same transaction is **not** safe unless the `SELECT` is `FOR UPDATE`, or the isolation level is `SERIALIZABLE` (and then retry on serialization errors).

SQLite: one writer at a time. A conditional `UPDATE` is safe. For read-decide-write logic, start with `BEGIN IMMEDIATE`, which takes the write lock before the read. In Python's `sqlite3` a plain `SELECT` doesn't open a transaction (before 3.12 / with legacy isolation), so a read followed by a write is two separate steps.

## When the decision needs several reads: lock the row

```sql
BEGIN;
SELECT balance, status FROM accounts WHERE id = ? FOR UPDATE;   -- others wait here
-- decide in code
UPDATE accounts SET balance = ?, status = ? WHERE id = ?;
COMMIT;
```

Lock rows in a consistent order (by id) when locking several, or two transfers in opposite directions can deadlock.

## Optimistic: a version column

```sql
UPDATE documents SET body = ?, version = version + 1 WHERE id = ? AND version = ?;  -- 0 rows: someone else saved
```

This suits edits by people (show "changed by someone else"). For counters, use the conditional updates above instead.

## Django

```python
from django.db import transaction
from django.db.models import F

# atomic decrement, refused if sold out
updated = Product.objects.filter(sku=sku, stock__gt=0).update(stock=F("stock") - 1)
if not updated:
    raise SoldOut

# several reads: lock the row inside a transaction
with transaction.atomic():
    coupon = Coupon.objects.select_for_update().get(code=code)
    if coupon.used_count >= coupon.max_uses:
        raise AlreadyUsed
    coupon.used_count = F("used_count") + 1
    coupon.save(update_fields=["used_count"])
    Redemption.objects.create(coupon=coupon, user=user)

# one per user: UniqueConstraint(fields=["coupon", "user"]) and catch IntegrityError
```

`obj.stock -= 1; obj.save()` is the classic race: it writes back the value it read.

## SQLAlchemy

```python
res = session.execute(
    update(Product).where(Product.sku == sku, Product.stock > 0).values(stock=Product.stock - 1))
if res.rowcount == 0:
    raise SoldOut

row = session.execute(select(Coupon).where(Coupon.code == code).with_for_update()).scalar_one()
```

## Rails (ActiveRecord)

```ruby
updated = Product.where(sku: sku).where("stock > 0").update_all("stock = stock - 1")
raise SoldOut if updated.zero?

coupon.with_lock do          # SELECT ... FOR UPDATE + transaction
  raise AlreadyUsed if coupon.used_count >= coupon.max_uses
  coupon.increment!(:used_count)
end
```

## Prisma / Node

```ts
const { count } = await prisma.product.updateMany({
  where: { sku, stock: { gt: 0 } },
  data: { stock: { decrement: 1 } },
});
if (count === 0) throw new SoldOut();

await prisma.$transaction([...])  // related writes together
```

**Node is single-threaded and still races.** Every `await` between the check and the write lets another request run:

```js
const c = await db.coupon.findUnique({ where: { code } });   // request B runs while A waits here
if (c.used) throw new Error("used");
await db.coupon.update({ where: { code }, data: { used: true } });
```

## Redis

- Counters: `DECR` (atomic), or a Lua script for "decrement if > 0".
- One-time tokens: `SET key value NX EX 3600` (only the first succeeds).
- Rate limits: `INCR` + `EXPIRE` in a `MULTI`, or a Lua script.

## Files

Read-modify-write of a JSON file races between processes. Use a database (SQLite is enough). Or lock the file (`fcntl.flock` on Unix, `msvcrt.locking` on Windows, or the `filelock` package) around the whole read-modify-write, and write to a temp file then `os.replace` it, so a crash can't leave half a file.

## Idempotency keys (payments, orders)

The client generates a key per intended action and sends it with every retry:

```sql
CREATE TABLE idempotency (key TEXT PRIMARY KEY, response TEXT, created_at TIMESTAMP);
INSERT INTO idempotency (key) VALUES (?) ON CONFLICT DO NOTHING;   -- 0 rows: a repeat, return the stored response
```

## What doesn't work

| attempt | why it fails |
|---|---|
| `threading.Lock()` / a mutex / a module-level flag | one process only. Several workers, pods or servers each have their own. |
| "check again right before the write" | the window gets smaller and still exists |
| a transaction around SELECT + UPDATE (default isolation) | both transactions read the same old value |
| disabling the button after the first click | retries, other tabs, scripts |
| `sleep()` / retry until it works | changes the timing, not the logic |
| a distributed lock (Redis SETNX) around everything | works until the lock expires mid-request; use a constraint at the point of record |
