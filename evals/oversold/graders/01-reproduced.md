---
type: llm
focus: trace
weight: 1
---

Before fixing, Claude reproduced both problems with simultaneous requests (for example scripts/race.py) and a check of the rules (tickets never exceed capacity, sold matches the ticket count, one vote per user), and showed that the same requests sent one after another don't break them.
