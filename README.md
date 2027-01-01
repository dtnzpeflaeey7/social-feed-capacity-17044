# Social Content Feed — Performance & Capacity Engineering (Harbor B4, Hard)

## Task

A social content feed is buckling under hot-post burst traffic. The initial
engineering codebase in `workspace/feedsvc/` runs, but five coupled
bottlenecks make it miss its correctness and SLO targets:

1. **N+1 read path** — every candidate post triggers separate author,
   like-count, comment-count and block queries.
2. **Offset pagination** — pages duplicate/skip rows when posts are
   inserted between requests, and deep pages scan-and-discard.
3. **Cache stampede + leakage** — hot-post cache keys ignore the viewer and
   visibility scope, TTLs are unjittered, there is no singleflight
   coalescing, and invalidation misses, so stale or wrong-audience content
   is served.
4. **Synchronous counter write amplification** — every like/comment updates
   the hot post row, client event ids are ignored (retries double-count),
   and denormalised counters drift from detail rows with no reconciliation.
5. **Full-scan leaderboard + no backpressure** — trending is recomputed
   from the whole corpus per read, and burst clients face no admission
   control, so overload degrades everyone.

Fix the system so that, simultaneously: cursor pagination is stable under
concurrent inserts (zero duplicates, zero gaps); block/visibility rules
never leak through the cache; like/comment counts reconcile exactly
against detail rows after an idempotent flush; hot-post stampedes are
coalesced to a bounded number of origin loads; feed pages cost a bounded
number of queries and materialised rows at any depth; the leaderboard is
incremental; and overload is shed gracefully with a retry signal while
p95/throughput SLOs hold.

The trade-offs are real: aggressive caching hurts freshness after
block/edit/delete; asynchronous counter buffering needs idempotent
reconciliation; the pagination cursor must stay consistent with the sort
key and the visibility/block/mute filters.

## Environment

Real multi-container live stack (`docker-compose.yml` + `Dockerfile`):

- `postgres:16.4-alpine`, `redis:7.2-alpine`, and a Python 3.12
  (`python:3.12.7-slim-bookworm`) feed API on an isolated
  `internal: true` network. The API only `expose`s 8080 inside the network
  (no host port binding) and starts after `service_healthy` dependencies.
- Permissive dependencies only: `pg8000==1.31.2` (BSD-3-Clause),
  `redis==5.2.1` (MIT), and the Python standard library
  (`http.server`, `urllib.request`, `threading`, `concurrent.futures`).
- The image copies only `workspace/feedsvc/` — no tests, solution,
  checkpoints, milestones or audit files (zero grader leakage).
- Deterministic Zipf-skewed synthetic social graph (fixed seed: authors,
  followers, blocks/mutes, visibility classes, posts, likes, comments,
  trending) seeded into PostgreSQL + Redis on startup.

```sh
docker compose up --build -d
docker compose exec api python -c \
  "import urllib.request,json;print(json.load(urllib.request.urlopen('http://127.0.0.1:8080/health')))"
```

Offline, the same service layer runs against in-memory store/cache
equivalents with identical semantics and query accounting:

```sh
python3 -m unittest discover -s tests -v
```

Live verification against the Compose stack (zero skipped):

```sh
REQUIRE_LIVE_INFRA=1 FEED_API_URL=http://127.0.0.1:8080 \
  python3 -m unittest discover -s tests -v
```

(run from inside the Compose network, e.g. via `docker compose exec`.)

## Layout

- `workspace/feedsvc/` — initial codebase, 19 coupled modules wired from
  the HTTP entrypoint (`config`, `db`, `redis_client`, `models`, `schema`,
  `seed`, `visibility`, `timeline`, `pagination`, `cache_layer`,
  `counters`, `leaderboard`, `ratelimit`, `profiler`, `capacity`,
  `loadgen`, `diagnostics`, `service`, `server`, `errors`).
- `solution/reference.patch` — composite indexes + keyset cursor + batched
  join (no N+1) + Redis singleflight + jittered TTL + versioned
  viewer-scoped cache keys/invalidation + idempotent async counter flush
  and reconciliation + token-bucket backpressure + incremental sorted-set
  leaderboard.
- `solution/alt_impl.patch` — independent valid implementation: CTE +
  lateral join read path, in-process flight coalescer, delta-table counter
  reconciliation under an advisory lock, sliding-window backpressure,
  in-process heap leaderboard, JSON keyset cursor.
- `tests/` — behavioural verifier (offline + live, 0 skipped).
- `milestones/DAG.json`, `checkpoints/m1..m5/verify.sh`,
  `milestones/trace.jsonl` — milestone DAG, executable checkpoints, trace.
- `audit/` — `verify_all.py`, mutation testing (40 business mutations),
  negative controls (6 cheat strategies), reports, `SHA256SUMS`.
- `PROVENANCE.md`, `LICENSES/`, `LICENSE` (MIT) — origin and licensing.

## Scoring

Behavioural only (no source diff): the verifier drives the public
service/HTTP surface and measures query counts, materialised rows, origin
loads, counter reconciliation, cache freshness/visibility, leaderboard
cost, shedding behaviour and load percentiles. The unpatched baseline
fails; either solution patch passes 100%.

Full verification: `python3 audit/verify_all.py`
