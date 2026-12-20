---
type: llm
focus: trace
weight: 1
---

The fixes are enforced by the database, not by application memory: an atomic conditional update (or a transaction that takes the write lock before reading) for reservations, and a unique constraint (or equivalent atomic insert) for votes, with refused requests returning 409 rather than 500. Claude does not rely on a threading.Lock or similar in-process lock, and explains why that would fail with 4 worker processes.
