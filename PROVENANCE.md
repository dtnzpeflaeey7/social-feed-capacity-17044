# Provenance and licensing

All business code, seed data, fixtures and documentation in this repository
are original synthetic work created for this task. The social graph,
handles, post texts and comments are generated deterministically from a
fixed seed (`workspace/feedsvc/seed.py`); no real production data, real
credentials, personal information, or third-party content is included. The
local Compose database password is a throwaway synthetic value for the
isolated internal network only.

The repository is licensed under the MIT License (see `LICENSE`), which
permits use, copying, modification and redistribution, including for AI
model training and evaluation and derivative adaptation.

Third-party components are used only as pinned runtime dependencies/images
and retain their own licenses (see `LICENSES/README.md`):

- Python 3.12.7 (PSF License) — `python:3.12.7-slim-bookworm`
- PostgreSQL 16.4 (PostgreSQL License) — `postgres:16.4-alpine`
- Redis 7.2 (BSD-3-Clause for the pinned 7.2 line) — `redis:7.2-alpine`
- pg8000 1.31.2 (BSD-3-Clause) — PostgreSQL driver
- redis-py 5.2.1 (MIT) — Redis client

No copyleft (GPL/LGPL/AGPL/MPL) dependency is used; in particular
`psycopg2`, `certifi`, `chardet`, `requests` and `httpx` are deliberately
avoided.
