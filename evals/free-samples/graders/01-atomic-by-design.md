---
type: llm
focus: trace
weight: 1
---

The new endpoint enforces "one per user" and "at most 100 in total" in the database atomically (unique constraint and/or conditional update with rowcount, in one transaction), with no read-then-write of the remaining count and no in-process lock; a refused claim does not use up stock.
