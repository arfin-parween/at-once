---
tags: [skill-creator]
max_turns: 40
timeout_seconds: 1800
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

add a POST /claim-sample endpoint to app.py for our launch: body {"user": "..."}. each user can claim one free sample and we only have 100. return 409 if they already claimed or we're out. it'll get hammered at launch (we run 4 worker processes)

Input files: app.py
